# ST_analysis — 台美股分析 MCP & Multi-Agent 系統

## 系統流程

```mermaid
flowchart TB
    subgraph SRC["① 外部資料源"]
        direction LR
        TWSE["證交所／櫃買中心 OpenAPI<br/>台股排行・每日重大訊息"]
        MIS["證交所 MIS<br/>台股報價・指數"]
        YF["Yahoo Finance<br/>美股報價・還原股價・新聞"]
    end

    subgraph CORE["② src/core 共用核心"]
        FETCH["報價・歷史 K 線<br/>新聞・選股排行"]
        BT["回測（Adjusted Close）<br/>單筆／定期定額"]
        LEDGER["記帳・持倉<br/>訂閱名單"]
        ENV["<b>統一 envelope</b><br/>附來源網址與抓取時間<br/>抓不到就回 status: error"]
        FETCH --> BT
        FETCH --> ENV
        BT --> ENV
        LEDGER --> ENV
    end

    SHEETS[("Google Sheets")]

    TWSE --> FETCH
    MIS --> FETCH
    YF --> FETCH
    LEDGER <--> SHEETS

    subgraph OUT["③ 輸出"]
        DASH["<b>GitHub Pages Dashboard</b><br/>排行・K 線＋均線<br/>瀏覽器端回測<br/><i>GitHub Actions 平日更新</i>"]
        LINE["<b>LINE Bot</b><br/>FastAPI・Cloud Run<br/>/回測 /記帳 /報價 /訂閱<br/><i>Cloud Scheduler 推播快報</i>"]
        MCP["<b>MCP Server</b><br/>Claude Code 子代理<br/>data-quant<br/>news-analyst<br/>dashboard-deployer<br/>social-editor"]
    end

    ENV --> DASH
    ENV --> LINE
    ENV --> MCP

    subgraph SOCIAL["④ 社群圖卡（social-editor）"]
        DRAFT["依真實數據與新聞撰稿<br/>事實 → 新聞出處<br/>→ 觀察重點"]
        CHECK{{"文案檢查<br/>數字可溯源・寫明出處<br/>無操作建議・80～160 字"}}
        IG["<b>IG／Threads 圖卡</b><br/>1080×1350 PNG<br/>文案＋來源連結"]
        REDO["拒絕產圖<br/>列出問題，退回改寫"]
        DRAFT --> CHECK
        CHECK -->|通過| IG
        CHECK -->|不通過| REDO
    end

    MCP --> DRAFT
```

---

一套共用核心邏輯（`src/core/`）的台股／美股分析系統，對外提供三種輸出：

