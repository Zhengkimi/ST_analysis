"""選股排行：真實連線驗證排行的計算方式、排序與篩選條件（不以快照比對，改驗不變量）。"""

import re

import pytest

from src.core.screener import US_MIN_PRICE, US_MIN_VOLUME, screen_market
from tests.conftest import assert_error, assert_ok

pytestmark = pytest.mark.live

SORT_KEY = {"market_cap": ("market_cap", True), "volume": ("volume", True),
            "gainers": ("change_pct", True), "losers": ("change_pct", False)}


@pytest.fixture(scope="module")
def results():
    return {cat: screen_market(cat, top_n=5) for cat in ("tw_stock", "tw_etf", "us_stock", "us_etf")}


def _check_common(data, category):
    assert data["category"] == category
    assert set(data["rankings"]) == set(SORT_KEY)
    assert data["filters"], "排行條件必須揭露"
    for rank, rows in data["rankings"].items():
        assert 1 <= len(rows) <= 5, f"{category}:{rank} 筆數 {len(rows)}"
        field, desc = SORT_KEY[rank]
        vals = [r[field] for r in rows]
        assert None not in vals, f"{category}:{rank} 不可含缺值"
        assert vals == sorted(vals, reverse=desc), f"{category}:{rank} 未正確排序：{vals}"
        for r in rows:
            assert r["trade_date"] == data["trade_date"], "所有列必須是同一交易日"


@pytest.mark.parametrize("category,pattern", [("tw_stock", r"^[1-9]\d{3}$"), ("tw_etf", r"^00\d{2,4}[A-Z]?$")])
def test_tw_rankings_are_computed_from_official_data(results, category, pattern):
    env = results[category]
    d = assert_ok(env)
    _check_common(d, category)
    assert env["source_url"].startswith(("https://openapi.twse.com.tw", "https://www.tpex.org.tw"))
    assert len(env["meta"]["sources"]) == 3  # 上市行情、股數、上櫃行情
    assert d["universe_size"] > (500 if category == "tw_stock" else 50)
    for rows in d["rankings"].values():
        for r in rows:
            assert re.match(pattern, r["symbol"]), r["symbol"]
            assert not re.match(r"^91\d{2}$", r["symbol"]), "TDR 不應列入個股"
            assert r["market_cap"] == pytest.approx(r["close"] * r["shares"], rel=1e-9)
            if r["change"] is not None and r["change_pct"] is not None:
                ref = r["close"] - r["change"]
                assert r["change_pct"] == pytest.approx(r["change"] / ref * 100, abs=1e-3)


def test_tw_stock_market_cap_leader_is_plausible(results):
    """台積電市值遠大於其他上市櫃公司，必為第一名（檢查股數欄位沒有接錯）。"""
    top = assert_ok(results["tw_stock"])["rankings"]["market_cap"][0]
    assert top["symbol"] == "2330"


@pytest.mark.parametrize("category", ["us_stock", "us_etf"])
def test_us_rankings_respect_disclosed_filters(results, category):
    env = results[category]
    d = assert_ok(env)
    _check_common(d, category)
    assert "liquidity" in d["filters"] and "freshness" in d["filters"]
    for rank in ("volume", "gainers", "losers"):
        for r in d["rankings"][rank]:
            assert r["volume"] >= US_MIN_VOLUME, f"{rank}:{r['symbol']} 成交量 {r['volume']}"
            assert r["close"] >= US_MIN_PRICE, f"{rank}:{r['symbol']} 價格 {r['close']}"
    for rows in d["rankings"].values():
        for r in rows:
            assert r["market"] == "US" and r["currency"] == "USD"


def test_invalid_inputs_are_errors():
    assert "category" in assert_error(screen_market("jp_stock"))
    assert "top_n" in assert_error(screen_market("tw_stock", top_n=0))
