# ST_analysis — 台美股分析 MCP & Multi-Agent 系統

一套共用核心邏輯（`src/core/`）的台股／美股分析系統，對外提供三種輸出：

1. **GitHub Pages Dashboard**：純靜態 HTML + Tailwind + Plotly，每日由 GitHub Actions 產生資料並部署。提供四類選股排行、近一年 K 線＋月／季／年線、可自訂的單筆／定期定額回測。
2. **LINE Bot**：FastAPI（可部署至 Google Cloud Run），支援每日推播、指令回測、記帳，資料存 Google Sheets。
3. **IG / Threads 圖卡**：Playwright 將真實數據渲染成 1080×1350 PNG，搭配附來源的短評文案。

並透過 **MCP Server** 與 `.claude/agents/` 的四個子代理（data_quant、news_analyst、dashboard_deployer、social_editor）分工協作。

---

## 最高鐵律

| 原則 | 實作方式 |
|---|---|
| **零假資料** | 任何外部 API 逾時／無資料一律回傳 `status: "error"`，不推估、不補值、不寫死數字。 |
| **嚴格溯源** | `src/core/` 每個公開函式回傳統一 envelope：`status`、`data`、`source_name`、`source_url`、`fetched_at`（ISO 8601）。 |
| **回測用還原股價** | 一律使用 Adjusted Close，回傳實際回測區間（首末交易日）與基準。 |
| **文案對應真實新聞** | 社群文案只能引用實際抓到的新聞；找不到明確原因時須寫明「無明確新聞原因」。 |

---

## 專案進度

- [x] **Phase 1** — `uv` 專案初始化、`src/core/`（Schema、報價、新聞、還原股價回測）、pytest 真實連線驗證
- [x] **Phase 2** — `src/mcp_server.py`、`.claude/agents/` 四個角色檔、`docs/` Dashboard、GitHub Actions
- [x] **Phase 2.1** — Dashboard 彈性化：四類選股排行＋自行輸入、K 線一年＋月／季／年線、回測可選單筆／定期定額與區間（待驗收）
- [ ] **Phase 3** — `src/social_renderer.py`（IG/Threads 圖卡）、`src/line_bot.py`（Google Sheets + Cloud Run Dockerfile）

詳細變更請見 `git log`。

---

## 快速開始