1. **GitHub Pages Dashboard**：純靜態 HTML + Tailwind + Plotly，每日由 GitHub Actions 產生資料並部署。提供四類選股排行、日 K 線＋月／季／年線（可切換月、季、年、五年時間尺度）、可自訂的單筆／定期定額回測。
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
- [x] **Phase 2.1** — Dashboard 彈性化：四類選股排行＋自行輸入、K 線一年＋月／季／年線、回測可選單筆／定期定額與區間
- [x] **Phase 3** — `src/social_renderer.py`（IG/Threads 圖卡）、`src/line_bot.py`（Google Sheets + Cloud Run Dockerfile）（2026-12-19 驗收通過）
- [ ] **Phase 4** — 上線部署：GitHub Pages 儀表板、LINE Bot 部署到 Cloud Run、真實 Google Sheets、Cloud Scheduler 每日快報（進行中）
  - [x] GitHub Pages 已上線：https://zhengkimi.github.io/ST_analysis/（平日台北 13:40 與美股收盤後自動更新）
  - [ ] LINE Bot：部署精靈 `scripts/deploy_line_bot.sh` 已完成，待建立 GCP 專案與 LINE 官方帳號後執行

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
uv run python -m src.social_renderer 2330   # 產生 IG/Threads 圖卡到 output/social/
uv run uvicorn src.line_bot:app --port 8080 # 本機啟動 LINE Bot（需 .env，見 .env.example）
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
├── templates/
│   └── ig_card.html        # IG/Threads 圖卡模板（1080×1350，不依賴外部資源）
├── Dockerfile              # LINE Bot → Google Cloud Run
├── .env.example            # LINE Bot 環境變數範例
├── src/
│   ├── mcp_server.py       # MCP Server（stdio）
│   ├── build_dashboard.py  # 產生 Dashboard 資料的 CLI
│   ├── social_renderer.py  # IG/Threads 圖卡＋文案防幻覺檢查
│   ├── line_bot.py         # LINE Bot（FastAPI）：webhook、每日快報推播
│   ├── line_commands.py    # LINE 指令解析與回覆文字
│   └── core/               # 共用核心：所有資料抓取、回測、Google Sheets 讀寫
│       ├── schema.py       # 防幻覺 Envelope：ok() / fail() / aggregate()
│       ├── http.py         # 共用 HTTP（逾時、UA、有限重試）
│       ├── symbols.py      # 台美股代號解析
│       ├── quotes.py       # 即時報價
│       ├── history.py      # 歷史日 K + Adjusted Close
│       ├── news.py         # 新聞（含非新聞內容過濾）
│       ├── backtest.py     # 投資組合回測（單筆／定期定額）
│       ├── screener.py     # 選股排行（台股官方 OpenAPI、美股 Yahoo 篩選器）
│       ├── series.py       # Dashboard 用 K 線＋均線＋長期還原股價
│       ├── dashboard.py    # Dashboard 快照彙整
│       ├── sheets.py       # Google Sheets 讀寫（gspread）
│       └── ledger.py       # 收支、交易、持倉（移動平均成本法）、訂閱名單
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
| `prepare_social_card` | 圖卡第 1 步：抓報價、近 3 個月走勢、近 3 日新聞，回傳 `card_id` 與文案規則 | ✅ |
| `render_social_card` | 圖卡第 2 步：檢查文案後產生 PNG 與附來源的文案 | ✍️ 寫檔 |

| 子代理 | 職責 | 可用工具 |
|---|---|---|
| `data-quant` | 報價、排行、K 線、回測；每個數字附來源，回測必附實際區間、基準與投入方式 | quote / overview / screen / history / backtest |
| `news-analyst` | 把漲跌對應到實際新聞；找不到就寫「無明確新聞原因」 | news / quote |
| `dashboard-deployer` | 產生與檢查 Dashboard 資料、排查 Actions；禁止手改數字 | build_dashboard_snapshot、Read、Bash |
| `social-editor` | 產生圖卡與約 100 字短評；數字照抄、原因必附新聞出處；來源與免責聲明由程式附加 | social card / quote / news |

---

## Dashboard 與 GitHub Pages

| 區塊 | 內容 |
|---|---|
| 大盤指數 | 加權、櫃買、S&P 500、NASDAQ、道瓊、費半 |
| 選股排行 | **台股個股／台股ETF／美股個股／美股ETF** 四類，各自切換 **市值／成交量／漲幅／跌幅前 5**；另有「自選清單」分頁與代號搜尋框。點選任一列即顯示該檔走勢 |
| 個股走勢 | **日 K 線＋月線（MA20）、季線（MA60）、年線（MA240）**＋成交量，時間尺度可切換**月／季／年（預設）／五年**；近 20 日資料表、近期新聞。上市未滿所選區間的標的從第一個交易日開始畫，並標示「資料不足」，不往前補值 |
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

## IG / Threads 圖卡

```bash
uv run python -m src.social_renderer 2330                       # 只陳述事實的草稿文案
uv run python -m src.social_renderer NVDA --caption "（約 100 字文案）"
```

輸出到 `output/social/<card_id>/`：`card.png`（1080×1350）、`caption.txt`（文案＋資料來源＋hashtag＋免責聲明）、`sources.txt`（完整網址，供查核與 Threads 使用）、`card.json`（本次抓到的資料）。

