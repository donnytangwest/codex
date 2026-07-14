# Warehouse Customer Matching Dashboard

静态网页用于展示仓库画像、客户区域匹配矩阵、客户维度主辅仓配置、业务预测与规则说明。

## 目录

- `index.html`：页面入口
- `styles.css`：页面样式
- `app.js`：数据加载、筛选、分页和图表逻辑
- `data/*.json`：由 Python 分析脚本导出的各 sheet JSON
- `assets/仓库客户匹配矩阵_业务预测.xlsx`：完整 Excel 输出

## 本地预览

```bash
python3 -m http.server 8080
```

然后访问 `http://127.0.0.1:8080/warehouse_web/`。
