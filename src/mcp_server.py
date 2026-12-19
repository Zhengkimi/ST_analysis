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

import anyio

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:  # 允許以檔案路徑直接執行
    sys.path.insert(0, str(PROJECT_ROOT))

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp_types import ToolAnnotations  # noqa: E402

from src import core  # noqa: E402
from src import social_renderer as social  # noqa: E402
from src.core import dashboard  # noqa: E402
from src.core.screener import screen_market as core_screen_market  # noqa: E402

INSTRUCTIONS = """台美股分析工具。鐵律：
1. 每個 tool 回傳 envelope：status、data、source_name、source_url、fetched_at。
2. status 為 "error" 時，必須如實回報失敗原因，禁止自行推估、補值或改用記憶中的數字。
3. 引用任何數字或新聞時，必須同時附上 source_name 與 source_url（新聞用各則 item 的 url）。
4. 回測一律為 Adjusted Close；轉述結果時要附上 period.actual_start ~ actual_end 與基準。
"""

logging.getLogger("httpx").setLevel(logging.WARNING)

mcp = MCPServer(name="st-analysis", instructions=INSTRUCTIONS, version="0.4.0")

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
    """個股近期新聞。台股：證交所／櫃買中心每日重大訊息（kind="重大訊息"，僅最新一日）＋ Yahoo Finance 英文新聞
    （只保留相關代號 ≤3 檔的報導）；美股：Yahoo Finance。每則含 title、publisher、url、published_at、kind，
    已濾除論壇貼文與資料頁。查無新聞時回傳 error——此時必須寫「無明確新聞原因」。"""
    return core.get_stock_news(symbol, market, limit, days)


@mcp.tool(annotations=READ_ONLY)
def search_news(query: str, market: str = "TW", limit: int = 10, days: int = 7) -> dict[str, Any]:
    """關鍵字新聞搜尋（Yahoo Finance Search）。以英文公司名或主題查詢效果最好（例如 "TSMC"、"Nvidia"），
    中文關鍵字常無結果；market 僅作標記。查無結果時回傳 error。"""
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


@mcp.tool(annotations=READ_ONLY)
def prepare_social_card(symbol: str) -> dict[str, Any]:
    """社群圖卡第 1 步：抓取報價、近 3 個月收盤價與近 3 日新聞，存成圖卡資料並回傳 card_id。
    撰寫文案時只能使用這裡回傳的數字與新聞，結構為「事實 → 新聞（寫明出處）→ 觀察重點（客觀建議）」；
    news 為空時文案必須寫「無明確新聞原因」。規則見回傳的 caption_rules。
    回傳的 spark 只含統計值（高低點、區間報酬），逐日序列留在檔案中。"""
    env = social.prepare_card(symbol)
    if env["status"] == "ok" and env["data"].get("spark"):
        s = env["data"]["spark"]
        env["data"]["spark"] = {k: v for k, v in s.items() if k not in ("dates", "closes")} | {
            "start_date": s["dates"][0], "end_date": s["dates"][-1], "points": len(s["dates"])}
    if env["status"] == "ok":
        env["data"]["caption_rules"] = {
            "length": f"{social.CAPTION_MIN}～{social.CAPTION_MAX} 字（不含來源，來源由程式自動附加）",
            "numbers": "每個數字都必須是本次資料的數值（可四捨五入）或新聞標題、摘要中的數字（英文 billion 等可換算成億），否則拒絕產圖",
            "structure": "事實（收盤價、漲跌、近 3 個月走勢）→ 新聞（寫明媒體名稱；官方公告寫「公告」）→ "
                         "觀察重點（客觀建議：依新聞或數據提出可留意的事件、指標或風險）",
            "cite_news": "news 不為空時，至少引用一則並寫出媒體名稱，否則拒絕產圖",
            "advice_scope": "客觀建議只限觀察重點與風險提示，必須對應到新聞或數據；不可給買賣操作建議、目標價或價格預測",
            "no_news": f"news 為空時必須寫「{social.NO_NEWS_PHRASE}」，觀察重點只能根據價格數據",
            "banned": social.BANNED,
            "draft": social.draft_caption(social.load_card(env["data"]["card_id"])),
        }
    return env


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False))
async def render_social_card(card_id: str, caption: str | None = None) -> dict[str, Any]:
    """社群圖卡第 2 步：檢查文案並渲染 1080×1350 PNG（output/social/<card_id>/card.png）與 caption.txt。
    文案未通過檢查（數字對不上、缺「無明確新聞原因」、含投資建議、長度不符）時不產圖，並回傳 problems。
    caption 省略時使用只陳述事實的草稿。"""
    return await anyio.to_thread.run_sync(social.render_card, card_id, caption)


def main() -> None:
    mcp.run("stdio")


if __name__ == "__main__":
    main()