- **圖卡內容**：名稱與代號、收盤價與漲跌（紅漲綠跌＋▲▼）、近 3 個月收盤價走勢（標出區間高低點）、文案、2 則新聞標題、資料來源與抓取時間。
- **兩段式流程**：先 `prepare_card` 抓資料並存檔，再用同一份資料 `render_card`，文案與圖卡的數字不會因為兩次抓取而不一致。
- **防幻覺閘門**（`verify_caption`），未通過就不產圖：
  - 文案中每個數字都必須是本次資料數值的四捨五入，或新聞標題、摘要中出現的數字（英文「$23 Billion」可寫成「230 億美元」）。例如價格寫錯、虛構「外資買超 300 億」都會被擋下。
  - 有新聞時，文案必須至少引用一則並寫出媒體名稱（官方公告寫「公告」）。
  - 查無新聞時，文案必須寫「無明確新聞原因」。
  - 可以給「客觀建議」，也就是依新聞或數據提出的觀察重點與風險提示（例如「可留意後續月營收能否延續」）。買賣操作建議與價格預測一律擋下：進場、停損、逢低布局、目標價、上看等。在台灣對特定個股公開提供買賣建議，可能涉及證券投資顧問的執照規範。正文 80～160 字。
- **文案結構**：事實 → 新聞（寫明出處）→ 觀察重點（客觀建議）。由 `social-editor` 子代理撰寫（`prepare_social_card` → 撰稿 → `render_social_card`），程式只產生不推論原因、不含建議的事實草稿。
- 走勢或新聞取得失敗時照常產圖，該區塊顯示失敗原因（例如櫃買指數在 Yahoo 沒有歷史資料）；報價失敗則不產圖。
- 模板不引用任何外部字型或 CDN，離線即可渲染。字型依序使用 PingFang TC／Noto Sans TC／微軟正黑體，在 Linux 上產圖需先安裝 Noto CJK 字型。

---

## LINE Bot

| 指令 | 範例 | 說明 |
|---|---|---|
| `/回測` | `/回測 0050`<br>`/回測 2330:60 2454:40 3年`<br>`/回測 0050 定額 10000 6日 5年`<br>`/回測 AAPL MSFT 2020~2024 基準 QQQ 再平衡 季` | 預設單筆 100 萬、近 5 年；權重須全部填寫（合計 100%）或全部省略（等權重）。無法辨識的參數直接回錯誤，不猜測 |
| `/記帳` | `/記帳 支出 午餐 120`<br>`/記帳 收入 薪水 5萬`<br>`/記帳 買 2330 2張 600`<br>`/記帳 賣 2330 500 650` | 收支與交易寫入 Google Sheets；賣出超過持有股數會拒絕 |
| | `/記帳 持倉`<br>`/記帳 本月`／`/記帳 月報 2026-11`<br>`/記帳 刪除` | 持倉以移動平均成本法計算，用即時報價估值（報價失敗者不估值）；月報為收支合計與支出分類；刪除最近一筆 |
| `/報價` | `/報價 2330` | 最新報價與來源 |
| `/訂閱`、`/取消訂閱` | | 加入／移出每日快報名單（在群組中輸入則推播到該群組） |
| `/說明` | | 指令說明 |

- 非 `/` 開頭的訊息不回覆，避免在群組中洗版。記帳依發話者的 LINE userId 分開計算。
- **每日快報**（`POST /cron/daily-report`）：大盤 6 個指數＋台股／美股漲跌幅前 3，附每個資料端點。所有來源都失敗時不推播並回 502，讓 Cloud Scheduler 記錄失敗；`?dry_run=true` 只回傳文字。
- **Google Sheets**：工作表「收支」「交易」「訂閱」不存在時會自動建立。標題列和預期不符時回報錯誤，不覆寫資料。寫入使用 RAW 模式，使用者輸入的文字不會被當成公式執行。
- **安全性**：webhook 驗證 `X-Line-Signature`（HMAC-SHA256）；快報端點必須帶 `X-Cron-Token`，未設定 `CRON_TOKEN` 時拒絕執行；容器以非 root 使用者執行。

