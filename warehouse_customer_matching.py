from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd


BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "outputs" / "warehouse_customer_matching"
JSON_DIR = OUTPUT_DIR / "json"
VIS_DIR = Path(
    "/Users/donnytang/.codex/visualizations/2026/07/14/019f5f52-4a26-7fd1-976b-e72e724c04de"
)

CBM_PER_CONTAINER = 64.86
SMALL_CLIENT_THRESHOLD_CABS = 3
RISK_USAGE_THRESHOLD = 120

REGION_ORDER = ["美西", "美东", "美南", "美中", "美东南", "德国", "英国"]
EXCLUDED_WAREHOUSES = {
    "WPLA13",
    "WPNJ9",
    "WPTO2",
    "WPCHI3",
    "WPGA4",
    "WPGA7",
    "DE01",
    "UK01",
    "WPUK3",
    "WPUK4",
    "DE05",
}
HALF_MANAGED_WAREHOUSES = {"WPLA16", "WPCHI4", "WPHOU4", "WPPA2"}
LA18_ALLOWED_CUSTOMERS = {"MLW01", "AJ", "AUK"}
FT_WAREHOUSES = {"WPLAG", "WPNJG"}
SMALL_ITEM_WAREHOUSES = {"WPLA15", "WPLA16", "WPPA2", "WPCHI4", "WPHOU4"}

FLOOR_FRIENDLY_TYPES = {"XL1", "XL2", "XL3", "XL4", "L2"}
RACK_FRIENDLY_TYPES = {"XS", "S", "M"}
NEUTRAL_TYPES = {"L1"}

LOCKIN_OVERRIDES: dict[tuple[str, str], tuple[str, str | None]] = {
    ("AUK", "美西"): ("WPLA11", "WPLA18"),
    ("AJ", "美西"): ("WPLA18", "WPLA11"),
    ("MLW01", "美西"): ("WPLA18", None),
    ("AUK", "美东"): ("WPPA2", None),
    ("AJ", "美东"): ("WPPA2", None),
    ("MLW01", "美东"): ("WPPA2", None),
    ("DAS01", "美东"): ("WPPA2", None),
    ("AUK", "美南"): ("WPHOU6", None),
    ("AJ", "美南"): ("WPHOU6", None),
}


def clean_text(series: pd.Series) -> pd.Series:
    return series.fillna("").astype(str).str.strip()


