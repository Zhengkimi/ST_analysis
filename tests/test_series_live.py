"""K 線＋均線資料檔：均線以獨立方式重算比對，不足視窗處必須為 null。"""

from datetime import date, timedelta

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
    """00981A 於 2025-05 才上市：五年 K 線的前 239 根沒有完整 240 日視窗，年線必須為 null。"""
    d = assert_ok(build_series("00981A", years=10, kline_days=1827))
    ma240 = d["kline"]["ma240"]
    assert d["kline"]["d"][0] >= "2025-05-01", "上市未滿五年：K 線從第一個交易日開始，不往前補值"
    assert ma240[0] is None and ma240[238] is None and ma240[239] is not None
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


def test_five_year_kline_has_full_moving_averages_from_the_start():
    """K 線取約 5 年；抓取時多留回看區間，所以年線在 K 線第一根就有值；adj 仍只涵蓋 years 年。"""
    d = assert_ok(build_series("2330", years=3, kline_days=1827))
    k = d["kline"]
    first, last = date.fromisoformat(k["d"][0]), date.fromisoformat(k["d"][-1])
    assert timedelta(days=1800) <= last - first <= timedelta(days=1827)
    assert all(k[name][0] is not None for name in MA_WINDOWS)
    adj0 = date.fromisoformat(d["adj"]["d"][0])
    assert timedelta(days=1080) <= date.fromisoformat(d["adj"]["d"][-1]) - adj0 <= timedelta(days=1096)