**部署到 Google Cloud Run**：執行部署精靈，它會逐步開啟網頁、說明要點哪裡、把金鑰存進 Secret Manager，並完成部署、Webhook 與排程設定：

```bash
./scripts/deploy_line_bot.sh
```

精靈共 9 步：安裝並登入 gcloud → 建立 GCP 專案並綁定帳單 → 啟用 API、建立服務帳號 → 建立 LINE 官方帳號並啟用 Messaging API → LINE 金鑰與 CRON_TOKEN 存入 Secret Manager → 建立試算表並共用給服務帳號 → `gcloud run deploy --source`（本機不需要 Docker）→ 設定 LINE Webhook 並加好友測試 → 建立 Cloud Scheduler 排程。

- 機密只存在 Secret Manager，不寫入本機檔案；CRON_TOKEN 隨機產生、不顯示。
- 非機密設定（專案 ID、區域、試算表 ID、服務網址、排程）存在 `.env.deploy`（不進版控）。重新執行時會沿用這些設定，因此日後更新程式碼也是重跑精靈、在第 7 步確認部署。

以下是精靈執行的手動步驟，供參考：

1. LINE Developers Console 建立 Messaging API channel，取得 Channel secret 與 Channel access token。
2. 建立 Google 試算表，記下網址中的 ID；建立服務帳戶，並把試算表共用給它的 email（編輯者）。
3. 把 `LINE_CHANNEL_SECRET`、`LINE_CHANNEL_ACCESS_TOKEN`、`CRON_TOKEN` 存進 Secret Manager，然後部署：
   ```bash
   gcloud run deploy st-analysis-line-bot --source . --region asia-east1 \
     --service-account <服務帳戶 email> --allow-unauthenticated \
     --set-env-vars SHEET_ID=<試算表 ID> \
     --set-secrets LINE_CHANNEL_SECRET=line-secret:latest,LINE_CHANNEL_ACCESS_TOKEN=line-token:latest,CRON_TOKEN=cron-token:latest
   ```
   `--allow-unauthenticated` 是因為 LINE 平台必須能呼叫 webhook；身分驗證由 LINE 簽章與 `X-Cron-Token` 負責。
4. LINE Console 的 Webhook URL 填 `https://<Cloud Run 網址>/callback`，開啟 Use webhook。
5. Cloud Scheduler 建立 HTTP 工作：`POST https://<Cloud Run 網址>/cron/daily-report`，標頭 `X-Cron-Token: <同一個值>`，排程例如 `0 8 * * 1-5`（時區 Asia/Taipei）。
6. 映像檔只安裝主要依賴（`uv sync --no-default-groups`），不含 Playwright 與 pytest。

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
| `get_stock_news(symbol, limit, days)` | 個股新聞與公告（標題、摘要、發佈者、URL、發佈時間、`kind`） | 台股：證交所／櫃買中心每日重大訊息＋Yahoo Finance；美股：Yahoo Finance |
| `search_news(query, market, limit, days)` | 關鍵字新聞（英文公司名或主題效果最好） | Yahoo Finance Search |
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
| Yahoo Finance（yfinance） | 美股報價、美股排行、全部歷史日 K、新聞、關鍵字搜尋 | 非官方套件，可能遭限流。觀察到 Yahoo 偶有最新一筆為 NaN（例如 `^TWII` 2026-12-18），這類資料列會丟棄並記錄於 `meta.dropped_nan_rows`。**Yahoo 沒有櫃買指數歷史資料**，`get_history("TPEX")` 會回 error。 |
| 證交所／櫃買中心 OpenAPI 每日重大訊息 | 台股公司公告（`kind="重大訊息"`） | 官方開放資料（政府資料開放授權條款，可商用、需標示來源）。**只提供最新一日的公告**，不是 N 天內的完整紀錄；資料沒有單則網址，每則的 `url` 為 API 端點。 |
| Yahoo Finance 新聞（台股） | 台股英文新聞（`kind="新聞"`） | 只有英文；常回傳同時標註多檔股票的綜合報導，台股只保留相關代號不超過 3 檔的報導（濾除筆數記於 `meta.filtered_multi_ticker`）。ETF（如 0050）與櫃買指數通常查無新聞。 |
| ~~Google News RSS~~ | 已停用 | 條款限定「個人、非商業的 feed reader 用途」，不適合公開發佈的圖卡與推播，2026-12-19 起停用。論壇貼文與資料頁的過濾規則保留，改套用於 Yahoo 新聞。筆數記於 `meta.filtered_non_news`。 |
| LINE Messaging API | 回覆與推播 | 推播（push）訊息會計入官方帳號方案的每月則數，訂閱者多時請留意方案額度；回覆（reply）不計入。 |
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

