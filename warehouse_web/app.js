const DATA_FILES = {
  warehouse: "data/仓库画像.json",
  customerProfile: "data/客户画像.json",
  customerWarehouse: "data/客户区域库存分布.json",
  matchSummary: "data/匹配汇总.json",
  customerMatrix: "data/客户维度主辅仓.json",
  forecast: "data/业务预测.json",
  rules: "data/锁仓规则覆盖.json",
  lockReference: "data/锁仓清单参考.json"
};

const REGION_ORDER = ["美西", "美东", "美南", "美中", "美东南", "德国", "英国"];
const tableState = {};
let DATA = {};

document.addEventListener("DOMContentLoaded", init);

async function init() {
  document.querySelectorAll(".tab-panel").forEach(panel => {
    panel.appendChild(document.getElementById("loading-template").content.cloneNode(true));
  });
  bindTabs();

  try {
    const entries = await Promise.all(
      Object.entries(DATA_FILES).map(async ([key, url]) => {
        const res = await fetch(url);
        if (!res.ok) throw new Error(`${url} 加载失败`);
        const payload = await res.json();
        return [key, payload.data || []];
      })
    );
    DATA = Object.fromEntries(entries);
    renderAll();
  } catch (error) {
    document.querySelectorAll(".tab-panel").forEach(panel => {
      panel.innerHTML = `<div class="card empty-state">数据加载失败：${escapeHtml(error.message)}。请通过HTTP服务访问页面。</div>`;
    });
  }
}

function bindTabs() {
  document.querySelectorAll(".tab").forEach(button => {
    button.addEventListener("click", () => {
      const tab = button.dataset.tab;
      document.querySelectorAll(".tab").forEach(item => {
        item.classList.toggle("is-active", item === button);
        item.setAttribute("aria-selected", item === button ? "true" : "false");
      });
      document.querySelectorAll(".tab-panel").forEach(panel => {
        panel.classList.toggle("is-active", panel.id === tab);
      });
    });
  });
}

function renderAll() {
  renderOverview();
  renderWarehouses();
  renderMatching();
  renderCustomerMatrix();
  renderForecast();
  renderRules();
}

function renderOverview() {
  const panel = document.getElementById("overview");
  const forecast = DATA.forecast;
  const matching = DATA.matchSummary;
  const matrix = DATA.customerMatrix;
  const warehouse = DATA.warehouse;
  const riskRows = forecast.filter(row => row["120%锁仓风险"] === "是");
  const overflowRows = forecast.filter(row => row["预测溢出"] !== "否");
  const totalPredicted = sum(forecast, "预测在库柜量");
  const totalRevenue = sum(forecast, "预测月收入");

  panel.innerHTML = `
    <div class="kpi-grid">
      ${kpi("参与仓库", warehouse.length, "已排除指定仓与非存储匹配仓")}
      ${kpi("普通客户", matrix.length, "客户维度主辅仓配置")}
      ${kpi("预测在库", `${formatNumber(totalPredicted)} 柜`, "主仓 + 辅仓0.3权重")}
      ${kpi("120%风险仓", riskRows.length, `溢出项 ${overflowRows.length} 个`)}
    </div>
    <div class="grid-2">
      <div class="card">
        <h2>预测使用率 Top 12</h2>
        <div id="overviewUsage"></div>
      </div>
      <div class="card">
        <h2>区域主仓分配柜量</h2>
        <div id="overviewRegion"></div>
      </div>
    </div>
    <div class="grid-2">
      <div class="card">
        <h2>客户价值类型</h2>
        <div id="overviewClientType"></div>
      </div>
      <div class="card">
        <h2>预测月收入</h2>
        <div class="kpi-value">${formatMoney(totalRevenue)}</div>
        <p class="chart-note">按各仓当前每柜收入估算，用于仓库资源配置对比。</p>
      </div>
    </div>
    <div class="card">
      <h2>风险仓明细</h2>
      <div id="overviewRiskTable"></div>
    </div>
  `;

  renderBars(
    document.getElementById("overviewUsage"),
    forecast
      .slice()
      .sort((a, b) => number(b["预测使用率%"]) - number(a["预测使用率%"]))
      .slice(0, 12),
    "仓库代码",
    "预测使用率%",
    value => `${formatNumber(value)}%`,
    row => number(row["预测使用率%"]) > 120 ? "bad" : number(row["预测使用率%"]) > 100 ? "warn" : ""
  );

  const regionRows = groupBySum(matching, "区域", "区域柜量")
    .sort((a, b) => REGION_ORDER.indexOf(a.name) - REGION_ORDER.indexOf(b.name));
  renderBars(document.getElementById("overviewRegion"), regionRows, "name", "value", value => `${formatNumber(value)} 柜`);

  const typeRows = groupByCount(DATA.customerProfile, "客户价值类型")
    .sort((a, b) => b.value - a.value);
  renderBars(document.getElementById("overviewClientType"), typeRows, "name", "value", value => `${formatNumber(value)} 客户`);

  renderTable("overviewRiskTable", {
    id: "overviewRisk",
    rows: overflowRows,
    pageSize: 12,
    columns: [
      col("仓库代码"),
      col("地区"),
      col("预测在库柜量", "number"),
      col("预测使用率%", "percent"),
      col("预测溢出", "badge"),
      col("120%锁仓风险", "badge"),
      col("120%风险锁仓客户")
    ]
  });
}