需求：[uv](https://docs.astral.sh/uv/)（會自動安裝 Python 3.12）。

```bash
uv sync                                # 安裝依賴
uv run pytest                          # 全部測試（含真實連線與瀏覽器渲染，約 1 分鐘）
uv run pytest -m "not live"            # 只跑離線測試（CI 使用）
uv run python -m src.build_dashboard   # 重新產生 docs/data.json 與 docs/data/series/（約 1 分鐘）
uv run python -m http.server -d docs 8000   # 本機預覽 Dashboard：http://localhost:8000
```

瀏覽器渲染測試需要 Playwright 的瀏覽器：執行 `uv run playwright install chromium`，或加上 `PW_CHANNEL=chrome` 改用系統已安裝的 Google Chrome。

在程式中使用：

```python
from src.core import get_quote, get_history, get_stock_news, search_news, run_backtest
from src.core.screener import screen_market

get_quote("2330")                      # 台積電即時報價（TWSE MIS）
get_quote("AAPL")                      # 美股最新日 K（Yahoo Finance）
get_history("6488", start="2025-01-01", end="2025-06-30")
get_stock_news("2330", limit=5, days=7)
run_backtest(["2330", "2454"], weights=[0.6, 0.4], start="2024-01-01", end="2024-12-31", rebalance="monthly")
run_backtest("0050", start="2021-01-01", mode="dca", contribution=10000, dca_day=6)   # 每月 6 日定期定額
screen_market("tw_stock", top_n=5)     # 台股個股：市值／成交量／漲幅／跌幅前 5
```

---

## 專案結構

```
ST_analysis/
├── pyproject.toml          # uv 專案設定（app 模式，不打包）
├── .mcp.json               # 註冊 MCP Server "st-analysis"（Claude Code 自動載入）
├── .claude/agents/         # 四個子代理：data_quant / news_analyst / dashboard_deployer / social_editor
├── .github/workflows/
│   └── update_dashboard.yml  # 平日每天兩次產生資料並部署 GitHub Pages
├── config/
│   └── dashboard.json      # 大盤清單、排行類別、自選清單、基準、回測預設（使用者設定，不是資料）
├── docs/                   # GitHub Pages
│   ├── index.html          # 純靜態：Tailwind CDN + Plotly CDN；回測在瀏覽器端計算
│   ├── data.json           # 由 build_dashboard 產生（不進版控），禁止手動編輯
│   └── data/series/        # 每檔標的的 K 線、還原股價、新聞（同上）
├── src/
│   ├── mcp_server.py       # MCP Server（stdio）
│   ├── build_dashboard.py  # 產生 Dashboard 資料的 CLI
│   └── core/               # 共用核心：所有資料抓取、回測（Phase 3 起含 Google Sheets）
│       ├── schema.py       # 防幻覺 Envelope：ok() / fail() / aggregate()
│       ├── http.py         # 共用 HTTP（逾時、UA、有限重試）
│       ├── symbols.py      # 台美股代號解析
│       ├── quotes.py       # 即時報價
│       ├── history.py      # 歷史日 K + Adjusted Close
│       ├── news.py         # 新聞（含非新聞內容過濾）
│       ├── backtest.py     # 投資組合回測（單筆／定期定額）
│       ├── screener.py     # 選股排行（台股官方 OpenAPI、美股 Yahoo 篩選器）
│       ├── series.py       # Dashboard 用 K 線＋均線＋長期還原股價
│       └── dashboard.py    # Dashboard 快照彙整
└── tests/                  # pytest；標記 live 的測試會真實連線
```

---

## MCP Server 與子代理

`.mcp.json` 把 `src/mcp_server.py` 註冊為 `st-analysis`。在本專案目錄開啟 Claude Code 時，會詢問是否啟用這個專案層級的 MCP Server，同意後即可使用。

| Tool | 說明 | 唯讀 |
|---|---|---|
| `get_quote` | 最新報價 | ✅ |
| `get_market_overview` | 多個指數報價（預設取 `config/dashboard.json` 的 market 清單） | ✅ |
| `screen_market` | 台股個股／台股ETF／美股個股／美股ETF 的市值、成交量、漲幅、跌幅前 N 名（附篩選條件） | ✅ |
| `get_history` | 日 K，預設只回最後 120 筆（`meta.rows_total` 註明總筆數） | ✅ |
| `get_stock_news` / `search_news` | 新聞，已濾除論壇貼文與資料頁 | ✅ |
| `run_backtest` | 回測（單筆＋再平衡，或每月定期定額）；預設省略逐日淨值曲線以節省篇幅 | ✅ |
| `build_dashboard_snapshot` | 重新抓取並寫入 `docs/data.json` 與 `docs/data/series/` | ✍️ 寫檔 |

| 子代理 | 職責 | 可用工具 |
|---|---|---|
| `data-quant` | 報價、排行、K 線、回測；每個數字附來源，回測必附實際區間、基準與投入方式 | quote / overview / screen / history / backtest |
| `news-analyst` | 把漲跌對應到實際新聞；找不到就寫「無明確新聞原因」 | news / quote |
| `dashboard-deployer` | 產生與檢查 Dashboard 資料、排查 Actions；禁止手改數字 | build_dashboard_snapshot、Read、Bash |
| `social-editor` | 約 100 字社群短評；數字照抄、原因必附新聞出處、附免責聲明 | quote / news |

---

## Dashboard 與 GitHub Pages

| 區塊 | 內容 |
|---|---|
| 大盤指數 | 加權、櫃買、S&P 500、NASDAQ、道瓊、費半 |
| 選股排行 | **台股個股／台股ETF／美股個股／美股ETF** 四類，各自切換 **市值／成交量／漲幅／跌幅前 5**；另有「自選清單」分頁與代號搜尋框。點選任一列即顯示該檔走勢 |
| 個股走勢 | **近一年日 K 線＋月線（MA20）、季線（MA60）、年線（MA240）**＋成交量、近 20 日資料表、近期新聞 |
| 投組回測 | 自行輸入標的與權重；**單筆投入**（可選再平衡頻率）或**每月定期定額**（金額、扣款日）；**回測區間**可用日期選擇或 1／3／5／10 年／全部快速鍵；可選基準。顯示組合 vs 基準 vs 累計投入本金曲線與績效指標 |

**資料集範圍**：每次更新抓取「排行上榜標的 ∪ 自選清單 ∪ 基準 ∪ 回測預設標的」（目前約 70 檔），每檔產生一個 `data/series/<代號>.json`，頁面點選時才載入。靜態網頁無法即時抓取任意代號；搜尋或回測不在資料集中的代號時，頁面會明確說明並建議加入 `config/dashboard.json` 的 `custom`，不會嘗試編造。

**排行口徑**（頁面上「排行計算方式與篩選條件」可展開查看）：

- 台股：證交所／櫃買中心 OpenAPI 的每日收盤行情＋已發行股數（ETF 為發行單位數），自行計算市值 = 收盤價 × 股數、漲跌幅 = 漲跌 ÷ 參考價。個股為 4 碼普通股（排除 TDR），ETF 為 00 開頭代號；範圍含上市與上櫃。
- 美股：Yahoo Finance 篩選器。為避免雞蛋水餃股與權證洗版，成交量／漲幅／跌幅排行套用流動性門檻：個股市值 ≥ 20 億美元、ETF 資產規模 ≥ 10 億美元，且價格 ≥ 5 美元、當日成交量 ≥ 10 萬股；只保留最新交易日的報價，並在本地依數值重新排序。
- 美股 ETF 的「市值」欄為資產規模（fund net assets）。

**瀏覽器端回測**：使用 `data/series` 內的 Adjusted Close，演算法與 `src/core/backtest.py` 相同，並以 Playwright 在測試中逐日比對兩邊結果（相對誤差 < 1e-10）。所選標的幣別不同（例如台股＋美股）時會拒絕執行，不做匯率假設；基準可跨幣別，但會加註警示。

**溯源與失敗處理**：每張卡片、排行、K 線、新聞、回測都附來源連結與抓取時間；失敗項目顯示紅框「資料取得失敗」與原因，頁首統計失敗數。

**圖表規範**：漲跌採台灣慣例紅漲綠跌並加上 ▲▼；均線使用同一藍色系由淺到深（週期越長越深，已驗證色盲可辨識）並以圖例＋線尾標籤標示；K 線與成交量分上下面板，不用雙 Y 軸；支援深色模式與手機版面；K 線與回測都附資料表。

**更新與部署**（`.github/workflows/update_dashboard.yml`）：週一至週五 UTC 05:40（台北 13:40，台股收盤後）與 UTC 21:30（美股收盤後），也可手動執行。流程為離線測試 → 產生資料 → `upload-pages-artifact` → `deploy-pages`。資料檔每天約 4 MB，**不進版控**，直接以 artifact 部署。全部來源失敗時不部署，線上保留上一版。

**啟用步驟**（推送到 GitHub 後由你操作）：

1. Settings → Pages → Build and deployment → Source 選「**GitHub Actions**」。
2. 到 Actions 頁面手動執行一次「Update Dashboard」，完成後 deploy job 會顯示網址。

---

## `src/core` API

所有函式都回傳 dict 格式的 envelope：

```jsonc
{
  "status": "ok",                       // 或 "error"
  "data": { ... },                      // error 時必為 null
  "source_name": "臺灣證券交易所 基本市況報導網站 (MIS)",
  "source_url": "https://mis.twse.com.tw/stock/api/getStockInfo.jsp?ex_ch=tse_2330.tw%7Cotc_2330.tw&json=1&delay=0",
  "fetched_at": "2026-12-19T00:50:08+00:00",
  "error": null,                        // error 時必填原因
  "meta": { ... }                       // 補充說明（請求區間、捨棄筆數等）
}
```

`Envelope` 驗證器強制：`ok` 時 data 不可為空（空資料自動降級為 error）、`error` 時不可夾帶 data、`source_url` 必須是 http(s)、`fetched_at` 必須含時區。

| 函式 | 說明 | 資料來源 |
|---|---|---|
| `get_quote(symbol, market=None)` | 最新報價（價格、昨收、漲跌幅、開高低、量、`as_of`） | 台股：TWSE MIS；美股：Yahoo Finance |
| `get_history(symbol, start, end)` | 日 K（原始 OHLC + `adj_close`），區間含頭尾 | Yahoo Finance |
| `get_stock_news(symbol, limit, days)` | 個股新聞（標題、摘要、發佈者、原文 URL、發佈時間） | 台股：Google News RSS；美股：Yahoo Finance |
| `search_news(query, market, limit, days)` | 關鍵字新聞（大盤、產業） | Google News RSS |
| `run_backtest(symbols, weights, start, end, benchmark, initial_capital, rebalance, mode, contribution, dca_day)` | 組合回測：累計投入、期末市值、總報酬、CAGR、XIRR、年化波動、Sharpe、最大回撤、淨值曲線 | Yahoo Finance Adjusted Close |
| `screen_market(category, top_n)`（`src.core.screener`） | 四類選股排行，附交易日、篩選條件與 warnings | 台股：TWSE／TPEx OpenAPI；美股：Yahoo Finance 篩選器 |

**代號規則**：`2330`、`2330.TW`、`6488.TWO`、`00878`、`TAIEX`／`^TWII`／`加權指數`、`TPEX`／`櫃買指數` 視為台股；其餘（`AAPL`、`BRK.B`、`^GSPC`）視為美股。也可用 `market="TW"|"US"` 明確指定。

### 回測口徑

- 價格一律 **Adjusted Close**（股利再投入、已還原分割）。
- **預設基準**：台股 `0050`、美股 `SPY`，都是含息 ETF，與還原股價口徑一致。若指定 `^TWII`、`^GSPC` 等價格指數，結果會標註「基準不含股利」。
- 多標的（含跨市場）只取**共同交易日**，不補值；捨棄天數寫進 `warnings`。
- 跨幣別組合以原幣計算報酬、不換匯，並在 `warnings` 中提示。
- **單筆投入**（`mode="lump_sum"`）：首日依權重買入，可選每月／每季／每年第一個交易日再平衡。
- **定期定額**（`mode="dca"`）：首筆於首個交易日投入，之後每月 `dca_day` 日（1–28，遇非交易日順延）依權重買入 `contribution`，不另做再平衡。基準以相同現金流模擬。
- 總報酬 = 期末市值 ÷ 累計投入 − 1；CAGR、年化波動、Sharpe、最大回撤以**時間加權報酬**計算（排除投入金額的影響）；XIRR 為**資金加權**年化報酬，定期定額請以 XIRR 為準。
- 未計交易成本與稅負；Sharpe 以無風險利率 0、每年 252 個交易日計。
- 回傳 `period.actual_start / actual_end`（實際首末交易日）與完整 `assumptions` 清單。

---

## 資料來源與已知限制

| 來源 | 用途 | 注意事項 |
|---|---|---|
| TWSE／TPEx OpenAPI | 台股選股排行（每日收盤行情、已發行股數） | 官方公開資料，盤後更新；上市與上櫃的資料日期不同時會寫入 warnings。 |
| TWSE MIS `getStockInfo.jsp` | 台股、加權／櫃買指數即時報價 | 證交所網站前端使用的 JSON 端點，**非正式公開 API**，格式可能變動。盤中快照偶爾沒有成交價（`z='-'`），這時直接回 error，不以委買賣價替代。 |
| Yahoo Finance（yfinance） | 美股報價、美股排行、全部歷史日 K、美股新聞 | 非官方套件，可能遭限流。觀察到 Yahoo 偶有最新一筆為 NaN（例如 `^TWII` 2026-12-18），這類資料列會丟棄並記錄於 `meta.dropped_nan_rows`。**Yahoo 沒有櫃買指數歷史資料**，`get_history("TPEX")` 會回 error。 |
| Google News RSS | 台股個股新聞、關鍵字新聞 | RSS 附帶的條款限定「個人、非商業的 feed reader 用途」。**Phase 3 若要把新聞內容用於公開發佈的 IG/Threads 圖卡，需先評估授權**，或改用其他新聞來源。連結為 Google 轉址 URL。結果中的論壇貼文（如 CMoney「股市爆料同學會」）與個股／ETF 資料頁會被濾除，筆數記於 `meta.filtered_non_news`。 |
| GitHub Actions 執行環境 | 每日更新 | 執行環境位於海外，**TWSE MIS 是否接受海外 IP 連線尚未實測**。若被擋，台股報價卡片會顯示「資料取得失敗」，其餘照常更新。 |

---

## 開發紀錄

### Phase 1（2026-12-19）

- 以 `uv` 建立 Python 3.12 專案；`src` 為套件根目錄（app 模式，不打包）。
- 完成 `src/core/` 七個模組，皆走統一 envelope。
- 測試共 65 項：離線 Schema／代號解析，以及真實連線的報價、歷史、新聞、回測。
  - 回測以獨立算法交叉驗算：單一標的報酬 = 還原股價首末比；每月再平衡以「持股股數」逐日模擬，與向量化實作比對；最大回撤由淨值曲線逐點重算。
  - 以 2330（季配息）驗證回測報酬等於還原股價報酬、且大於原始收盤價報酬，證明確實使用 Adj Close。
  - 以不可路由位址模擬來源逾時，確認回傳 error 且不夾帶任何資料。

### Phase 1 驗收修正（2026-12-19）

- 新聞過濾：Google News 結果中的論壇貼文與資料頁不是報導，不可作為漲跌原因。以 2026-12-19 實測標題歸納規則，例如「台股 加權指數」一次濾掉 16 則論壇貼文。

### Phase 2（2026-12-19）

- `src/mcp_server.py`：採 MCP Python SDK 2.4（`MCPServer`，即 1.x 的 FastMCP），提供 7 個 tools，並以 `.mcp.json` 註冊。
- `.claude/agents/`：四個子代理角色檔，各自限定可用工具並寫明溯源與防幻覺規則。
- `src/core/dashboard.py` ＋ `src/build_dashboard.py`：彙整快照（`schema.aggregate`），每個子項保留自己的溯源；全部失敗時不覆寫舊檔。
- `docs/index.html`：Tailwind 4.3.5 ＋ Plotly 4.3.1（CDN 鎖定版本）。外部標題一律 HTML 跳脫後才插入頁面，連結只接受 http(s)。
- `.github/workflows/update_dashboard.yml`：checkout v7、setup-uv v10；先跑離線測試，再產生並提交 data.json。
- 測試共 87 項（新增 17 項）：
  - MCP：同行程與真實 stdio 兩種連線。
  - Dashboard：每個子項都是合法 envelope；失敗項目原樣保留；全部失敗時不覆寫。
  - 瀏覽器渲染：以 Playwright 實際載入頁面，確認零 JS 錯誤、圖表繪出、失敗項目顯示錯誤卡片。

### Phase 2.1 — Dashboard 彈性化（2026-12-19）

依驗收回饋調整 Dashboard 三個面向：

1. **選股邏輯**：新增 `src/core/screener.py`，把寫死在設定檔的自選股改為四類（台股個股／台股ETF／美股個股／美股ETF）× 四種排行（市值／成交量／漲幅／跌幅）前 5 名，並保留自選清單與代號搜尋。
   - 台股排行用證交所／櫃買中心官方 OpenAPI 自行計算，範圍含上市與上櫃。
   - 美股的 Yahoo 篩選器實測有兩個問題：伺服器端的成交量排序和回傳數值對不上，成交量極低的標的（數百股）也會擠進漲幅榜。因此改為向 Yahoo 取 50 筆候選、在本地重新排序，並加上流動性門檻。門檻會在頁面上揭露。
2. **K 線**：新增 `src/core/series.py`，K 線改為近一年，加入月線 MA20、季線 MA60、年線 MA240。均線以原始收盤價計算，資料不足的點留空、不補值。
3. **回測**：`backtest.py` 新增定期定額（`mode="dca"`），並加入 XIRR（資金加權）與時間加權的波動、回撤。Dashboard 改在瀏覽器端計算，可自行輸入標的、權重、投入方式與回測區間。
- 資料檔改為每檔一個 `data/series/*.json`（約 70 檔、4 MB），頁面需要時才載入。資料檔不再進版控，workflow 改用 Pages artifact 部署。
- MCP 新增 `screen_market` tool，`run_backtest` 支援定期定額；`data-quant` 與 `dashboard-deployer` 角色檔同步更新。
- 測試共 111 項（新增 24 項）：
  - 排行：台股市值 = 收盤 × 股數、漲跌幅 = 漲跌 ÷ 參考價；各排行的排序與同一交易日；美股門檻確實套用；台積電必為台股市值第一（檢查股數欄位沒有接錯）。
  - 定期定額：以「逐筆買入股數」獨立模擬比對；XIRR 代回後 NPV ≈ 0；單筆投入時 XIRR 等於 CAGR。
  - 瀏覽器端回測與 Python 引擎逐日比對，涵蓋單筆（不再平衡／每季再平衡）與定期定額（6 日／28 日），淨值相對誤差 < 1e-10、指標誤差 < 1e-6。
  - 渲染：排行分頁、搜尋資料集外代號的提示、K 線三條均線、表單驗證、混幣別拒絕執行。測試還抓到一個 bug：設定檔未啟用台股個股時，排行區會空白。已修正為預設顯示第一個啟用的類別。
