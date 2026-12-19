"""MCP Server：同行程與真實 stdio 兩種連線方式。"""

import asyncio
from pathlib import Path

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from src.mcp_server import mcp
from tests.conftest import assert_envelope, assert_error, assert_ok

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_TOOLS = {
    "screen_market",
    "get_quote", "get_market_overview", "get_history", "get_stock_news",
    "search_news", "run_backtest", "build_dashboard_snapshot",
    "prepare_social_card", "render_social_card",
}
WRITE_TOOLS = {"build_dashboard_snapshot", "render_social_card"}


TIMEOUT = 90  # 子行程啟動或來源無回應時要失敗，而不是無限等待


def _call(server, name, args):
    async def go():
        async with Client(server, read_timeout_seconds=TIMEOUT) as c:
            r = await c.call_tool(name, args)
            return r.structured_content
    return asyncio.run(asyncio.wait_for(go(), TIMEOUT))


def test_tools_registered_with_annotations():
    async def go():
        async with Client(mcp) as c:
            return (await c.list_tools()).tools
    tools = {t.name: t for t in asyncio.run(asyncio.wait_for(go(), TIMEOUT))}
    assert set(tools) == EXPECTED_TOOLS
    for name, t in tools.items():
        assert t.description
        assert t.annotations.read_only_hint is (name not in WRITE_TOOLS)


def test_invalid_symbol_returns_error_envelope():
    assert_error(_call(mcp, "get_quote", {"symbol": "台積電"}))


@pytest.mark.live
def test_quote_via_real_stdio():
    params = StdioServerParameters(command="uv", args=["run", "python", "-m", "src.mcp_server"], cwd=str(ROOT))
    d = assert_ok(_call(params, "get_quote", {"symbol": "2330"}))
    assert d["symbol"] == "2330" and d["price"] > 0


@pytest.mark.live
def test_history_is_trimmed_with_disclosure():
    r = _call(mcp, "get_history", {"symbol": "AAPL", "start": "2024-01-01", "end": "2024-12-31", "max_rows": 10})
    d = assert_ok(r)
    assert len(d["rows"]) == 10
    assert r["meta"]["rows_returned"] == 10 and r["meta"]["rows_total"] > 200


@pytest.mark.live
def test_backtest_omits_curve_by_default():
    r = _call(mcp, "run_backtest", {"symbols": ["AAPL"], "start": "2024-01-01", "end": "2024-12-31"})
    d = assert_ok(r)
    assert "equity_curve" not in d
    assert r["meta"]["equity_curve_points"] == d["period"]["trading_days"]
    assert_envelope(r)


@pytest.mark.live
def test_social_card_two_step_flow_over_mcp():
    """第 1 步回傳 card_id 與文案規則；第 2 步捏造數字的文案被拒、草稿文案可產圖。"""
    env = _call(mcp, "prepare_social_card", {"symbol": "AAPL"})
    d = assert_ok(env)
    assert d["card_id"].startswith("AAPL_")
    assert "closes" not in (d["spark"] or {}), "逐日序列不應塞進回傳"
    rules = d["caption_rules"]
    bad = _call(mcp, "render_social_card", {"card_id": d["card_id"], "caption": rules["draft"] + "外資加碼 999 億元。"})
    assert bad["status"] == "error" and any("999" in p for p in bad["problems"])
    good = _call(mcp, "render_social_card", {"card_id": d["card_id"]})
    assert good["status"] == "ok", good
    assert Path(good["png"]).exists() and "資料來源" in good["caption"]
