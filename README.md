# ST_analysis — 台美股分析 MCP & Multi-Agent 系統

一套共用核心邏輯（`src/core/`）的台股／美股分析系統，對外提供三種輸出：

1. **GitHub Pages Dashboard**：純靜態 HTML + Tailwind + Plotly，每日由 GitHub Actions 更新 `docs/data.json`。
2. **LINE Bot**：FastAPI（可部署至 Google Cloud Run），支援每日推播、指令回測、記帳，資料存 Google Sheets。
3. **IG / Threads 圖卡**：Playwright 將真實數據渲染成 1080×1350 PNG，搭配附來源的短評文案。

並透過 **MCP Server** 與 `.claude/agents/` 的四個子代理（data_quant、news_analyst、dashboard_deployer、social_editor）分工協作。

---

## 最高鐵律

| 原則 | 實作方式 |
|---|---|
| **零假資料** | 任何外部 API 逾時／無資料一律回傳 `status: "error"`，不推估、不補值、不寫死數字。 |
| **嚴格溯源** | `src/core/` 每個公開函式回傳統一 envelope：`status`、`data`、`source_name`、`source_url`、`fetched_at`（ISO 8601）。 |
| **回測用還原股價** | 一律使用 Adjusted Close，回傳實際回測區間（首末交易日）與基準指數。 |
| **文案對應真實新聞** | 社群文案只能引用實際抓到的新聞；找不到明確原因時須寫明「無明確新聞原因」。 |

---

## 專案進度

- [ ] **Phase 1** — `uv` 專案初始化、`src/core/`（Schema、報價、新聞、還原股價回測）、pytest 真實連線驗證
- [ ] **Phase 2** — `src/mcp_server.py`、`.claude/agents/` 四個角色檔、`docs/` Dashboard、GitHub Actions
- [ ] **Phase 3** — `src/social_renderer.py`（IG/Threads 圖卡）、`src/line_bot.py`（Google Sheets + Cloud Run Dockerfile）

詳細變更請見 git log。