function renderWarehouses() {
  const panel = document.getElementById("warehouses");
  panel.innerHTML = `
    <div class="grid-2">
      <div class="card">
        <h2>仓库使用率</h2>
        <div id="warehouseUsage"></div>
      </div>
      <div class="card">
        <h2>仓库类型分布</h2>
        <div id="warehouseType"></div>
      </div>
    </div>
    <div class="card">
      <h2>仓库画像表</h2>
      <div id="warehouseTable"></div>
    </div>
  `;

  renderBars(
    document.getElementById("warehouseUsage"),
    DATA.warehouse
      .slice()
      .sort((a, b) => number(b["库容使用率%"]) - number(a["库容使用率%"]))
      .slice(0, 14),
    "仓库代码",
    "库容使用率%",
    value => `${formatNumber(value)}%`,
    row => number(row["库容使用率%"]) > 100 ? "bad" : number(row["库容使用率%"]) > 85 ? "warn" : ""
  );
  renderBars(document.getElementById("warehouseType"), groupByCount(DATA.warehouse, "仓库类型码"), "name", "value", value => `${value} 仓`);

  renderTable("warehouseTable", {
    id: "warehouseTable",
    rows: DATA.warehouse,
    filters: [
      selectFilter("地区", "地区"),
      selectFilter("仓库类型", "仓库类型码"),
      selectFilter("是否爆仓", "是否爆仓")
    ],
    columns: [
      col("地区"),
      col("仓库代码"),
      col("仓库类型码", "badge"),
      col("库容(柜)", "number"),
      col("在库柜量", "number"),
      col("库容使用率%", "percent"),
      col("合理可进柜量", "number"),
      col("是否爆仓", "badge"),
      col("日均处理柜量", "number"),
      col("是否半托管仓", "badge"),
      col("是否FT分拣仓", "badge"),
      col("LA18限制")
    ]
  });
}

function renderMatching() {
  const panel = document.getElementById("matching");
  panel.innerHTML = `
    <div class="card">
      <h2>客户 × 区域匹配矩阵</h2>
      <p class="table-note">展示每个客户在有库存区域的当前最大库存仓、锁仓来源、容量承接与主辅仓推荐。</p>
      <div id="matchingTable"></div>
    </div>
  `;
  renderTable("matchingTable", {
    id: "matchingTable",
    rows: DATA.matchSummary,
    filters: [
      selectFilter("区域", "区域"),
      selectFilter("客户价值类型", "客户价值类型"),
      selectFilter("锁仓覆盖", "是否锁仓覆盖"),
      selectFilter("主仓等级", "主仓等级")
    ],
    columns: [
      col("客户代码"),
      col("区域"),
      col("客户价值类型", "badge"),
      col("区域柜量", "number"),
      col("区域SKU数", "number"),
      col("当前最大库存仓"),
      col("当前最大仓占比%", "percent"),
      col("区域ToB出库占比%", "percent"),
      col("主仓"),
      col("主仓是否当前最大库存仓", "badge"),
      col("主仓得分", "number"),
      col("主仓等级", "badge"),
      col("主仓可进柜量", "number"),
      col("主仓容量是否足够", "badge"),
      col("建议辅仓分流柜量", "number"),
      col("辅仓"),
      col("辅仓得分", "number"),
      col("辅仓等级", "badge"),
      col("是否锁仓覆盖", "badge"),
      col("锁仓来源"),
      col("容量风险说明"),
      col("分配原因", "reason")
    ]
  });
}

