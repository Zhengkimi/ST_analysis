"""回測：真實連線 Yahoo Finance，並用「與實作無關的獨立算法」交叉驗算。

驗算全部基於 get_history 取得的同一份真實還原股價，不使用任何人造數據。
"""

import pytest

from src.core import get_history, run_backtest
from tests.conftest import assert_error, assert_ok

pytestmark = pytest.mark.live

START, END = "2024-01-01", "2024-12-31"


def _adj_by_date(symbol: str, start: str = START, end: str = END) -> dict[str, float]:
    d = assert_ok(get_history(symbol, start=start, end=end))
    return {x["date"]: x["adj_close"] for x in d["rows"]}


def _close_by_date(symbol: str, start: str = START, end: str = END) -> dict[str, float]:
    d = assert_ok(get_history(symbol, start=start, end=end))
    return {x["date"]: x["close"] for x in d["rows"]}


def test_single_asset_matches_adjusted_close_ratio():
    r = run_backtest(["AAPL"], start=START, end=END, benchmark="SPY")
    d = assert_ok(r)
    assert d["price_type"] == "Adjusted Close"

    aapl, spy = _adj_by_date("AAPL"), _adj_by_date("SPY")
    common = sorted(set(aapl) & set(spy))
    assert d["period"]["actual_start"] == common[0]
    assert d["period"]["actual_end"] == common[-1]
    assert d["period"]["trading_days"] == len(common) == len(d["equity_curve"])

    expected = aapl[common[-1]] / aapl[common[0]] - 1
    assert d["portfolio"]["metrics"]["total_return"] == pytest.approx(expected, rel=1e-5)
    expected_b = spy[common[-1]] / spy[common[0]] - 1
    assert d["benchmark"]["metrics"]["total_return"] == pytest.approx(expected_b, rel=1e-5)


def test_uses_adjusted_not_raw_close():
    """2330 每季配息：還原股價報酬必須大於原始收盤價報酬，證明回測用的是 Adj Close。"""
    d = assert_ok(run_backtest(["2330"], start=START, end=END))
    adj, raw = _adj_by_date("2330"), _close_by_date("2330")
    a, b = d["period"]["actual_start"], d["period"]["actual_end"]
    adj_ret, raw_ret = adj[b] / adj[a] - 1, raw[b] / raw[a] - 1
    assert d["portfolio"]["metrics"]["total_return"] == pytest.approx(adj_ret, rel=1e-5)
    assert adj_ret > raw_ret


def test_monthly_rebalance_matches_share_based_simulation():
    """以「持股股數」逐日模擬每月再平衡，與向量化實作的期末淨值比對。"""
    capital, w = 1_000_000.0, {"2330": 0.6, "2454": 0.4}
    d = assert_ok(run_backtest(list(w), weights=list(w.values()), start=START, end=END,
                               rebalance="monthly", initial_capital=capital))
    px = {s: _adj_by_date(s) for s in w}
    bench = _adj_by_date("0050")
    dates = sorted(set.intersection(*(set(p) for p in px.values()), set(bench)))

    shares = {s: capital * w[s] / px[s][dates[0]] for s in w}
    value = capital
    for prev, day in zip(dates, dates[1:]):
        value = sum(shares[s] * px[s][day] for s in w)
        if day[:7] != prev[:7]:  # 新月份第一個交易日收盤再平衡
            shares = {s: value * w[s] / px[s][day] for s in w}
    assert d["portfolio"]["final_value"] == pytest.approx(value, rel=1e-5)


def test_metrics_and_curve_are_consistent():
    capital = 500_000.0
    d = assert_ok(run_backtest(["AAPL", "MSFT"], start=START, end=END, initial_capital=capital))
    curve = d["equity_curve"]
    assert curve[0]["portfolio"] == pytest.approx(capital)
    assert curve[0]["benchmark"] == pytest.approx(capital)
    assert curve[-1]["portfolio"] == pytest.approx(d["portfolio"]["final_value"])

    peak, mdd = curve[0]["portfolio"], 0.0
    for pt in curve:
        peak = max(peak, pt["portfolio"])
        mdd = min(mdd, pt["portfolio"] / peak - 1)
    m = d["portfolio"]["metrics"]
    assert m["max_drawdown"] == pytest.approx(mdd, abs=1e-5)
    assert -1 < m["max_drawdown"] <= 0
    assert m["max_drawdown_peak"] <= m["max_drawdown_trough"]


