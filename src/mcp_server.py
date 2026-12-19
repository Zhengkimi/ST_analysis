"""ST_analysis MCP Server（stdio）。

把 src/core 的函式原樣包成 MCP tools；每個 tool 都回傳帶溯源的 envelope
（status / data / source_name / source_url / fetched_at），代理必須據此引用來源。

啟動：uv run python -m src.mcp_server
（專案根目錄的 .mcp.json 已註冊為 "st-analysis"，Claude Code 會自動載入）
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:  # 允許以檔案路徑直接執行
    sys.path.insert(0, str(PROJECT_ROOT))

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp_types import ToolAnnotations  # noqa: E402

from src import core  # noqa: E402
from src.core import dashboard  # noqa: E402
from src.core.screener import screen_market as core_screen_market  # noqa: E402

INSTRUCTIONS = """台美股分析工具。鐵律：
1. 每個 tool 回傳 envelope：status、data、source_name、source_url、fetched_at。
2. status 為 "error" 時，必須如實回報失敗原因，禁止自行推估、補值或改用記憶中的數字。
3. 引用任何數字或新聞時，必須同時附上 source_name 與 source_url（新聞用各則 item 的 url）。
4. 回測一律為 Adjusted Close；轉述結果時要附上 period.actual_start ~ actual_end 與基準。
"""

logging.getLogger("httpx").setLevel(logging.WARNING)

mcp = MCPServer(name="st-analysis", instructions=INSTRUCTIONS, version="0.3.0")

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=True)


@mcp.tool(annotations=READ_ONLY)
def get_quote(symbol: str, market: str | None = None) -> dict[str, Any]:
    """取得最新報價。台股（2330、6488、TAIEX、TPEX）來自 TWSE MIS；美股（AAPL、^GSPC）來自 Yahoo Finance。
    market 可填 "TW" 或 "US"，省略時自動判斷。"""
    return core.get_quote(symbol, market)


@mcp.tool(annotations=READ_ONLY)
def get_market_overview(symbols: list[str] | None = None) -> dict[str, Any]:
    """大盤概況：一次取得多個指數報價，data.items 每項都是獨立 envelope。
    省略 symbols 時使用 config/dashboard.json 的 market 清單。"""
    if not symbols:
        symbols = dashboard.load_config()["market"]
    return dashboard.get_market_overview(symbols)


@mcp.tool(annotations=READ_ONLY)
def screen_market(category: str, top_n: int = 5) -> dict[str, Any]:
    """選股排行：category 為 tw_stock（台股個股）、tw_etf（台股ETF）、us_stock（美股個股）、us_etf（美股ETF）。
    data.rankings 含 market_cap（市值）、volume（成交量）、gainers（漲幅）、losers（跌幅）前 top_n 名；
    data.filters 寫明計算方式與流動性門檻，轉述排行時必須一併說明。"""
    return core_screen_market(category, top_n)


@mcp.tool(annotations=READ_ONLY)
def get_history(
    symbol: str,
    market: str | None = None,
    start: str | None = None,
    end: str | None = None,
    max_rows: int = 120,
) -> dict[str, Any]:
    """歷史日 K（原始 OHLC + adj_close 還原股價）。start / end 為 YYYY-MM-DD（含當日），
    預設 end 往前 365 天。為節省篇幅只回傳最後 max_rows 筆（meta.rows_returned / rows_total 會註明）。"""
    r = core.get_history(symbol, market, start, end)
    if r["status"] == "ok":
        rows = r["data"]["rows"]
        r["meta"]["rows_total"] = len(rows)
        if 0 < max_rows < len(rows):
            r["data"]["rows"] = rows[-max_rows:]
        r["meta"]["rows_returned"] = len(r["data"]["rows"])
    return r


@mcp.tool(annotations=READ_ONLY)
def get_stock_news(symbol: str, market: str | None = None, limit: int = 10, days: int = 7) -> dict[str, Any]:
    """個股近期新聞（台股：Google News；美股：Yahoo Finance）。每則含 title、publisher、url、published_at，
    已濾除論壇貼文與資料頁。查無新聞時回傳 error——此時必須寫「無明確新聞原因」。"""
    return core.get_stock_news(symbol, market, limit, days)


@mcp.tool(annotations=READ_ONLY)
def search_news(query: str, market: str = "TW", limit: int = 10, days: int = 7) -> dict[str, Any]:
    """關鍵字新聞搜尋（Google News RSS；market="TW" 繁中、"US" 英文）。適合大盤、產業、總經新聞。"""
    return core.search_news(query, market, limit, days)


@mcp.tool(annotations=READ_ONLY)
def run_backtest(
    symbols: list[str],
    weights: list[float] | None = None,
    start: str | None = None,
    end: str | None = None,
    benchmark: str | None = None,
    initial_capital: float = 1_000_000.0,
    rebalance: str = "none",
    include_equity_curve: bool = False,
    mode: str = "lump_sum",
    contribution: float | None = None,
    dca_day: int = 1,
) -> dict[str, Any]:
    """投資組合回測（Yahoo Finance Adjusted Close）。weights 省略為等權重、總和須為 1。
    mode="lump_sum" 單筆投入 initial_capital，rebalance 可為 none / monthly / quarterly / yearly；
    mode="dca" 每月第 dca_day 日（1~28，遇假日順延）投入 contribution，此時 rebalance 須為 none。
    benchmark 預設台股 0050、美股 SPY。定期定額請引用 metrics.xirr（資金加權年化）。
    預設不回傳逐日淨值曲線以節省篇幅（include_equity_curve=True 可取得）。"""
    r = core.run_backtest(symbols, weights, start, end, benchmark, initial_capital, rebalance,
                          mode=mode, contribution=contribution, dca_day=dca_day)
    if r["status"] == "ok" and not include_equity_curve:
        r["meta"]["equity_curve_points"] = len(r["data"].pop("equity_curve"))
    return r


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True))
def build_dashboard_snapshot(write: bool = True) -> dict[str, Any]:
    """依 config/dashboard.json 重新抓取全部資料（大盤、四類選股排行、每檔 K 線／還原股價／新聞），
    並（預設）寫入 docs/data.json 與 docs/data/series/。全部來源失敗時不覆寫既有檔案。
    回傳摘要：狀態、成功／失敗數、資料集標的數與每個失敗項目的原因。"""
    snapshot, files = dashboard.build_snapshot(dashboard.load_config())
    errors = dashboard.summarize_errors(snapshot)
    written = None
    if write and snapshot["status"] == "ok":
        written = str(dashboard.write_snapshot(snapshot, files))
    return {
        "status": snapshot["status"],
        "fetched_at": snapshot["fetched_at"],
        "ok_count": snapshot["meta"].get("ok_count"),
        "error_count": snapshot["meta"].get("error_count"),
        "errors": errors,
        "universe_size": len(files),
        "written_to": written,
    }


def main() -> None:
    mcp.run("stdio")


if __name__ == "__main__":
    main()
