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
| **回測用還原股價** | 一律使用 Adjusted Close，回傳實際回測區間（首末交易日）與基準。 |
| **文案對應真實新聞** | 社群文案只能引用實際抓到的新聞；找不到明確原因時須寫明「無明確新聞原因」。 |

---

## 專案進度

- [x] **Phase 1** — `uv` 專案初始化、`src/core/`（Schema、報價、新聞、還原股價回測）、pytest 真實連線驗證（65 項測試通過）
- [ ] **Phase 2** — `src/mcp_server.py`、`.claude/agents/` 四個角色檔、`docs/` Dashboard、GitHub Actions
- [ ] **Phase 3** — `src/social_renderer.py`（IG/Threads 圖卡）、`src/line_bot.py`（Google Sheets + Cloud Run Dockerfile）

詳細變更請見 `git log`。

---

## 快速開始

需求：[uv](https://docs.astral.sh/uv/)（會自動安裝 Python 3.12）。

```bash
uv sync                                # 安裝依賴
uv run pytest                          # 全部測試（含真實連線，約 20 秒）
uv run pytest -m "not live"            # 只跑離線測試（Schema、代號解析）
```

在程式中使用：

```python
from src.core import get_quote, get_history, get_stock_news, search_news, run_backtest

get_quote("2330")                      # 台積電即時報價（TWSE MIS）
get_quote("AAPL")                      # 美股最新日 K（Yahoo Finance）
get_history("6488", start="2025-01-01", end="2025-06-30")
get_stock_news("2330", limit=5, days=7)
run_backtest(["2330", "2454"], weights=[0.6, 0.4], start="2024-01-01", end="2024-12-31", rebalance="monthly")
```

---

## 專案結構

```
ST_analysis/
├── pyproject.toml          # uv 專案設定（app 模式，不打包）
├── src/
│   └── core/               # 共用核心：所有資料抓取、回測（Phase 3 起含 Google Sheets）
│       ├── schema.py       # 防幻覺 Envelope：ok() / fail()
│       ├── http.py         # 共用 HTTP（逾時、UA、有限重試）
│       ├── symbols.py      # 台美股代號解析
│       ├── quotes.py       # 即時報價
│       ├── history.py      # 歷史日 K + Adjusted Close
│       ├── news.py         # 新聞
│       └── backtest.py     # 投資組合回測
└── tests/                  # pytest；標記 live 的測試會真實連線
```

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
| `run_backtest(symbols, weights, start, end, benchmark, initial_capital, rebalance)` | 組合回測：總報酬、CAGR、年化波動、Sharpe、最大回撤、淨值曲線 | Yahoo Finance Adjusted Close |

**代號規則**：`2330`、`2330.TW`、`6488.TWO`、`00878`、`TAIEX`／`^TWII`／`加權指數`、`TPEX`／`櫃買指數` 視為台股；其餘（`AAPL`、`BRK.B`、`^GSPC`）視為美股。也可用 `market="TW"|"US"` 明確指定。

### 回測口徑

- 價格一律 **Adjusted Close**（股利再投入、已還原分割）。
- **預設基準**：台股 `0050`、美股 `SPY`，都是含息 ETF，與還原股價口徑一致。若指定 `^TWII`、`^GSPC` 等價格指數，結果會標註「基準不含股利」。
- 多標的（含跨市場）只取**共同交易日**，不補值；捨棄天數寫進 `warnings`。
- 跨幣別組合以原幣計算報酬、不換匯，並在 `warnings` 中提示。
- 未計交易成本與稅負；Sharpe 以無風險利率 0、每年 252 個交易日計。
- 回傳 `period.actual_start / actual_end`（實際首末交易日）與完整 `assumptions` 清單。

---

## 資料來源與已知限制

| 來源 | 用途 | 注意事項 |
|---|---|---|
| TWSE MIS `getStockInfo.jsp` | 台股、加權／櫃買指數即時報價 | 證交所網站前端使用的 JSON 端點，**非正式公開 API**，格式可能變動。盤中快照偶爾沒有成交價（`z='-'`），這時直接回 error，不以委買賣價替代。 |
| Yahoo Finance（yfinance） | 美股報價、全部歷史日 K、美股新聞 | 非官方套件，可能遭限流。觀察到 Yahoo 偶有最新一筆為 NaN（例如 `^TWII` 2026-12-18），這類資料列會丟棄並記錄於 `meta.dropped_nan_rows`。**Yahoo 沒有櫃買指數歷史資料**，`get_history("TPEX")` 會回 error。 |
| Google News RSS | 台股個股新聞、關鍵字新聞 | RSS 附帶的條款限定「個人、非商業的 feed reader 用途」。**Phase 3 若要把新聞內容用於公開發佈的 IG/Threads 圖卡，需先評估授權**，或改用其他新聞來源。連結為 Google 轉址 URL。 |

---

## 開發紀錄

### Phase 1（2026-12-19）

- 以 `uv` 建立 Python 3.12 專案；`src` 為套件根目錄（app 模式，不打包）。
- 完成 `src/core/` 七個模組，皆走統一 envelope。
- 測試共 65 項：離線 Schema／代號解析，以及真實連線的報價、歷史、新聞、回測。
  - 回測以獨立算法交叉驗算：單一標的報酬 = 還原股價首末比；每月再平衡以「持股股數」逐日模擬，與向量化實作比對；最大回撤由淨值曲線逐點重算。
  - 以 2330（季配息）驗證回測報酬等於還原股價報酬、且大於原始收盤價報酬，證明確實使用 Adj Close。
  - 以不可路由位址模擬來源逾時，確認回傳 error 且不夾帶任何資料。