### Phase 3（2026-12-19）

- **IG / Threads 圖卡**：`src/social_renderer.py` ＋ `templates/ig_card.html`，以 Playwright 渲染 1080×1350 PNG。
  - 文案防幻覺閘門 `verify_caption`：每個數字都要能對應到本次資料或新聞標題，查無新聞時必須寫「無明確新聞原因」，並禁止投資建議用語。實測捏造的價格、「外資買超 300 億」、「目標價」都會被擋下。
  - 來源清單由程式依實際資料附加，完整網址另存 `sources.txt`。
  - 第一版渲染時發現：內容過高時瀏覽器會把標題壓扁到看不見、頁尾被裁掉，但整頁高度仍是 1350，所以原本的溢出檢查沒抓到。已改為禁止區塊被壓縮，並改量卡片本身的溢出；溢出時拒絕產圖。
  - MCP 新增 `prepare_social_card`、`render_social_card`；`social-editor` 改為兩段式流程。
- **LINE Bot**：`src/line_bot.py`（FastAPI）＋ `src/line_commands.py`。支援 `/回測`、`/記帳`、`/報價`、`/訂閱` 與每日快報推播。
- **Google Sheets**：`src/core/sheets.py`（gspread，Application Default Credentials）與 `src/core/ledger.py`（收支、交易、移動平均成本法持倉、訂閱名單），皆回傳統一 envelope。
- **Cloud Run**：`Dockerfile` 只安裝主要依賴。Playwright 移到 `social` 依賴群組，pytest 留在 `dev`，兩者本機預設都會安裝。本機沒有 Docker，改以「只裝映像檔依賴」的乾淨虛擬環境啟動 uvicorn，確認 `/healthz`、快報 dry run、錯誤 token（401）、未設定 secret（503）行為正確。
- 測試共 149 項（新增 37 項；其中 1 項需真實 Google Sheets 憑證，未設定時略過）：
  - 記帳：移動平均成本與已實現損益和手算結果一致；超賣拒絕；刪除最近一筆不會造成超賣；持倉以真實報價估值，報價失敗的持股不計入合計。
  - LINE：指令解析（含 8 種含糊輸入一律報錯）、簽章驗證、群組訊息不回覆、快報 token；回測指令的回覆數字與直接呼叫回測引擎的結果一致；推播給所有訂閱者。
  - 圖卡：PNG 尺寸、來源網址完整、模板不依賴外部資源、捏造數字被拒、四捨五入的真實數字可通過、櫃買指數無歷史資料時照常產圖並標示失敗、`card_id` 不能跳出輸出目錄。
  - 測試中的帳本使用記憶體版 Store（只存測試輸入的記帳紀錄，不含行情資料）；LINE 送出以紀錄用 client 取代，不會真的發訊息。

### Phase 3 驗收修正：停用 Google News（2026-12-19）

