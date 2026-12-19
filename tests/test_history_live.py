"""歷史日 K：真實連線 Yahoo Finance，確認還原股價欄位與日期區間。"""

import pytest

from src.core import get_history
from tests.conftest import assert_error, assert_ok

pytestmark = pytest.mark.live


@pytest.mark.parametrize("symbol, yahoo", [("2330", "2330.TW"), ("6488", "6488.TWO"), ("AAPL", "AAPL")])
def test_history_has_adjusted_close(symbol, yahoo):
    r = get_history(symbol, start="2025-01-01", end="2025-06-30")
    d = assert_ok(r)
    assert d["yahoo_symbol"] == yahoo
    rows = d["rows"]
    assert len(rows) > 100
    dates = [x["date"] for x in rows]
    assert dates == sorted(dates)
    assert "2025-01-01" <= dates[0] and dates[-1] <= "2025-06-30"
    for x in rows:
        assert x["adj_close"] is not None and x["adj_close"] > 0
        assert x["close"] > 0
    assert isinstance(r["meta"]["dropped_nan_rows"], int)
    assert r["meta"]["requested_start"] == "2025-01-01"


def test_end_date_is_inclusive():
    d = assert_ok(get_history("AAPL", start="2025-06-02", end="2025-06-06"))
    assert d["rows"][-1]["date"] == "2025-06-06"


def test_tpex_index_history_is_honest_error():
    msg = assert_error(get_history("TPEX"))
    assert "沒有歷史資料" in msg


def test_unknown_symbol_history_is_error():
    assert_error(get_history("ZZZZZQ", start="2025-01-01", end="2025-02-01"))


def test_bad_range_is_error():
    assert_error(get_history("AAPL", start="2025-02-01", end="2025-01-01"))
