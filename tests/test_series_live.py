"""K 線＋均線資料檔：均線以獨立方式重算比對，不足視窗處必須為 null。"""

import pytest

from src.core import get_history
from src.core.series import MA_WINDOWS, build_series
from tests.conftest import assert_error, assert_ok

pytestmark = pytest.mark.live


def test_moving_averages_match_independent_rolling_mean():
    d = assert_ok(build_series("2330", years=3, kline_days=365))
    k = d["kline"]
    assert 230 <= len(k["d"]) <= 260  # 約一年的交易日
    h = assert_ok(get_history("2330", start="2023-01-01", end=k["d"][-1]))
    closes = {x["date"]: x["close"] for x in h["rows"]}
    dates = sorted(closes)
    for name, w in MA_WINDOWS.items():
        for i in (0, len(k["d"]) // 2, len(k["d"]) - 1):
            day = k["d"][i]
            j = dates.index(day)
            expected = sum(closes[x] for x in dates[j - w + 1 : j + 1]) / w
            assert k[name][i] == pytest.approx(expected, abs=1e-3), (name, day)


def test_insufficient_history_gives_null_not_shorter_window():
    """只抓 1.2 年資料時，K 線前段的年線（240 日）資料不足，必須為 null。"""
    d = assert_ok(build_series("AAPL", years=1.2, kline_days=365))
    ma240 = d["kline"]["ma240"]
    assert ma240[0] is None
    assert ma240[-1] is not None
    first_valid = next(i for i, v in enumerate(ma240) if v is not None)
    assert all(v is None for v in ma240[:first_valid])
    assert all(v is not None for v in ma240[first_valid:])


def test_series_has_long_adjusted_history_and_last_bar():
    d = assert_ok(build_series("SPY", years=10))
    assert d["adj"]["d"][0] <= "2017-01-31"
    assert len(d["adj"]["d"]) == len(d["adj"]["a"]) > 2400
    assert d["last"]["date"] == d["adj"]["d"][-1]
    assert d["last"]["close"] > 0 and d["currency"] == "USD"


def test_unknown_symbol_series_is_error():
    assert_error(build_series("ZZZZZQ"))
