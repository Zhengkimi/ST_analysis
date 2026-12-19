"""報價：真實連線 TWSE MIS 與 Yahoo Finance。"""

from datetime import date, datetime, timedelta

import pytest

from src.core import get_quote
from src.core import quotes as quotes_mod
from tests.conftest import assert_error, assert_ok

pytestmark = pytest.mark.live

# 最近一筆報價日期不應早於 14 天前（涵蓋春節等長假）
MAX_STALE = timedelta(days=14)


def _check_quote(d: dict, market: str) -> None:
    assert d["market"] == market
    assert isinstance(d["price"], float) and d["price"] > 0
    assert d["prev_close"] is None or d["prev_close"] > 0
    if d["prev_close"]:
        assert d["change"] == pytest.approx(d["price"] - d["prev_close"], abs=1e-3)
    as_of = datetime.fromisoformat(d["as_of"]).date() if "T" in d["as_of"] else date.fromisoformat(d["as_of"])
    assert date.today() - as_of <= MAX_STALE, f"報價日期 {as_of} 過舊"


@pytest.mark.parametrize("symbol, exchange", [("2330", "TWSE"), ("6488", "TPEx")])
def test_tw_stock_quote(symbol, exchange):
    r = get_quote(symbol)
    d = assert_ok(r)
    assert "mis.twse.com.tw" in r["source_url"]
    _check_quote(d, "TW")
    assert d["exchange"] == exchange
    assert d["name"]
    assert d["currency"] == "TWD"


@pytest.mark.parametrize("symbol", ["TAIEX", "TPEX"])
def test_tw_index_quote(symbol):
    d = assert_ok(get_quote(symbol))
    _check_quote(d, "TW")
    assert d["is_index"] is True


@pytest.mark.parametrize("symbol", ["AAPL", "^GSPC", "BRK.B"])
def test_us_quote(symbol):
    r = get_quote(symbol)
    d = assert_ok(r)
    assert "finance.yahoo.com" in r["source_url"]
    _check_quote(d, "US")
    assert d["currency"] == "USD"


@pytest.mark.parametrize("symbol", ["9999", "ZZZZZQ"])
def test_unknown_symbol_is_error_not_fabricated(symbol):
    assert_error(get_quote(symbol))


def test_invalid_input_is_error():
    assert_error(get_quote("台積電"))


def test_timeout_reports_error(monkeypatch):
    """模擬來源無回應（不可路由位址）：必須如實回報 error，不可回傳任何價格。"""
    monkeypatch.setattr(quotes_mod, "MIS_URL", "http://10.255.255.1/getStockInfo.jsp")
    msg = assert_error(get_quote("2330", timeout=1))
    assert "連線失敗" in msg