function renderCustomerMatrix() {
  const panel = document.getElementById("customerMatrix");
  const columns = [
    col("客户代码"),
    col("客户价值类型", "badge"),
    col("总柜量", "number"),
    ...REGION_ORDER.flatMap(region => [
      col(`${region}柜量`, "number"),
      col(`${region}当前最大库存仓`),
      col(`${region}当前最大仓占比%`, "percent"),
      col(`${region}主仓`),
      col(`${region}辅仓`),
      col(`${region}主仓容量是否足够`, "badge"),
      col(`${region}建议辅仓分流柜量`, "number"),
      col(`${region}分配原因`, "reason")
    ])
  ];
  panel.innerHTML = `
    <div class="card">
      <h2>客户维度主辅仓配置</h2>
      <p class="table-note">每个客户一行，横向展示七大区域的柜量、当前最大库存仓、主辅仓、容量承接和分配原因。</p>
      <div id="customerMatrixTable"></div>
    </div>
  `;
  renderTable("customerMatrixTable", {
    id: "customerMatrixTable",
    rows: DATA.customerMatrix,
    filters: [selectFilter("客户价值类型", "客户价值类型")],
    pageSize: 30,
    columns
  });
}

function renderForecast() {
  const panel = document.getElementById("forecast");
  panel.innerHTML = `
    <div class="grid-2">
      <div class="card">
        <h2>预测使用率</h2>
        <div id="forecastUsage"></div>
      </div>
      <div class="card">
        <h2>预测月收入 Top 12</h2>
        <div id="forecastRevenue"></div>
      </div>
    </div>
    <div class="card">
      <h2>业务预测表</h2>
      <div id="forecastTable"></div>
    </div>
  `;
  renderBars(
    document.getElementById("forecastUsage"),
    DATA.forecast.slice().sort((a, b) => number(b["预测使用率%"]) - number(a["预测使用率%"])),
    "仓库代码",
    "预测使用率%",
    value => `${formatNumber(value)}%`,
    row => number(row["预测使用率%"]) > 120 ? "bad" : number(row["预测使用率%"]) > 100 ? "warn" : ""
  );
  renderBars(
    document.getElementById("forecastRevenue"),
    DATA.forecast
      .slice()
      .sort((a, b) => number(b["预测月收入"]) - number(a["预测月收入"]))
      .slice(0, 12),
    "仓库代码",
    "预测月收入",
    formatMoney
  );
  renderTable("forecastTable", {
    id: "forecastTable",
    rows: DATA.forecast,
    filters: [
      selectFilter("地区", "地区"),
      selectFilter("预测溢出", "预测溢出"),
      selectFilter("120%风险", "120%锁仓风险")
    ],
    columns: [
      col("地区"),
      col("仓库代码"),
      col("仓库类型码", "badge"),
      col("库容数据状态", "badge"),
      col("库容(柜)", "number"),
      col("在库柜量", "number"),
      col("主仓客户数", "number"),
      col("辅仓客户数", "number"),
      col("预测在库柜量", "number"),
      col("预测使用率%", "percent"),
      col("预测溢出", "badge"),
      col("120%锁仓风险", "badge"),
      col("锁仓客户贡献"),
      col("当前月收入", "money"),
      col("每柜收入", "money"),
      col("预测月收入", "money"),
      col("预测月入库柜量", "number"),
      col("预测月出库柜量", "number")
    ]
  });
}