def to_number(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce").fillna(0)


def safe_divide(numerator: pd.Series | float, denominator: pd.Series | float) -> pd.Series | float:
    return np.where(np.asarray(denominator) != 0, np.asarray(numerator) / np.asarray(denominator), 0)


def guess_region(warehouse: str) -> str:
    warehouse = str(warehouse).strip().upper()
    if warehouse.startswith("WPLA") or warehouse == "WPLAG":
        return "美西"
    if warehouse.startswith("WPNJ") or warehouse.startswith("WPPA") or warehouse == "WPNJG":
        return "美东"
    if warehouse.startswith("WPHOU"):
        return "美南"
    if warehouse.startswith("WPCHI"):
        return "美中"
    if warehouse.startswith("WPGA"):
        return "美东南"
    if warehouse.startswith("DE"):
        return "德国"
    if warehouse.startswith("UK") or warehouse.startswith("WPUK"):
        return "英国"
    return ""


def classify_warehouse_type(warehouse: str, rack_ratio: float | int | None) -> str:
    if warehouse in FT_WAREHOUSES:
        return "FT"
    if pd.isna(rack_ratio):
        return "MIXED"
    ratio = float(rack_ratio)
    if ratio <= 0:
        return "FLOOR"
    if ratio < 0.3:
        return "FLOOR_MIX"
    if ratio <= 0.5:
        return "MIXED"
    return "RACK"


def score_type_match(
    warehouse_type: str, floor_pct: float, rack_pct: float, neutral_pct: float, max_score: float = 25
) -> float:
    weights = {
        "FLOOR": {"floor": 50, "neutral": 30, "rack": 10},
        "FLOOR_MIX": {"floor": 35, "neutral": 35, "rack": 20},
        "MIXED": {"neutral": 40, "floor": 30, "rack": 30},
        "RACK": {"rack": 50, "neutral": 30, "floor": 10},
    }
    w = weights.get(warehouse_type, weights["MIXED"])
    raw = floor_pct * w["floor"] + neutral_pct * w["neutral"] + rack_pct * w["rack"]
    max_weight = max(w.values()) or 1
    return round(min(max_score, raw / max_weight * max_score), 2)


def score_capacity(is_overflow: bool, reasonable_capacity: float, region_cabs: float, max_score: float = 25) -> float:
    if is_overflow:
        return 0.0
    if region_cabs <= 0:
        return max_score
    if reasonable_capacity <= 0:
        return 0.0
    return round(min(max_score, reasonable_capacity / region_cabs * max_score), 2)


def score_stock_inertia(candidate_share: float, is_current_max: bool) -> float:
    if candidate_share <= 0:
        return 0.0
    if is_current_max:
        return round(min(20, 10 + 10 * candidate_share), 2)
    return round(min(12, 12 * candidate_share), 2)


def score_bc_match(warehouse_type: str, tob_ratio: float, max_score: float = 10) -> float:
    tob_ratio = 0.5 if pd.isna(tob_ratio) else float(tob_ratio)
    toc_ratio = 1 - tob_ratio
    if warehouse_type == "FLOOR":
        score = 5 + 5 * tob_ratio
    elif warehouse_type == "FLOOR_MIX":
        score = 5.5 + 3.5 * tob_ratio
    elif warehouse_type == "RACK":
        score = 5 + 5 * toc_ratio
    else:
        score = 8.0
    return round(min(max_score, max(0, score)), 2)


def score_throughput(warehouse_daily_cabs: float, customer_daily_cabs: float, max_score: float = 10) -> float:
    if customer_daily_cabs <= 0:
        return max_score
    if warehouse_daily_cabs <= 0:
        return 0.0
    return round(min(max_score, warehouse_daily_cabs / customer_daily_cabs * max_score), 2)


def grade_score(score: float) -> str:
    if score >= 75:
        return "A高匹配"
    if score >= 60:
        return "B中匹配"
    if score >= 45:
        return "C低匹配"
    return "D不匹配"


def normalize_json_value(value):
    if pd.isna(value):
        return None
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.strftime("%Y-%m-%d")
    return value


def write_json(sheet_name: str, df: pd.DataFrame) -> Path:
    JSON_DIR.mkdir(parents=True, exist_ok=True)
    clean = df.copy()
    clean = clean.replace([np.inf, -np.inf], np.nan)
    records = [
        {col: normalize_json_value(row[col]) for col in clean.columns}
        for _, row in clean.iterrows()
    ]
    payload = {"headers": list(clean.columns), "data": records, "count": len(records)}
    path = JSON_DIR / f"{sheet_name}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_warehouse_profile() -> pd.DataFrame:
    cap = pd.read_excel(BASE_DIR / "仓储库容数据.xlsx", header=1)
    cap["仓库代码"] = clean_text(cap["仓库代码"])
    cap["地区"] = clean_text(cap["地区"])
    cap = cap[(cap["仓库代码"] != "") & (cap["地区"] != "总计")]
    cap = cap[~cap["仓库代码"].isin(EXCLUDED_WAREHOUSES)].copy()

    for col in ["库容(柜)", "在库柜量", "库容使用率", "近7天入库柜量", "近7天出库柜量", "库容(柜).1"]:
        if col in cap.columns:
            cap[col] = to_number(cap[col])
        else:
            cap[col] = 0

    base = pd.read_excel(BASE_DIR / "仓库基础资料.xlsx")
    base = base.rename(
        columns={
            "仓库代码/Warehouse Code": "仓库代码",
            "仓库区分/Region": "基础资料地区",
            "面积/Acreage": "基础资料面积",
            "存储能力/StorageCapacity": "基础资料存储能力",
            "大货架搭建比例": "大货架搭建比例",
        }
    )
    base["仓库代码"] = clean_text(base["仓库代码"])
    base = base[~base["仓库代码"].isin(EXCLUDED_WAREHOUSES)].copy()
    base_cols = ["仓库代码", "基础资料地区", "基础资料面积", "基础资料存储能力", "大货架搭建比例"]
    profile = cap.merge(base[base_cols], on="仓库代码", how="left")

    profile["大货架搭建比例"] = pd.to_numeric(profile["大货架搭建比例"], errors="coerce")
    fallback_ratio = np.where(profile["库容(柜)"] > 0, profile["库容(柜).1"] / profile["库容(柜)"], np.nan)
    profile["类型判定大货架比例"] = profile["大货架搭建比例"].where(
        profile["大货架搭建比例"].notna(), fallback_ratio
    )
    profile["仓库类型码"] = [
        classify_warehouse_type(wh, ratio)
        for wh, ratio in zip(profile["仓库代码"], profile["类型判定大货架比例"])
    ]
    profile["库容使用率%"] = np.where(
        profile["库容(柜)"] > 0,
        profile["在库柜量"] / profile["库容(柜)"] * 100,
        np.nan,
    )
    profile["合理可进柜量"] = (profile["库容(柜)"] - profile["在库柜量"]).clip(lower=0)
    source_overflow = clean_text(profile["是否爆仓"]).eq("是") if "是否爆仓" in profile.columns else False
    profile["是否爆仓"] = np.where(source_overflow | (profile["库容使用率%"] > 100), "是", "否")
    profile["日均处理柜量"] = (profile["近7天入库柜量"] + profile["近7天出库柜量"]) / 7
    profile["是否半托管仓"] = np.where(profile["仓库代码"].isin(HALF_MANAGED_WAREHOUSES), "是", "否")
    profile["是否FT分拣仓"] = np.where(profile["仓库代码"].isin(FT_WAREHOUSES), "是", "否")
    profile["是否小件仓"] = np.where(profile["仓库代码"].isin(SMALL_ITEM_WAREHOUSES), "是", "否")
    profile["LA18限制"] = np.where(profile["仓库代码"].eq("WPLA18"), "仅MLW01/AJ/AUK", "")

    ordered_cols = [
        "地区",
        "仓库代码",
        "仓库类型码",
        "是否半托管仓",
        "是否FT分拣仓",
        "是否小件仓",
        "LA18限制",
        "大货架搭建比例",
        "类型判定大货架比例",
        "库容(柜)",
        "在库柜量",
        "库容使用率%",
        "合理可进柜量",
        "是否爆仓",
        "日均处理柜量",
        "近7天入库柜量",
        "近7天出库柜量",
        "基础资料面积",
        "基础资料存储能力",
    ]
    profile = profile[ordered_cols].sort_values(["地区", "仓库代码"]).reset_index(drop=True)
    return profile


def load_movement_v2() -> pd.DataFrame:
    movement_path = BASE_DIR / "近60天出入库记录v2.xlsx"
    if not movement_path.exists():
        return pd.DataFrame(
            columns=["仓库", "产品代码", "近60天ToB出库件数", "近60天ToC出库件数", "近60天入库件数"]
        )

    frames: list[pd.DataFrame] = []
    xls = pd.ExcelFile(movement_path)
    for sheet in xls.sheet_names:
        if not sheet.startswith("Result"):
            continue
        df = pd.read_excel(
            movement_path,
            sheet_name=sheet,
            usecols=["warehouse_code", "product_barcode", "ToB出库数量", "ToC出库数量", "入库数量"],
        )
        frames.append(df)

    if not frames:
        return pd.DataFrame(
            columns=["仓库", "产品代码", "近60天ToB出库件数", "近60天ToC出库件数", "近60天入库件数"]
        )

    movement = pd.concat(frames, ignore_index=True)
    movement["仓库"] = clean_text(movement["warehouse_code"])
    movement["产品代码"] = clean_text(movement["product_barcode"])
    for col in ["ToB出库数量", "ToC出库数量", "入库数量"]:
        movement[col] = to_number(movement[col])
    movement = movement[(movement["仓库"] != "") & (movement["产品代码"] != "")]
    movement = (
        movement.groupby(["仓库", "产品代码"], as_index=False)[["ToB出库数量", "ToC出库数量", "入库数量"]]
        .sum()
        .rename(
            columns={
                "ToB出库数量": "近60天ToB出库件数_v2",
                "ToC出库数量": "近60天ToC出库件数_v2",
                "入库数量": "近60天入库件数_v2",
            }
        )
    )
    return movement


def load_inventory(warehouse_profile: pd.DataFrame) -> pd.DataFrame:
    needed_cols = [
        "仓库",
        "客户代码",
        "客户类型",
        "产品代码",
        "货型",
        "总体积-VOL",
        "库存数量-QTY",
        "托数-Pallets",
        "近60天入库件数",
        "近60天ToB出库件数",
        "近60天ToC出库件数",
    ]
    inv = pd.read_excel(BASE_DIR / "全量库存数据.xlsx", sheet_name="sheet1", usecols=needed_cols)
    for col in ["仓库", "客户代码", "客户类型", "产品代码", "货型"]:
        inv[col] = clean_text(inv[col])
    for col in [
        "总体积-VOL",
        "库存数量-QTY",
        "托数-Pallets",
        "近60天入库件数",
        "近60天ToB出库件数",
        "近60天ToC出库件数",
    ]:
        inv[col] = to_number(inv[col])

    inv = inv[(inv["仓库"] != "") & (inv["客户代码"] != "")]
    inv = inv[~inv["仓库"].isin(EXCLUDED_WAREHOUSES)].copy()
    inv = inv[inv["客户类型"].eq("普通")].copy()

    movement = load_movement_v2()
    if not movement.empty:
        inv = inv.merge(movement, on=["仓库", "产品代码"], how="left")
        inv["近60天出入库数据来源"] = np.where(inv["近60天入库件数_v2"].notna(), "近60天出入库记录v2", "近60天出入库记录v2-无记录")
        inv["近60天入库件数"] = inv["近60天入库件数_v2"].fillna(0)
        inv["近60天ToB出库件数"] = inv["近60天ToB出库件数_v2"].fillna(0)
        inv["近60天ToC出库件数"] = inv["近60天ToC出库件数_v2"].fillna(0)
        inv = inv.drop(columns=["近60天入库件数_v2", "近60天ToB出库件数_v2", "近60天ToC出库件数_v2"])
    else:
        inv["近60天出入库数据来源"] = "全量库存数据"
    inv["近60天出入库v2匹配"] = np.where(inv["近60天出入库数据来源"].eq("近60天出入库记录v2"), 1, 0)

    region_map = dict(zip(warehouse_profile["仓库代码"], warehouse_profile["地区"]))
    inv["地区"] = inv["仓库"].map(region_map)
    inv["地区"] = inv["地区"].fillna(inv["仓库"].map(guess_region))
    inv = inv[inv["地区"].isin(REGION_ORDER)].copy()
    return inv


def load_revenue() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    revenue = pd.read_excel(BASE_DIR / "2026年收入.xlsx")
    revenue["仓库"] = clean_text(revenue["仓库"])
    revenue["客户"] = clean_text(revenue["客户"])
    revenue = revenue[(revenue["仓库"] != "") & (revenue["客户"] != "")]
    revenue = revenue[~revenue["仓库"].isin(EXCLUDED_WAREHOUSES)].copy()
    revenue["月份"] = pd.to_datetime(revenue["月份"], errors="coerce")
    for col in ["物流总收入", "操作总收入", "仓租总收入"]:
        revenue[col] = to_number(revenue[col])
    revenue["总收入"] = revenue["物流总收入"] + revenue["操作总收入"] + revenue["仓租总收入"]
    revenue["收入月份"] = revenue["月份"].dt.to_period("M").astype(str)

    month_positive = (
        revenue.groupby(["客户", "收入月份"], as_index=False)["总收入"].sum().query("总收入 > 0")
    )
    month_counts = month_positive.groupby("客户")["收入月份"].nunique().rename("有收入月份数")

    cust = revenue.groupby("客户", as_index=False)[["物流总收入", "操作总收入", "仓租总收入", "总收入"]].sum()
    cust = cust.merge(month_counts, on="客户", how="left")
    cust["有收入月份数"] = cust["有收入月份数"].fillna(0).astype(int)
    denom = cust["有收入月份数"].replace(0, np.nan)
    for col in ["物流总收入", "操作总收入", "仓租总收入", "总收入"]:
        cust[f"{col}月均"] = (cust[col] / denom).fillna(0)
    cust = cust.rename(columns={"客户": "客户代码"})

    wh_cust = revenue.groupby(["仓库", "客户"], as_index=False)[
        ["物流总收入", "操作总收入", "仓租总收入", "总收入"]
    ].sum()
    for col in ["物流总收入", "操作总收入", "仓租总收入", "总收入"]:
        wh_cust[f"{col}月均"] = wh_cust[col] / 6

    wh_month = revenue.groupby("仓库", as_index=False)["总收入"].sum()
    wh_month["当前月收入"] = wh_month["总收入"] / 6
    wh_month = wh_month[["仓库", "当前月收入"]]
    return cust, wh_cust, wh_month


def load_special_lock_rules() -> pd.DataFrame:
    special_path = BASE_DIR / "客户锁仓特殊要求.xlsx"
    if not special_path.exists():
        return pd.DataFrame(columns=["客户代码", "区域", "主仓", "辅仓", "规则来源"])

    raw = pd.read_excel(special_path, sheet_name=0, header=None)
    if len(raw) < 3:
        return pd.DataFrame(columns=["客户代码", "区域", "主仓", "辅仓", "规则来源"])

    top_headers = raw.iloc[0].fillna("").astype(str).str.strip().tolist()
    sub_headers = raw.iloc[1].fillna("").astype(str).str.strip().tolist()
    customer_col = next(
        (idx for idx, value in enumerate(sub_headers) if value in {"客户代码", "客户", "CustomerCode"}),
        0,
    )

    region_by_col: dict[int, str] = {}
    current_region = ""
    for idx, value in enumerate(top_headers):
        if idx == customer_col:
            continue
        if value and not value.startswith("Unnamed"):
            current_region = value
        if current_region:
            region_by_col[idx] = current_region

    groups: list[tuple[str, int, int | None]] = []
    for idx, header in enumerate(sub_headers):
        if header != "主仓" or idx not in region_by_col:
            continue
        region = region_by_col[idx]
        aux_col = next(
            (
                aux_idx
                for aux_idx in range(idx + 1, len(sub_headers))
                if region_by_col.get(aux_idx) == region and sub_headers[aux_idx] == "辅仓"
            ),
            None,
        )
        groups.append((region, idx, aux_col))

    rows: list[dict] = []
    for row_idx in range(2, len(raw)):
        customer = str(raw.iat[row_idx, customer_col] if pd.notna(raw.iat[row_idx, customer_col]) else "").strip()
        if not customer:
            continue
        for region, main_col, aux_col in groups:
            main = str(raw.iat[row_idx, main_col] if pd.notna(raw.iat[row_idx, main_col]) else "").strip()
            aux = str(raw.iat[row_idx, aux_col] if aux_col is not None and pd.notna(raw.iat[row_idx, aux_col]) else "").strip()
            if main:
                rows.append(
                    {
                        "客户代码": customer,
                        "区域": region,
                        "主仓": main,
                        "辅仓": aux,
                        "规则来源": "客户锁仓特殊要求",
                    }
                )
    return pd.DataFrame(rows).drop_duplicates(["客户代码", "区域"], keep="first")


def load_lock_reference() -> tuple[dict[tuple[str, str], dict], pd.DataFrame, pd.DataFrame]:
    special_df = load_special_lock_rules()
    special_keys = set(zip(special_df.get("客户代码", []), special_df.get("区域", [])))
    override_rows = special_df.to_dict("records")

    # Keep legacy locks only where the new special file has no explicit rule.
    for (customer, region), (main, aux) in LOCKIN_OVERRIDES.items():
        if (customer, region) in special_keys:
            continue
        override_rows.append(
            {
                "客户代码": customer,
                "区域": region,
                "主仓": main,
                "辅仓": aux or "",
                "规则来源": "历史内置锁仓规则",
            }
        )

    override_df = pd.DataFrame(override_rows)
    if not override_df.empty:
        override_df = override_df.sort_values(["区域", "客户代码", "规则来源"]).reset_index(drop=True)
    lock_rules = {
        (row["客户代码"], row["区域"]): {
            "main": row["主仓"],
            "aux": row["辅仓"] if row["辅仓"] else None,
            "source": row["规则来源"],
        }
        for _, row in override_df.iterrows()
    }

    lock_path = BASE_DIR / "客户锁仓清单---不展示半托管客户.xlsx"
    reference_rows: list[dict] = []
    if lock_path.exists():
        xls = pd.ExcelFile(lock_path)
        for sheet in xls.sheet_names:
            try:
                df = pd.read_excel(lock_path, sheet_name=sheet)
            except Exception:
                continue
            if not {"客户", "主力仓"}.issubset(set(df.columns)):
                continue
            df["客户"] = clean_text(df["客户"])
            df["主力仓"] = clean_text(df["主力仓"])
            if "辅助仓" not in df.columns:
                df["辅助仓"] = ""
            df["辅助仓"] = clean_text(df["辅助仓"])
            if "客户类型" not in df.columns:
                df["客户类型"] = ""
            df["客户类型"] = clean_text(df["客户类型"])
            if "客户调整说明" not in df.columns:
                df["客户调整说明"] = ""
            df["客户调整说明"] = clean_text(df["客户调整说明"])
            df = df[(df["客户"] != "") & (df["主力仓"] != "")]
            df = df[~df["客户类型"].str.contains("半托管", na=False)]
            if "半托管" in sheet:
                continue
            for _, row in df.iterrows():
                reference_rows.append(
                    {
                        "来源Sheet": sheet,
                        "区域": sheet if sheet in REGION_ORDER else "",
                        "客户代码": row["客户"],
                        "主力仓": row["主力仓"],
                        "辅助仓": row["辅助仓"],
                        "客户类型": row["客户类型"],
                        "客户调整说明": row["客户调整说明"],
                    }
                )
    reference_df = pd.DataFrame(reference_rows)
    if not reference_df.empty:
        reference_df = reference_df.sort_values(["来源Sheet", "客户代码"]).reset_index(drop=True)
    return lock_rules, override_df, reference_df


def build_customer_profiles(inv: pd.DataFrame, customer_revenue: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    total = inv.groupby("客户代码").agg(
        总体积=("总体积-VOL", "sum"),
        总数量=("库存数量-QTY", "sum"),
        托数=("托数-Pallets", "sum"),
        SKU数=("产品代码", "nunique"),
        近60天出入库v2匹配SKU行数=("近60天出入库v2匹配", "sum"),
        近60天入库件数=("近60天入库件数", "sum"),
        近60天ToB出库件数=("近60天ToB出库件数", "sum"),
        近60天ToC出库件数=("近60天ToC出库件数", "sum"),
    )
    total["总柜量"] = total["总体积"] / CBM_PER_CONTAINER
    total["近60天出库件数"] = total["近60天ToB出库件数"] + total["近60天ToC出库件数"]
    total["近60天日均处理件数"] = (
        total["近60天入库件数"] + total["近60天出库件数"]
    ) / 60
    total["月周转率"] = np.where(
        total["总数量"] > 0,
        total["近60天出库件数"] / 2 / total["总数量"],
        0,
    )
    total["toB出库占比"] = np.where(
        total["近60天出库件数"] > 0,
        total["近60天ToB出库件数"] / total["近60天出库件数"],
        0,
    )

    inv_type = inv.copy()
    inv_type["地堆友好体积"] = np.where(inv_type["货型"].isin(FLOOR_FRIENDLY_TYPES), inv_type["总体积-VOL"], 0)
    inv_type["货架友好体积"] = np.where(inv_type["货型"].isin(RACK_FRIENDLY_TYPES), inv_type["总体积-VOL"], 0)
    inv_type["中性体积"] = np.where(inv_type["货型"].isin(NEUTRAL_TYPES), inv_type["总体积-VOL"], 0)
    type_dist = inv_type.groupby("客户代码")[["地堆友好体积", "货架友好体积", "中性体积"]].sum()
    total = total.join(type_dist, how="left").fillna(0)
    total["地堆友好%"] = np.where(total["总体积"] > 0, total["地堆友好体积"] / total["总体积"] * 100, 0)
    total["货架友好%"] = np.where(total["总体积"] > 0, total["货架友好体积"] / total["总体积"] * 100, 0)
    total["中性%"] = np.where(total["总体积"] > 0, total["中性体积"] / total["总体积"] * 100, 0)

    profile = total.reset_index().merge(customer_revenue, on="客户代码", how="left")
    revenue_cols = [
        "物流总收入",
        "操作总收入",
        "仓租总收入",
        "总收入",
        "物流总收入月均",
        "操作总收入月均",
        "仓租总收入月均",
        "总收入月均",
        "有收入月份数",
    ]
    for col in revenue_cols:
        if col in profile.columns:
            profile[col] = profile[col].fillna(0)
    profile["仓租占比"] = np.where(profile["总收入"] > 0, profile["仓租总收入"] / profile["总收入"], 0)
    profile["操作费占比"] = np.where(profile["总收入"] > 0, profile["操作总收入"] / profile["总收入"], 0)

    conditions = [
        (profile["仓租占比"] > 0.4) & (profile["月周转率"] < 0.3),
        ((profile["操作费占比"] > 0.4) | (profile["月周转率"] >= 0.5)) & (profile["仓租占比"] < 0.4),
    ]
    profile["客户价值类型"] = np.select(conditions, ["底仓型", "操作费型"], default="平衡型")
    profile["是否小客户"] = np.where(profile["总柜量"] < SMALL_CLIENT_THRESHOLD_CABS, "是", "否")

    percent_cols = ["月周转率", "toB出库占比", "仓租占比", "操作费占比"]
    for col in percent_cols:
        profile[f"{col}%"] = profile[col] * 100
    profile = profile.drop(columns=percent_cols)

    region = inv.groupby(["客户代码", "地区"]).agg(
        区域体积=("总体积-VOL", "sum"),
        区域数量=("库存数量-QTY", "sum"),
        区域SKU数=("产品代码", "nunique"),
        区域近60天出入库v2匹配SKU行数=("近60天出入库v2匹配", "sum"),
        区域近60天入库件数=("近60天入库件数", "sum"),
        区域近60天ToB出库件数=("近60天ToB出库件数", "sum"),
        区域近60天ToC出库件数=("近60天ToC出库件数", "sum"),
    ).reset_index()
    region["区域柜量"] = region["区域体积"] / CBM_PER_CONTAINER
    region["区域近60天出库件数"] = region["区域近60天ToB出库件数"] + region["区域近60天ToC出库件数"]
    region["区域近60天日均处理件数"] = (
        region["区域近60天入库件数"] + region["区域近60天出库件数"]
    ) / 60
    region["区域ToB出库占比"] = np.where(
        region["区域近60天出库件数"] > 0,
        region["区域近60天ToB出库件数"] / region["区域近60天出库件数"],
        0.5,
    )
    region["区域平均单件体积"] = np.where(region["区域数量"] > 0, region["区域体积"] / region["区域数量"], 0)
    region["区域日均处理柜量"] = (
        region["区域近60天日均处理件数"] * region["区域平均单件体积"] / CBM_PER_CONTAINER
    )
    region["预测月入库柜量"] = (
        region["区域近60天入库件数"] * region["区域平均单件体积"] / CBM_PER_CONTAINER / 2
    )
    region["预测月出库柜量"] = (
        region["区域近60天出库件数"] * region["区域平均单件体积"] / CBM_PER_CONTAINER / 2
    )

    wh_region = inv.groupby(["客户代码", "地区", "仓库"], as_index=False).agg(
        仓库体积=("总体积-VOL", "sum"),
        仓库数量=("库存数量-QTY", "sum"),
        仓库SKU数=("产品代码", "nunique"),
    )
    wh_region["仓库柜量"] = wh_region["仓库体积"] / CBM_PER_CONTAINER
    wh_region = wh_region.merge(region[["客户代码", "地区", "区域体积"]], on=["客户代码", "地区"], how="left")
    wh_region["仓库体积占比"] = np.where(
        wh_region["区域体积"] > 0,
        wh_region["仓库体积"] / wh_region["区域体积"],
        0,
    )
    wh_region = wh_region.sort_values(
        ["客户代码", "地区", "仓库体积"], ascending=[True, True, False]
    )
    wh_region["库存仓排名"] = wh_region.groupby(["客户代码", "地区"]).cumcount() + 1
    top1 = wh_region[wh_region["库存仓排名"].eq(1)][
        ["客户代码", "地区", "仓库", "仓库体积", "仓库柜量", "仓库体积占比"]
    ].rename(
        columns={
            "仓库": "当前最大库存仓",
            "仓库体积": "当前最大仓体积",
            "仓库柜量": "当前最大仓柜量",
            "仓库体积占比": "当前最大仓占比",
        }
    )
    top2 = wh_region[wh_region["库存仓排名"].eq(2)][
        ["客户代码", "地区", "仓库", "仓库体积", "仓库柜量"]
    ].rename(
        columns={
            "仓库": "第二库存仓",
            "仓库体积": "第二库存仓体积",
            "仓库柜量": "第二库存仓柜量",
        }
    )
    region = region.merge(top1, on=["客户代码", "地区"], how="left").merge(
        top2, on=["客户代码", "地区"], how="left"
    )
    for col in ["当前最大库存仓", "第二库存仓"]:
        region[col] = region[col].fillna("")
    for col in ["当前最大仓体积", "当前最大仓柜量", "当前最大仓占比", "第二库存仓体积", "第二库存仓柜量"]:
        region[col] = region[col].fillna(0)

    profile = profile.sort_values("总柜量", ascending=False).reset_index(drop=True)
    return profile, region, wh_region


def build_matching(
    warehouse_profile: pd.DataFrame,
    customer_profile: pd.DataFrame,
    customer_region: pd.DataFrame,
    customer_warehouse: pd.DataFrame,
    lock_rules: dict[tuple[str, str], dict],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    wh_candidates = warehouse_profile[warehouse_profile["仓库类型码"].ne("FT")].copy()
    wh_lookup = warehouse_profile.set_index("仓库代码").to_dict("index")
    cust_lookup = customer_profile.set_index("客户代码").to_dict("index")
    stock_share_lookup = {
        (row["客户代码"], row["地区"], row["仓库"]): float(row["仓库体积占比"])
        for _, row in customer_warehouse.iterrows()
    }
    detail_rows: list[dict] = []
    summary_rows: list[dict] = []

    for _, region_row in customer_region.iterrows():
        customer = region_row["客户代码"]
        region = region_row["地区"]
        cust = cust_lookup.get(customer, {})
        floor_pct = float(cust.get("地堆友好%", 0)) / 100
        rack_pct = float(cust.get("货架友好%", 0)) / 100
        neutral_pct = float(cust.get("中性%", 0)) / 100
        region_cabs = float(region_row["区域柜量"])
        tob_ratio = float(region_row["区域ToB出库占比"])
        daily_cabs = float(region_row["区域日均处理柜量"])
        current_max_wh = str(region_row.get("当前最大库存仓", "") or "")
        current_max_volume = float(region_row.get("当前最大仓体积", 0) or 0)
        current_max_cabs = float(region_row.get("当前最大仓柜量", 0) or 0)
        current_max_share = float(region_row.get("当前最大仓占比", 0) or 0)
        second_wh = str(region_row.get("第二库存仓", "") or "")
        second_volume = float(region_row.get("第二库存仓体积", 0) or 0)
        second_cabs = float(region_row.get("第二库存仓柜量", 0) or 0)
        available = wh_candidates[wh_candidates["地区"].eq(region)].copy()
        available = available[
            ~((available["仓库代码"].eq("WPLA18")) & (~pd.Series(customer, index=available.index).isin(LA18_ALLOWED_CUSTOMERS)))
        ]

        rows_for_pair: list[dict] = []
        for _, wh in available.iterrows():
            warehouse = wh["仓库代码"]
            wh_type = wh["仓库类型码"]
            is_overflow = wh["是否爆仓"] == "是"
            candidate_share = stock_share_lookup.get((customer, region, warehouse), 0.0)
            inertia_score = score_stock_inertia(candidate_share, warehouse == current_max_wh)
            type_score = score_type_match(wh_type, floor_pct, rack_pct, neutral_pct, max_score=25)
            cap_score = score_capacity(is_overflow, float(wh["合理可进柜量"]), region_cabs, max_score=25)
            bc_score = score_bc_match(wh_type, tob_ratio)
            throughput_score = score_throughput(float(wh["日均处理柜量"]), daily_cabs)
            region_score = 10
            total_score = round(inertia_score + cap_score + type_score + bc_score + throughput_score + region_score, 2)
            capacity = float(wh["合理可进柜量"])
            capacity_coverage = capacity / region_cabs * 100 if region_cabs > 0 else np.nan
            capacity_enough = "是" if (not is_overflow and capacity >= region_cabs and region_cabs > 0) else "否"
            row = {
                "客户代码": customer,
                "区域": region,
                "候选仓": warehouse,
                "仓库类型码": wh_type,
                "区域柜量": round(region_cabs, 4),
                "当前最大库存仓": current_max_wh,
                "当前最大仓体积": round(current_max_volume, 4),
                "当前最大仓柜量": round(current_max_cabs, 4),
                "当前最大仓占比%": round(current_max_share * 100, 2),
                "第二库存仓": second_wh,
                "第二库存仓体积": round(second_volume, 4),
                "第二库存仓柜量": round(second_cabs, 4),
                "候选仓当前库存占比%": round(candidate_share * 100, 2),
                "地堆友好%": round(floor_pct * 100, 2),
                "货架友好%": round(rack_pct * 100, 2),
                "中性%": round(neutral_pct * 100, 2),
                "区域ToB出库占比%": round(tob_ratio * 100, 2),
                "库存惯性得分": inertia_score,
                "库容匹配得分": cap_score,
                "货型匹配得分": type_score,
                "B/C匹配得分": bc_score,
                "处理量匹配得分": throughput_score,
                "区域匹配得分": region_score,
                "总分": total_score,
                "匹配等级": grade_score(total_score),
                "候选仓合理可进柜量": round(capacity, 4),
                "候选仓容量覆盖率%": round(capacity_coverage, 2) if not pd.isna(capacity_coverage) else np.nan,
                "候选仓容量是否足够": capacity_enough,
                "候选仓日均处理柜量": round(float(wh["日均处理柜量"]), 4),
                "候选仓是否爆仓": wh["是否爆仓"],
                "是否锁仓覆盖候选": "是" if (customer, region) in lock_rules else "否",
                "锁仓来源": lock_rules.get((customer, region), {}).get("source", ""),
            }
            rows_for_pair.append(row)
            detail_rows.append(row)

        rows_for_pair = sorted(rows_for_pair, key=lambda x: x["总分"], reverse=True)
        main = rows_for_pair[0] if rows_for_pair else None
        aux = rows_for_pair[1] if len(rows_for_pair) > 1 else None
        locked = (customer, region) in lock_rules
        lock_source = ""
        reason_prefix = ""
        if locked:
            rule = lock_rules[(customer, region)]
            main_wh, aux_wh = rule["main"], rule.get("aux")
            lock_source = rule.get("source", "")
            fallback_wh = wh_lookup.get(main_wh, {})
            fallback_cap = float(fallback_wh.get("合理可进柜量", 0) or 0)
            fallback_overflow = fallback_wh.get("是否爆仓", "")
            fallback_coverage = fallback_cap / region_cabs * 100 if region_cabs > 0 else np.nan
            main = next((r for r in rows_for_pair if r["候选仓"] == main_wh), None) or {
                "候选仓": main_wh,
                "总分": np.nan,
                "匹配等级": "",
                "候选仓合理可进柜量": fallback_cap,
                "候选仓容量覆盖率%": round(fallback_coverage, 2) if not pd.isna(fallback_coverage) else np.nan,
                "候选仓容量是否足够": "是" if fallback_overflow != "是" and fallback_cap >= region_cabs and region_cabs > 0 else "否",
                "候选仓是否爆仓": fallback_overflow,
            }
            aux = (
                next((r for r in rows_for_pair if r["候选仓"] == aux_wh), None)
                if aux_wh
                else None
            )
            if aux_wh and aux is None:
                aux = {"候选仓": aux_wh, "总分": np.nan, "匹配等级": ""}
            reason_prefix = f"{lock_source}硬锁仓；"

        main_cap = float(main.get("候选仓合理可进柜量", 0) or 0) if main else 0
        main_enough = main.get("候选仓容量是否足够", "否") if main else "否"
        split_cabs = max(0, region_cabs - main_cap) if main else region_cabs
        capacity_risk = ""
        if main:
            if main.get("候选仓是否爆仓") == "是":
                capacity_risk = "主仓当前爆仓"
            elif main_enough != "是":
                capacity_risk = "主仓可进柜量不足，建议辅仓分流"
            elif main.get("候选仓") not in wh_lookup:
                capacity_risk = "主仓库容资料缺失"
        is_main_current_max = "是" if main and main.get("候选仓") == current_max_wh else "否"
        if main:
            reason = (
                f"{reason_prefix}主仓{main['候选仓']}：{main.get('匹配等级', '')}，"
                f"总分{main.get('总分', np.nan)}；"
            )
            if not locked:
                reason += (
                    f"当前最大库存仓{current_max_wh}占比{round(current_max_share * 100, 2)}%；"
                    f"库存惯性{main.get('库存惯性得分', np.nan)}/20、"
                    f"库容{main.get('库容匹配得分', np.nan)}/25、"
                    f"货型{main.get('货型匹配得分', np.nan)}/25、"
                    f"B/C{main.get('B/C匹配得分', np.nan)}/10、"
                    f"处理{main.get('处理量匹配得分', np.nan)}/10"
                )
            if capacity_risk:
                reason += capacity_risk if reason.endswith("；") else f"；{capacity_risk}"
        else:
            reason = "该区域无可用候选仓"

        summary_rows.append(
            {
                "客户代码": customer,
                "区域": region,
                "客户价值类型": cust.get("客户价值类型", ""),
                "区域体积": round(float(region_row["区域体积"]), 4),
                "区域柜量": round(region_cabs, 4),
                "区域SKU数": int(region_row["区域SKU数"]),
                "区域ToB出库占比%": round(tob_ratio * 100, 2),
                "区域日均处理柜量": round(daily_cabs, 4),
                "当前最大库存仓": current_max_wh,
                "当前最大仓体积": round(current_max_volume, 4),
                "当前最大仓柜量": round(current_max_cabs, 4),
                "当前最大仓占比%": round(current_max_share * 100, 2),
                "第二库存仓": second_wh,
                "第二库存仓体积": round(second_volume, 4),
                "第二库存仓柜量": round(second_cabs, 4),
                "预测月入库柜量": round(float(region_row["预测月入库柜量"]), 4),
                "预测月出库柜量": round(float(region_row["预测月出库柜量"]), 4),
                "主仓": main["候选仓"] if main else "",
                "主仓得分": main.get("总分", np.nan) if main else np.nan,
                "主仓等级": main.get("匹配等级", "") if main else "",
                "主仓是否当前最大库存仓": is_main_current_max,
                "主仓可进柜量": round(main_cap, 4),
                "主仓容量覆盖率%": round(main_cap / region_cabs * 100, 2) if region_cabs > 0 else np.nan,
                "主仓容量是否足够": main_enough,
                "建议辅仓分流柜量": round(split_cabs, 4),
                "容量风险说明": capacity_risk,
                "辅仓": aux["候选仓"] if aux else "",
                "辅仓得分": aux.get("总分", np.nan) if aux else np.nan,
                "辅仓等级": aux.get("匹配等级", "") if aux else "",
                "是否锁仓覆盖": "是" if locked else "否",
                "锁仓来源": lock_source,
                "分配原因": reason,
            }
        )

    detail = pd.DataFrame(detail_rows)
    summary = pd.DataFrame(summary_rows)
    if not summary.empty:
        summary["区域排序"] = summary["区域"].map({r: i for i, r in enumerate(REGION_ORDER)})
        summary = summary.sort_values(["客户代码", "区域排序"]).drop(columns="区域排序").reset_index(drop=True)
    return detail, summary


def build_business_prediction(
    warehouse_profile: pd.DataFrame, matching_summary: pd.DataFrame, warehouse_month_revenue: pd.DataFrame
) -> pd.DataFrame:
    warehouses = warehouse_profile[["地区", "仓库代码", "仓库类型码", "库容(柜)", "在库柜量", "库容使用率%", "是否爆仓"]].copy()

    main_alloc = matching_summary[matching_summary["主仓"].ne("")].groupby("主仓").agg(
        主仓客户数=("客户代码", "nunique"),
        主仓分配柜量=("区域柜量", "sum"),
        主仓预测月入库柜量=("预测月入库柜量", "sum"),
        主仓预测月出库柜量=("预测月出库柜量", "sum"),
    )
    aux_alloc = matching_summary[matching_summary["辅仓"].ne("")].groupby("辅仓").agg(
        辅仓客户数=("客户代码", "nunique"),
        辅仓分配柜量=("区域柜量", "sum"),
        辅仓预测月入库柜量=("预测月入库柜量", "sum"),
        辅仓预测月出库柜量=("预测月出库柜量", "sum"),
    )

    pred = warehouses.set_index("仓库代码").join(main_alloc, how="left").join(aux_alloc, how="left").fillna(0)
    for col in ["主仓客户数", "辅仓客户数"]:
        pred[col] = pred[col].astype(int)
    pred["辅仓分配柜量_0.3权重"] = pred["辅仓分配柜量"] * 0.3
    pred["预测在库柜量"] = pred["主仓分配柜量"] + pred["辅仓分配柜量_0.3权重"]
    pred["预测使用率%"] = np.where(pred["库容(柜)"] > 0, pred["预测在库柜量"] / pred["库容(柜)"] * 100, np.nan)
    pred["预测溢出"] = np.where(pred["预测使用率%"] > 100, "是", "否")
    pred.loc[(pred["库容(柜)"] <= 0) & (pred["预测在库柜量"] > 0), "预测溢出"] = "库容缺失"
    pred["120%锁仓风险"] = np.where(pred["预测使用率%"] > RISK_USAGE_THRESHOLD, "是", "否")
    pred["库容数据状态"] = np.where(pred["库容(柜)"] <= 0, "库容为0/缺失", "正常")

    inbound_weighted = pred["主仓预测月入库柜量"] + pred["辅仓预测月入库柜量"] * 0.3
    outbound_weighted = pred["主仓预测月出库柜量"] + pred["辅仓预测月出库柜量"] * 0.3
    pred["预测月入库柜量"] = inbound_weighted
    pred["预测月出库柜量"] = outbound_weighted

    wh_revenue = warehouse_month_revenue.rename(columns={"仓库": "仓库代码"}).set_index("仓库代码")
    pred = pred.join(wh_revenue, how="left")
    pred["当前月收入"] = pred["当前月收入"].fillna(0)
    valid = pred[(pred["当前月收入"] > 0) & (pred["在库柜量"] > 0)]
    global_revenue_per_cab = valid["当前月收入"].sum() / valid["在库柜量"].sum() if valid["在库柜量"].sum() > 0 else 0
    pred["每柜收入"] = np.where(pred["在库柜量"] > 0, pred["当前月收入"] / pred["在库柜量"], global_revenue_per_cab)
    pred["每柜收入"] = pred["每柜收入"].replace([np.inf, -np.inf], np.nan).fillna(global_revenue_per_cab)
    pred["预测月收入"] = pred["预测在库柜量"] * pred["每柜收入"]

    lock_contributors: dict[str, list[str]] = {wh: [] for wh in pred.index}
    locked_rows = matching_summary[matching_summary["是否锁仓覆盖"].eq("是")]
    for _, row in locked_rows.iterrows():
        customer_region = f"{row['客户代码']}-{row['区域']}"
        if row["主仓"] in lock_contributors:
            lock_contributors[row["主仓"]].append(f"{customer_region}(主)")
        if row["辅仓"] in lock_contributors:
            lock_contributors[row["辅仓"]].append(f"{customer_region}(辅)")
    pred["锁仓客户贡献"] = ["、".join(lock_contributors.get(wh, [])) for wh in pred.index]
    pred["120%风险锁仓客户"] = np.where(pred["120%锁仓风险"].eq("是"), pred["锁仓客户贡献"], "")

    pred = pred.reset_index().rename(columns={"index": "仓库代码"})
    numeric_cols = [
        "库容(柜)",
        "在库柜量",
        "库容使用率%",
        "主仓分配柜量",
        "辅仓分配柜量",
        "辅仓分配柜量_0.3权重",
        "预测在库柜量",
        "预测使用率%",
        "当前月收入",
        "每柜收入",
        "预测月收入",
        "预测月入库柜量",
        "预测月出库柜量",
    ]
    for col in numeric_cols:
        pred[col] = pred[col].astype(float).round(4)
    ordered = [
        "地区",
        "仓库代码",
        "仓库类型码",
        "库容数据状态",
        "库容(柜)",
        "在库柜量",
        "库容使用率%",
        "是否爆仓",
        "主仓客户数",
        "辅仓客户数",
        "主仓分配柜量",
        "辅仓分配柜量",
        "辅仓分配柜量_0.3权重",
        "预测在库柜量",
        "预测使用率%",
        "预测溢出",
        "120%锁仓风险",
        "锁仓客户贡献",
        "120%风险锁仓客户",
        "当前月收入",
        "每柜收入",
        "预测月收入",
        "预测月入库柜量",
        "预测月出库柜量",
    ]
    pred["地区排序"] = pred["地区"].map({r: i for i, r in enumerate(REGION_ORDER)})
    return pred.sort_values(["地区排序", "仓库代码"]).drop(columns="地区排序")[ordered].reset_index(drop=True)


def build_customer_matrix(customer_profile: pd.DataFrame, matching_summary: pd.DataFrame) -> pd.DataFrame:
    base = customer_profile[["客户代码", "客户价值类型", "总柜量"]].copy()
    base["总柜量"] = base["总柜量"].round(4)
    match_lookup = {
        (row["客户代码"], row["区域"]): row
        for _, row in matching_summary.iterrows()
    }
    rows = []
    for _, customer in base.iterrows():
        row = customer.to_dict()
        for region in REGION_ORDER:
            matched = match_lookup.get((customer["客户代码"], region))
            row[f"{region}柜量"] = round(float(matched["区域柜量"]), 4) if matched is not None else 0
            row[f"{region}当前最大库存仓"] = matched["当前最大库存仓"] if matched is not None else ""
            row[f"{region}当前最大仓占比%"] = matched["当前最大仓占比%"] if matched is not None else ""
            row[f"{region}主仓"] = matched["主仓"] if matched is not None else ""
            row[f"{region}辅仓"] = matched["辅仓"] if matched is not None else ""
            row[f"{region}主仓容量是否足够"] = matched["主仓容量是否足够"] if matched is not None else ""
            row[f"{region}建议辅仓分流柜量"] = matched["建议辅仓分流柜量"] if matched is not None else ""
            row[f"{region}分配原因"] = matched["分配原因"] if matched is not None else ""
        rows.append(row)
    return pd.DataFrame(rows)


def round_output_frames(frames: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    rounded = {}
    for name, df in frames.items():
        clean = df.copy().replace([np.inf, -np.inf], np.nan)
        for col in clean.select_dtypes(include=[np.number]).columns:
            if "数" in col and "柜" not in col and "收入" not in col and "%" not in col and "率" not in col:
                clean[col] = clean[col].round(0)
            else:
                clean[col] = clean[col].round(4)
        rounded[name] = clean
    return rounded


def write_excel(frames: dict[str, pd.DataFrame]) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output_path = OUTPUT_DIR / "仓库客户匹配矩阵_业务预测.xlsx"
    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        for sheet, df in frames.items():
            df.to_excel(writer, sheet_name=sheet[:31], index=False)

    from openpyxl import load_workbook
    from openpyxl.formatting.rule import CellIsRule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = load_workbook(output_path)
    header_fill = PatternFill("solid", fgColor="1F4E78")
    header_font = Font(color="FFFFFF", bold=True)
    thin = Side(style="thin", color="D9E2F3")
    border = Border(bottom=thin)
    warn_fill = PatternFill("solid", fgColor="FCE4D6")
    risk_fill = PatternFill("solid", fgColor="F4CCCC")

    for ws in wb.worksheets:
        ws.sheet_view.showGridLines = False
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for cell in ws[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = border
        for col_idx, column_cells in enumerate(ws.columns, start=1):
            values = [str(c.value) if c.value is not None else "" for c in column_cells[:200]]
            max_len = max([len(v) for v in values] + [8])
            width = min(max(max_len + 2, 10), 42)
            ws.column_dimensions[get_column_letter(col_idx)].width = width
        for row in ws.iter_rows(min_row=2):
            for cell in row:
                if isinstance(cell.value, (int, float)):
                    header = ws.cell(row=1, column=cell.column).value or ""
                    if "收入" in str(header) or "每柜" in str(header):
                        cell.number_format = '#,##0.00'
                    elif "%" in str(header) or "率" in str(header):
                        cell.number_format = '0.00'
                    else:
                        cell.number_format = '#,##0.00'
                cell.alignment = Alignment(vertical="top", wrap_text=False)
        headers = [cell.value for cell in ws[1]]
        if "预测使用率%" in headers:
            idx = headers.index("预测使用率%") + 1
            letter = get_column_letter(idx)
            ws.conditional_formatting.add(
                f"{letter}2:{letter}{ws.max_row}",
                CellIsRule(operator="greaterThan", formula=["120"], fill=risk_fill),
            )
            ws.conditional_formatting.add(
                f"{letter}2:{letter}{ws.max_row}",
                CellIsRule(operator="between", formula=["100", "120"], fill=warn_fill),
            )
    wb.save(output_path)
    return output_path


def make_visual_fragment(business: pd.DataFrame, matching_summary: pd.DataFrame, customer_matrix: pd.DataFrame) -> Path:
    VIS_DIR.mkdir(parents=True, exist_ok=True)
    fragment_path = VIS_DIR / "warehouse-customer-matching.html"

    pred = business.copy()
    pred["预测使用率%"] = pred["预测使用率%"].replace([np.inf, -np.inf], np.nan).fillna(0)
    pred_top = pred.sort_values("预测在库柜量", ascending=False).head(18)
    risk = pred[pred["120%锁仓风险"].eq("是") | pred["预测溢出"].ne("否")].copy()
    region_alloc = (
        matching_summary.groupby(["区域", "主仓"], as_index=False)["区域柜量"].sum()
        .rename(columns={"主仓": "仓库", "区域柜量": "主仓柜量"})
        .sort_values(["区域", "主仓柜量"], ascending=[True, False])
    )
    top_clients = customer_matrix.sort_values("总柜量", ascending=False).head(20)[
        ["客户代码", "客户价值类型", "总柜量", "美西主仓", "美东主仓", "美南主仓", "德国主仓", "英国主仓"]
    ]
    kpis = {
        "warehouseCount": int(len(business)),
        "customerCount": int(customer_matrix["客户代码"].nunique()),
        "riskCount": int((business["120%锁仓风险"] == "是").sum()),
        "predictedCabs": round(float(business["预测在库柜量"].sum()), 1),
    }
    data = {
        "kpis": kpis,
        "business": pred_top[
            ["仓库代码", "地区", "仓库类型码", "预测在库柜量", "预测使用率%", "预测溢出", "120%锁仓风险"]
        ].to_dict("records"),
        "risk": risk[
            ["仓库代码", "地区", "预测在库柜量", "预测使用率%", "预测溢出", "120%锁仓风险", "120%风险锁仓客户"]
        ].to_dict("records"),
        "regionAlloc": region_alloc.head(80).to_dict("records"),
        "topClients": top_clients.to_dict("records"),
    }
    data_json = json.dumps(data, ensure_ascii=False)

    fragment = f"""<div id="warehouse-customer-matching" class="viz-surface">
  <style>
    #warehouse-customer-matching {{
      color: var(--foreground);
      display: grid;
      gap: 16px;
    }}
    #warehouse-customer-matching .kpis {{
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 10px;
    }}
    #warehouse-customer-matching .viz-stat-value {{
      font-weight: 500;
    }}
    #warehouse-customer-matching .section {{
      display: grid;
      gap: 10px;
    }}
    #warehouse-customer-matching .bar-chart {{
      display: grid;
      gap: 7px;
    }}
    #warehouse-customer-matching .bar-row {{
      display: grid;
      grid-template-columns: 82px minmax(120px, 1fr) 74px;
      align-items: center;
      gap: 8px;
    }}
    #warehouse-customer-matching .track {{
      height: 16px;
      background: color-mix(in srgb, var(--muted) 60%, transparent);
      border-radius: 4px;
      overflow: hidden;
    }}
    #warehouse-customer-matching .fill {{
      height: 100%;
      background: var(--viz-series-1);
    }}
    #warehouse-customer-matching .fill.warn {{
      background: var(--viz-series-5);
    }}
    #warehouse-customer-matching .fill.risk {{
      background: var(--destructive);
    }}
    #warehouse-customer-matching table {{
      width: 100%;
      border-collapse: collapse;
    }}
    #warehouse-customer-matching th,
    #warehouse-customer-matching td {{
      text-align: left;
      padding: 7px 8px;
      border-bottom: 1px solid var(--border);
      vertical-align: top;
    }}
    #warehouse-customer-matching th {{
      font-weight: 500;
      color: var(--foreground);
    }}
    #warehouse-customer-matching .table-wrap {{
      overflow-x: auto;
    }}
    #warehouse-customer-matching .matrix {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
      gap: 8px;
    }}
    #warehouse-customer-matching .cell {{
      padding: 8px;
      border-bottom: 1px solid var(--border);
      display: grid;
      gap: 4px;
    }}
    #warehouse-customer-matching .cell strong {{
      font-weight: 500;
    }}
    @media (max-width: 620px) {{
      #warehouse-customer-matching .kpis {{
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }}
      #warehouse-customer-matching .bar-row {{
        grid-template-columns: 72px minmax(100px, 1fr) 58px;
      }}
    }}
  </style>
  <div class="kpis" aria-label="关键指标"></div>
  <div class="section">
    <h2>仓库预测使用率</h2>
    <div class="bar-chart" role="img" aria-label="按预测在库柜量排序的仓库使用率"></div>
  </div>
  <div class="section risk-section">
    <h2>溢出与锁仓风险</h2>
    <div class="table-wrap"><table class="risk-table"></table></div>
  </div>
  <div class="section">
    <h2>区域主仓分配矩阵</h2>
    <div class="matrix"></div>
  </div>
  <div class="section">
    <h2>Top客户主仓配置</h2>
    <div class="table-wrap"><table class="client-table"></table></div>
  </div>
  <script>
    (function () {{
      const root = document.getElementById('warehouse-customer-matching');
      const data = {data_json};
      const fmt = new Intl.NumberFormat('zh-CN', {{ maximumFractionDigits: 1 }});
      const kpiLabels = [
        ['warehouseCount', '参与仓库'],
        ['customerCount', '普通客户'],
        ['riskCount', '120%风险仓'],
        ['predictedCabs', '预测在库柜量']
      ];
      root.querySelector('.kpis').innerHTML = kpiLabels.map(([key, label]) => `
        <div class="card viz-stat">
          <div class="text-muted">${{label}}</div>
          <div class="viz-stat-value">${{fmt.format(data.kpis[key])}}</div>
        </div>`).join('');

      const maxUsage = Math.max(140, ...data.business.map(d => Number(d['预测使用率%']) || 0));
      root.querySelector('.bar-chart').innerHTML = data.business.map(d => {{
        const usage = Number(d['预测使用率%']) || 0;
        const cls = usage > 120 ? 'risk' : usage > 100 ? 'warn' : '';
        const width = Math.min(100, usage / maxUsage * 100);
        return `<div class="bar-row">
          <span class="text-small">${{d['仓库代码']}}</span>
          <div class="track" aria-label="${{d['仓库代码']}} 使用率 ${{fmt.format(usage)}}%">
            <div class="fill ${{cls}}" style="width:${{width}}%"></div>
          </div>
          <span class="text-small">${{fmt.format(usage)}}%</span>
        </div>`;
      }}).join('');

      function table(headers, rows) {{
        if (!rows.length) return '<tbody><tr><td>暂无风险项</td></tr></tbody>';
        return `<thead><tr>${{headers.map(h => `<th>${{h}}</th>`).join('')}}</tr></thead>
          <tbody>${{rows.map(r => `<tr>${{headers.map(h => `<td>${{r[h] ?? ''}}</td>`).join('')}}</tr>`).join('')}}</tbody>`;
      }}

      const riskHeaders = ['仓库代码', '地区', '预测在库柜量', '预测使用率%', '预测溢出', '120%锁仓风险', '120%风险锁仓客户'];
      root.querySelector('.risk-table').innerHTML = table(riskHeaders, data.risk.map(r => ({{
        ...r,
        '预测在库柜量': fmt.format(Number(r['预测在库柜量']) || 0),
        '预测使用率%': `${{fmt.format(Number(r['预测使用率%']) || 0)}}%`
      }})));

      root.querySelector('.matrix').innerHTML = data.regionAlloc.map(r => `
        <div class="cell">
          <strong>${{r['区域']}} · ${{r['仓库']}}</strong>
          <span class="text-small">主仓分配 ${{fmt.format(Number(r['主仓柜量']) || 0)}} 柜</span>
        </div>`).join('');

      const clientHeaders = ['客户代码', '客户价值类型', '总柜量', '美西主仓', '美东主仓', '美南主仓', '德国主仓', '英国主仓'];
      root.querySelector('.client-table').innerHTML = table(clientHeaders, data.topClients.map(r => ({{
        ...r,
        '总柜量': fmt.format(Number(r['总柜量']) || 0)
      }})));
    }})();
  </script>
</div>
"""
    fragment_path.write_text(fragment, encoding="utf-8")
    return fragment_path


def main() -> None:
    warehouse_profile = load_warehouse_profile()
    inventory = load_inventory(warehouse_profile)
    customer_revenue, warehouse_customer_revenue, warehouse_month_revenue = load_revenue()
    lock_rules, lock_override_df, lock_reference_df = load_lock_reference()
    customer_profile, customer_region, customer_warehouse = build_customer_profiles(inventory, customer_revenue)
    matching_detail, matching_summary = build_matching(
        warehouse_profile, customer_profile, customer_region, customer_warehouse, lock_rules
    )
    business_prediction = build_business_prediction(warehouse_profile, matching_summary, warehouse_month_revenue)
    customer_matrix = build_customer_matrix(customer_profile, matching_summary)

    frames = {
        "仓库画像": warehouse_profile,
        "客户画像": customer_profile,
        "客户区域库存分布": customer_warehouse,
        "匹配明细": matching_detail,
        "匹配汇总": matching_summary,
        "业务预测": business_prediction,
        "客户维度主辅仓": customer_matrix,
        "收入聚合_客户": customer_revenue.sort_values("总收入", ascending=False).reset_index(drop=True),
        "收入聚合_仓库客户": warehouse_customer_revenue.sort_values("总收入", ascending=False).reset_index(drop=True),
        "锁仓规则覆盖": lock_override_df,
    }
    if not lock_reference_df.empty:
        frames["锁仓清单参考"] = lock_reference_df
    frames = round_output_frames(frames)
    excel_path = write_excel(frames)
    json_paths = {name: str(write_json(name, df)) for name, df in frames.items()}
    fragment_path = make_visual_fragment(frames["业务预测"], frames["匹配汇总"], frames["客户维度主辅仓"])

    manifest = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "excel": str(excel_path),
        "json_dir": str(JSON_DIR),
        "json_files": json_paths,
        "visual_fragment": str(fragment_path),
        "counts": {name: int(len(df)) for name, df in frames.items()},
    }
    (OUTPUT_DIR / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