@pytest.mark.parametrize("symbols, bench", [(["2330"], "0050"), (["AAPL"], "SPY")])
def test_default_benchmark_is_total_return_etf(symbols, bench):
    d = assert_ok(run_backtest(symbols, start=START, end=END))
    assert d["benchmark"]["symbol"] == bench
    assert d["benchmark"]["note"] is None


def test_price_index_benchmark_is_flagged():
    d = assert_ok(run_backtest(["2330"], start=START, end=END, benchmark="^TWII"))
    assert d["benchmark"]["note"] and "不含股利" in d["benchmark"]["note"]


def test_mixed_market_warns_about_currency_and_dropped_days():
    d = assert_ok(run_backtest(["2330", "AAPL"], start=START, end=END, benchmark="SPY"))
    joined = " ".join(d["warnings"])
    assert "幣別不同" in joined
    assert "非共同交易日" in joined


def test_any_missing_symbol_fails_whole_backtest():
    assert_error(run_backtest(["AAPL", "ZZZZZQ"], start=START, end=END))


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(symbols=["AAPL", "MSFT"], weights=[0.5, 0.6]),
        dict(symbols=["AAPL", "MSFT"], weights=[1.2, -0.2]),
        dict(symbols=["AAPL"], weights=[0.5, 0.5]),
        dict(symbols=["AAPL"], rebalance="daily"),
        dict(symbols=["AAPL", "AAPL"]),
        dict(symbols=[]),
    ],
)
def test_invalid_inputs_are_errors(kwargs):
    assert_error(run_backtest(start=START, end=END, **kwargs))


# ---------------------------------------------------------------- 定期定額（DCA）

def test_dca_matches_independent_simulation():
    """以獨立邏輯判斷每月投入日並逐日累積股數，與引擎的期末市值、累計投入比對。"""
    amt, day, w = 10_000.0, 6, {"2330": 0.7, "2454": 0.3}
    r = run_backtest(list(w), weights=list(w.values()), start=START, end=END, mode="dca", contribution=amt, dca_day=day)
    d = assert_ok(r)
    px = {s: _adj_by_date(s) for s in w}
    bench = _adj_by_date("0050")
    dates = sorted(set.intersection(*(set(p) for p in px.values()), set(bench)))

    buy_days, done_months = [dates[0]], {dates[0][:7]}
    for x in dates[1:]:
        if x[:7] not in done_months and int(x[8:]) >= day:
            buy_days.append(x)
            done_months.add(x[:7])
    shares = {s: 0.0 for s in w}
    for x in buy_days:
        for s in w:
            shares[s] += amt * w[s] / px[s][x]
    final = sum(shares[s] * px[s][dates[-1]] for s in w)

    assert d["mode"] == "dca"
    assert d["total_invested"] == pytest.approx(amt * len(buy_days))
    assert d["portfolio"]["final_value"] == pytest.approx(final, rel=1e-5)
    assert d["portfolio"]["metrics"]["total_return"] == pytest.approx(final / (amt * len(buy_days)) - 1, rel=1e-4)
    assert d["equity_curve"][-1]["invested"] == pytest.approx(amt * len(buy_days))


def test_dca_xirr_zeroes_npv():
    d = assert_ok(run_backtest(["AAPL"], start=START, end=END, mode="dca", contribution=500, dca_day=15))
    curve = d["equity_curve"]
    from datetime import date
    flows, prev = [], 0.0
    for pt in curve:
        if pt["invested"] > prev:
            flows.append((date.fromisoformat(pt["date"]), -(pt["invested"] - prev)))
            prev = pt["invested"]
    flows.append((date.fromisoformat(curve[-1]["date"]), d["portfolio"]["final_value"]))
    r = d["portfolio"]["metrics"]["xirr"]
    t0 = flows[0][0]
    npv = sum(cf / (1 + r) ** ((t - t0).days / 365.25) for t, cf in flows)
    assert abs(npv) / d["total_invested"] < 1e-4


def test_lump_sum_xirr_equals_cagr():
    m = assert_ok(run_backtest(["SPY"], start=START, end=END))["portfolio"]["metrics"]
    assert m["xirr"] == pytest.approx(m["cagr"], abs=1e-5)


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(mode="dca"),                                       # 缺 contribution
        dict(mode="dca", contribution=1000, dca_day=31),        # 日期超出範圍
        dict(mode="dca", contribution=1000, rebalance="monthly"),
        dict(mode="weekly"),
    ],
)
def test_invalid_dca_inputs_are_errors(kwargs):
    assert_error(run_backtest(["AAPL"], start=START, end=END, **kwargs))