function renderRules() {
  const panel = document.getElementById("rules");
  panel.innerHTML = `
    <div class="grid-2">
      <div class="card">
        <h2>核心规则</h2>
        <dl class="rules-list">
          <div><dt>排除仓库</dt><dd>WPLA13, WPNJ9, WPTO2, WPCHI3, WPGA4, WPGA7, DE01, UK01, WPUK3, WPUK4, DE05</dd></div>
          <div><dt>特殊仓库</dt><dd>半托管仓：WPLA16, WPCHI4, WPHOU4, WPPA2；FT分拣仓：WPLAG, WPNJG；LA18 仅接 MLW01, AJ, AUK。</dd></div>
          <div><dt>仓库类型</dt><dd>大货架比例 =0 为 FLOOR，0.01~0.29 为 FLOOR_MIX，0.3~0.5 为 MIXED，>0.5 为 RACK。</dd></div>
          <div><dt>货型分类</dt><dd>地堆友好：XL1, XL2, XL3, XL4, L2；货架友好：XS, S, M；中性：L1。</dd></div>
          <div><dt>关键常量</dt><dd>每柜体积 64.86 CBM；小客户阈值区域柜量小于 3 柜；锁仓风险阈值预测使用率大于 120%。</dd></div>
          <div><dt>近60天出入库口径</dt><dd>使用“近60天出入库记录v2”，按仓库+产品代码汇总 ToB出库数量、ToC出库数量和入库数量；无 v2 记录的当前库存 SKU 按近60天无动销处理。</dd></div>
          <div><dt>锁仓优先级</dt><dd>“客户锁仓特殊要求”优先级最高，表内客户严格按指定主仓/辅仓执行；未被特殊文件覆盖的历史锁仓规则作为补充。</dd></div>
          <div><dt>匹配评分</dt><dd>库存惯性 20 分、容量承接 25 分、货型 25 分、B/C 10 分、处理量 10 分、区域 10 分，按最高分选主仓、次高分选辅仓。</dd></div>
        </dl>
      </div>
      <div class="card">
        <h2>匹配等级</h2>
        <dl class="rules-list">
          <div><dt>A高匹配</dt><dd>总分 ≥ 75</dd></div>
          <div><dt>B中匹配</dt><dd>60 ≤ 总分 &lt; 75</dd></div>
          <div><dt>C低匹配</dt><dd>45 ≤ 总分 &lt; 60</dd></div>
          <div><dt>D不匹配</dt><dd>总分 &lt; 45</dd></div>
        </dl>
      </div>
    </div>
    <div class="card">
      <h2>锁仓规则覆盖</h2>
      <div id="rulesTable"></div>
    </div>
    <div class="card">
      <h2>锁仓清单参考</h2>
      <div id="lockReferenceTable"></div>
    </div>
  `;
  renderTable("rulesTable", {
    id: "rulesTable",
    rows: DATA.rules,
    pageSize: 20,
    columns: [col("客户代码"), col("区域"), col("主仓"), col("辅仓"), col("规则来源")]
  });
  renderTable("lockReferenceTable", {
    id: "lockReferenceTable",
    rows: DATA.lockReference,
    filters: [selectFilter("来源Sheet", "来源Sheet"), selectFilter("区域", "区域")],
    pageSize: 20,
    columns: [col("来源Sheet"), col("区域"), col("客户代码"), col("主力仓"), col("辅助仓"), col("客户类型"), col("客户调整说明")]
  });
}

function renderTable(containerId, config) {
  const container = document.getElementById(containerId);
  const state = tableState[config.id] || { page: 1, query: "", filters: {} };
  tableState[config.id] = state;
  const pageSize = config.pageSize || 50;
  const filters = config.filters || [];

  container.innerHTML = `
    <div class="controls">
      <label>搜索
        <input type="search" data-role="search" value="${escapeHtml(state.query)}" placeholder="客户、仓库、区域、原因">
      </label>
      ${filters.map(filter => `
        <label>${escapeHtml(filter.label)}
          <select data-filter="${escapeHtml(filter.key)}">
            <option value="">全部</option>
            ${uniqueOptions(config.rows, filter.key).map(option => `
              <option value="${escapeHtml(option)}" ${state.filters[filter.key] === option ? "selected" : ""}>${escapeHtml(option)}</option>
            `).join("")}
          </select>
        </label>
      `).join("")}
    </div>
    <div class="table-wrap"><table></table></div>
    <div class="pager">
      <span data-role="pageInfo"></span>
      <div class="pager-actions">
        <button type="button" data-role="prev">上一页</button>
        <button type="button" data-role="next">下一页</button>
      </div>
    </div>
  `;

  const searchInput = container.querySelector("[data-role='search']");
  searchInput.addEventListener("input", () => {
    state.query = searchInput.value;
    state.page = 1;
    drawTable();
  });
  container.querySelectorAll("[data-filter]").forEach(select => {
    select.addEventListener("change", () => {
      state.filters[select.dataset.filter] = select.value;
      state.page = 1;
      drawTable();
    });
  });
  container.querySelector("[data-role='prev']").addEventListener("click", () => {
    state.page = Math.max(1, state.page - 1);
    drawTable();
  });
  container.querySelector("[data-role='next']").addEventListener("click", () => {
    state.page += 1;
    drawTable();
  });

  function drawTable() {
    const filtered = filterRows(config.rows, state.query, state.filters);
    const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
    state.page = Math.min(state.page, totalPages);
    const start = (state.page - 1) * pageSize;
    const rows = filtered.slice(start, start + pageSize);
    const table = container.querySelector("table");
    table.innerHTML = `
      <thead><tr>${config.columns.map(column => `<th>${escapeHtml(column.label)}</th>`).join("")}</tr></thead>
      <tbody>
        ${rows.map(row => `<tr>${config.columns.map(column => renderCell(row, column)).join("")}</tr>`).join("")}
      </tbody>
    `;
    if (!rows.length) {
      table.querySelector("tbody").innerHTML = `<tr><td colspan="${config.columns.length}" class="empty-state">没有匹配记录</td></tr>`;
    }
    container.querySelector("[data-role='pageInfo']").textContent = `第 ${state.page} / ${totalPages} 页，共 ${filtered.length} 条`;
    container.querySelector("[data-role='prev']").disabled = state.page <= 1;
    container.querySelector("[data-role='next']").disabled = state.page >= totalPages;
  }

  drawTable();
}