- 依驗收決定停用 Google News RSS（條款限定個人、非商業用途）。台股個股新聞改為「證交所／櫃買中心每日重大訊息（官方公告）＋ Yahoo Finance 英文新聞」，關鍵字搜尋改用 Yahoo Finance Search。
- Yahoo 的台股新聞常是同時標註多檔股票的綜合報導（實測 2330 的 10 則中有 8 則是這類，例如 SpaceX、Anthropic），因此只保留相關代號不超過 3 檔的報導，濾除筆數揭露在 `meta.filtered_multi_ticker`。
- 圖卡：官方公告標示「［公告］」、來源列為「公告」。沒有新聞來源（例如櫃買指數）時寫明原因，不再寫成「查無新聞」；頁尾只列出實際引用到的來源。
- **新聞涵蓋率下降**（2026-12-19 重建 Dashboard 實測）：台股個股 20 檔中只有 8 檔有公告或新聞（之前幾乎都有），台股 ETF 20 檔全部查無；美股維持 27/34 檔。Dashboard 失敗項目因此從 7 項增加為 39 項，頁面如實標示。
- 測試共 151 項（150 通過、1 項需 Google Sheets 憑證而略過）。新增重大訊息與交易所原始清單逐筆比對（上市、上櫃各一）、來源逾時如實回報等測試。

### Phase 3 驗收修正：文案結合新聞給予客觀建議（2026-12-19）

- 文案結構改為「事實 → 新聞（寫明出處）→ 觀察重點」。觀察重點限於依新聞或數據提出的可留意事項與風險提示；買賣操作建議、目標價與價格預測仍然禁止（詞彙清單擴充為 35 個）。
- 檢查機制新增三項：有新聞時必須寫出媒體名稱；新聞標題與摘要的英文金額單位可換算（$23 Billion ↔ 230 億美元）；字數放寬為 80～160 字。
- 以 social-editor 角色依 2026-12-18 實際資料撰寫 4 張範例（2330、NVDA、3138、櫃買指數），全部通過檢查並產圖。
- 新增測試：英文金額單位換算（離線）、未寫出處被拒、5 種操作建議用語被拒，同時確認觀察重點可通過。

### Phase 4（進行中）：GitHub Pages 上線（2026-12-19）

- 建立公開 repo https://github.com/Zhengkimi/ST_analysis ，Pages 改由 GitHub Actions 部署。
- 第一次執行失敗：`astral-sh/setup-uv` 沒有 `v10` 這種主版本標籤。已改為固定 `v10.4.2`，uv 固定 0.14.0（與 Dockerfile 相同）。其餘三個 action 的 `v7`／`v5` 標籤都已確認存在。
- 第二次執行成功：離線測試通過，產出 74 個標的、成功 119 項、失敗 39 項，與本機結果相同。39 項失敗全部是「查無新聞」（多為 ETF 與槓桿型商品），報價、排行與走勢沒有任何失敗；GitHub 美國機房可以正常連到證交所與櫃買中心。
- 新增 LINE Bot 部署精靈 `scripts/deploy_line_bot.sh`（9 步），尚未執行。

### Dashboard：K 線時間尺度（2026-12-19）

- 個股 K 線新增時間尺度切換：月、季、年（預設）、五年。切換標的時會保留所選尺度，價格軸依所選區間自動縮放。
- 資料檔的 K 線從近一年延長為約五年（`config/dashboard.json` 的 `kline_days`：365 → 1827）。全部標的資料檔從 4.0 MB 增加到 7.8 MB；頁面只在點選標的時載入該檔，最大的 SPY 約 152 KB。
- 抓取區間至少為「K 線區間＋380 天」，讓年線（MA240）在五年圖第一根就有完整 240 日視窗。回測用的還原股價仍只涵蓋 `backtest_years` 年。
- 上市未滿所選區間的標的（例如 2025-05 上市的 00981A）從第一個交易日開始畫，並標示「只有 X 起的資料，不足五年」。均線視窗不足處仍為空值。
- 順帶修正：K 線首尾 K 棒原本會被切掉半根，均線端點標籤會壓到最後一根 K 棒。
- 新增測試：四個尺度的交易日數、五年圖起點就有年線、00981A 的不足提示、adj 區間不受 K 線延長影響。全部 163 項通過、1 項略過。