function renderCell(row, column) {
  const raw = row[column.key];
  if (column.type === "number") return `<td class="number">${formatNumber(raw)}</td>`;
  if (column.type === "money") return `<td class="number">${formatMoney(raw)}</td>`;
  if (column.type === "percent") return `<td class="number">${formatNumber(raw)}%</td>`;
  if (column.type === "badge") return `<td>${badge(raw)}</td>`;
  if (column.type === "reason") return `<td><div class="reason">${escapeHtml(raw || "")}</div></td>`;
  return `<td>${escapeHtml(raw || "")}</td>`;
}

function renderBars(container, rows, labelKey, valueKey, valueFormatter, statusFn = () => "") {
  if (!rows.length) {
    container.innerHTML = `<div class="empty-state">暂无数据</div>`;
    return;
  }
  const max = Math.max(...rows.map(row => Math.abs(number(row[valueKey]))), 1);
  container.innerHTML = `
    <div class="bar-list">
      ${rows.map(row => {
        const value = number(row[valueKey]);
        const width = Math.max(1, Math.min(100, Math.abs(value) / max * 100));
        const status = statusFn(row);
        return `
          <div class="bar-row">
            <span>${escapeHtml(row[labelKey])}</span>
            <div class="bar-track"><div class="bar-fill ${status}" style="width:${width}%"></div></div>
            <span class="number">${escapeHtml(valueFormatter(value, row))}</span>
          </div>
        `;
      }).join("")}
    </div>
  `;
}

function filterRows(rows, query, filterValues) {
  const normalizedQuery = (query || "").trim().toLowerCase();
  return rows.filter(row => {
    if (normalizedQuery) {
      const haystack = Object.values(row).join(" ").toLowerCase();
      if (!haystack.includes(normalizedQuery)) return false;
    }
    return Object.entries(filterValues).every(([key, value]) => !value || String(row[key] || "") === value);
  });
}

function uniqueOptions(rows, key) {
  const values = [...new Set(rows.map(row => row[key]).filter(value => value !== null && value !== undefined && String(value).trim() !== "").map(String))];
  if (key === "区域" || key === "地区") {
    return values.sort((a, b) => REGION_ORDER.indexOf(a) - REGION_ORDER.indexOf(b));
  }
  return values.sort((a, b) => a.localeCompare(b, "zh-CN"));
}

function col(key, type = "text", label = key) {
  return { key, label, type };
}

function selectFilter(label, key) {
  return { label, key };
}

function kpi(label, value, note) {
  return `
    <div class="card">
      <div class="kpi-label">${escapeHtml(label)}</div>
      <div class="kpi-value">${escapeHtml(value)}</div>
      <div class="kpi-note">${escapeHtml(note)}</div>
    </div>
  `;
}

function badge(value) {
  const text = String(value || "");
  const className =
    text === "是" || text.includes("风险") || text.includes("缺失") || text.includes("溢出") || text.startsWith("D")
      ? "bad"
      : text === "否" || text.startsWith("A")
        ? "good"
        : text.startsWith("B") || text.startsWith("C") || text.includes("MIX") || text.includes("RACK") || text.includes("FLOOR")
          ? "warn"
          : "";
  return `<span class="badge ${className}">${escapeHtml(text || "-")}</span>`;
}

function groupBySum(rows, key, valueKey) {
  const map = new Map();
  rows.forEach(row => map.set(row[key], (map.get(row[key]) || 0) + number(row[valueKey])));
  return [...map.entries()].map(([name, value]) => ({ name, value }));
}

function groupByCount(rows, key) {
  const map = new Map();
  rows.forEach(row => {
    const name = row[key] || "未分类";
    map.set(name, (map.get(name) || 0) + 1);
  });
  return [...map.entries()].map(([name, value]) => ({ name, value }));
}

function sum(rows, key) {
  return rows.reduce((total, row) => total + number(row[key]), 0);
}

function number(value) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

function formatNumber(value) {
  return new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 }).format(number(value));
}

function formatMoney(value) {
  return new Intl.NumberFormat("zh-CN", {
    style: "currency",
    currency: "CNY",
    maximumFractionDigits: 0
  }).format(number(value));
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}
