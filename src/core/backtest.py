"""投資組合回測：一律使用 Yahoo Finance 還原股價（Adjusted Close）。

設計原則
- 任何標的或基準抓不到資料 → 整個回測回報 error，不做部分回測、不補值。
- 多標的（含跨市場）只保留「所有標的與基準都有收盤價」的共同交易日（inner join），
  捨棄的日數會寫進 warnings。
- 預設基準採含息 ETF（台股 0050、美股 SPY），與還原股價口徑一致；
  若指定 ^TWII / ^GSPC 等價格指數，結果會標註「基準不含股利」。
- 回傳實際回測區間（首末交易日）、基準、全部假設，供下游原文引用。
"""

from __future__ import annotations

import math
import re
from datetime import date
from typing import Any

import numpy as np
import pandas as pd

from .history import PriceFrame, fetch_price_frame, parse_range
from .http import DEFAULT_TIMEOUT
from .schema import SourceError, fail, from_source_error, ok
from .symbols import Symbol, resolve

BT_NAME = "st-analysis backtest（Yahoo Finance Adjusted Close）"
TRADING_DAYS = 252
DEFAULT_BENCHMARK = {"TW": "0050", "US": "SPY"}
REBALANCE_RULES: dict[str, str | None] = {"none": None, "monthly": "M", "quarterly": "Q", "yearly": "Y"}
_PRICE_INDEXES = {"^TWII", "^GSPC", "^IXIC", "^DJI", "^SOX", "^NDX", "^RUT"}


def _label(sym: Symbol) -> str:
    if sym.is_index:
        return sym.yahoo[0] if sym.yahoo else sym.display
    return sym.code


def portfolio_equity(prices: pd.DataFrame, weights: np.ndarray, capital: float, rule: str | None) -> pd.Series:
    """依權重計算組合淨值。rule=None 為買進持有；否則在每期第一個交易日收盤再平衡。"""
    idx = prices.index
    starts = [0]
    if rule is not None:
        periods = idx.to_period(rule)
        starts += [i for i in range(1, len(idx)) if periods[i] != periods[i - 1]]
    values = np.empty(len(idx))
    v = capital
    px = prices.to_numpy(dtype=float)
    for k, a in enumerate(starts):
        b = starts[k + 1] if k + 1 < len(starts) else len(idx) - 1  # 含 b；下一段從 b 的淨值接續
        seg = v * ((px[a : b + 1] / px[a]) @ weights)
        values[a : b + 1] = seg
        v = seg[-1]
    return pd.Series(values, index=idx)


def compute_metrics(equity: pd.Series) -> dict[str, Any]:
    total = float(equity.iloc[-1] / equity.iloc[0] - 1)
    days = (equity.index[-1] - equity.index[0]).days
    cagr = (1 + total) ** (365.25 / days) - 1 if days > 0 and total > -1 else None
    rets = equity.pct_change().dropna()
    std = float(rets.std(ddof=1)) if len(rets) > 1 else float("nan")
    vol = std * math.sqrt(TRADING_DAYS) if std == std else None
    sharpe = float(rets.mean()) / std * math.sqrt(TRADING_DAYS) if std == std and std > 0 else None
    drawdown = equity / equity.cummax() - 1
    trough = drawdown.idxmin()
    peak = equity.loc[:trough].idxmax()

    def _r(x: float | None) -> float | None:
        return None if x is None else round(float(x), 6)

    return {
        "total_return": _r(total),
        "cagr": _r(cagr),
        "annual_volatility": _r(vol),
        "sharpe": _r(sharpe),
        "max_drawdown": _r(float(drawdown.min())),
        "max_drawdown_peak": peak.date().isoformat(),
        "max_drawdown_trough": trough.date().isoformat(),
    }


def run_backtest(
    symbols: list[str] | str,
    weights: list[float] | None = None,
    start: str | date | None = None,
    end: str | date | None = None,
    benchmark: str | None = None,
    initial_capital: float = 1_000_000.0,
    rebalance: str = "none",
    timeout: float = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """回測投資組合（統一 envelope）。未給 start 時預設 end 往前 3 年。"""
    base_url = "https://finance.yahoo.com/"
    if isinstance(symbols, str):
        symbols = [s for s in re.split(r"[,\s]+", symbols) if s]

    # ---------- 參數驗證 ----------
    try:
        if not symbols:
            raise ValueError("至少需要一個標的")
        if len(symbols) > 20:
            raise ValueError("標的數量上限為 20")
        syms = [resolve(s) for s in symbols]
        labels = [_label(s) for s in syms]
        if len(set(labels)) != len(labels):
            raise ValueError(f"標的重複：{labels}")
        if weights is None:
            w = np.full(len(syms), 1 / len(syms))
        else:
            if len(weights) != len(syms):
                raise ValueError(f"weights 數量（{len(weights)}）需與標的數量（{len(syms)}）相同")
            w = np.asarray(weights, dtype=float)
            if (w <= 0).any():
                raise ValueError("weights 必須全部為正數")
            if abs(w.sum() - 1) > 1e-6:
                raise ValueError(f"weights 總和必須為 1，目前為 {w.sum():.6f}")
        if rebalance not in REBALANCE_RULES:
            raise ValueError(f"rebalance 只接受 {list(REBALANCE_RULES)}")
        if initial_capital <= 0:
            raise ValueError("initial_capital 必須大於 0")
        start_d, end_d = parse_range(start, end, default_days=365 * 3)
        bench_sym = resolve(benchmark) if benchmark else resolve(DEFAULT_BENCHMARK[syms[0].market])
    except ValueError as exc:
        return fail(str(exc), BT_NAME, base_url, symbols=symbols)

    requested = {"requested_start": start_d.isoformat(), "requested_end": end_d.isoformat()}

    # ---------- 抓取還原股價（任一失敗即整體失敗） ----------
    frames: dict[str, PriceFrame] = {}
    bench_label = f"benchmark:{_label(bench_sym)}"
    try:
        for sym, label in [*zip(syms, labels), (bench_sym, bench_label)]:
            frames[label] = fetch_price_frame(sym, start_d, end_d, timeout)
    except SourceError as exc:
        return from_source_error(exc, symbols=symbols, **requested)

    adj = {label: pf.df["Adj Close"] for label, pf in frames.items()}
    union_days = len(pd.concat(adj, axis=1, join="outer", sort=True))
    px = pd.concat(adj, axis=1, join="inner", sort=True)
    if len(px) < 2:
        return fail(
            f"所有標的與基準的共同交易日不足 2 天（{len(px)} 天），無法回測",
            BT_NAME, frames[labels[0]].source_url, symbols=symbols, **requested,
        )

    # ---------- 計算 ----------
    rule = REBALANCE_RULES[rebalance]
    equity = portfolio_equity(px[labels], w, initial_capital, rule)
    bench_eq = initial_capital * px[bench_label] / px[bench_label].iloc[0]

    warnings: list[str] = []
    dropped = union_days - len(px)
    if dropped:
        warnings.append(f"各標的交易日不一致，已捨棄 {dropped} 個非共同交易日（未補值）")
    for label, pf in frames.items():
        name = label.replace("benchmark:", "基準 ")
        first = pf.df.index[0].date()
        if (first - start_d).days > 7:
            warnings.append(f"{name} 最早資料日為 {first}，晚於要求起點 {start_d}，回測起點因此延後")
        if pf.dropped_nan_rows:
            warnings.append(f"{name} 有 {pf.dropped_nan_rows} 筆 Adj Close 為空值，已捨棄")
    currencies = {pf.currency for pf in frames.values()}
    if len(currencies) > 1:
        warnings.append(f"標的與基準幣別不同 {sorted(c or '未知' for c in currencies)}，報酬皆以原幣計算，未做匯率換算")
    bench_note = None
    bench_yahoo = frames[bench_label].yahoo_symbol
    if bench_yahoo in _PRICE_INDEXES:
        bench_note = f"{bench_yahoo} 為價格指數，不含股利；與含息的還原股價組合比較時會低估基準報酬"
        warnings.append(bench_note)

    assets = []
    for sym, label, weight in zip(syms, labels, w):
        pf = frames[label]
        assets.append({
            "symbol": label,
            "yahoo_symbol": pf.yahoo_symbol,
            "currency": pf.currency,
            "weight": round(float(weight), 6),
            "total_return": round(float(px[label].iloc[-1] / px[label].iloc[0] - 1), 6),
            "source_url": pf.source_url,
        })

    bpf = frames[bench_label]
    data = {
        "price_type": "Adjusted Close",
        "rebalance": rebalance,
        "initial_capital": initial_capital,
        "period": {
            **requested,
            "actual_start": px.index[0].date().isoformat(),
            "actual_end": px.index[-1].date().isoformat(),
            "trading_days": len(px),
        },
        "portfolio": {
            "final_value": round(float(equity.iloc[-1]), 2),
            "metrics": compute_metrics(equity),
        },
        "benchmark": {
            "symbol": bench_label.split(":", 1)[1],
            "yahoo_symbol": bpf.yahoo_symbol,
            "currency": bpf.currency,
            "source_url": bpf.source_url,
            "final_value": round(float(bench_eq.iloc[-1]), 2),
            "metrics": compute_metrics(bench_eq),
            "note": bench_note,
        },
        "assets": assets,
        "equity_curve": [
            {"date": ts.date().isoformat(), "portfolio": round(float(p), 2), "benchmark": round(float(b), 2)}
            for ts, p, b in zip(px.index, equity, bench_eq)
        ],
        "assumptions": [
            "價格採 Yahoo Finance Adjusted Close（已還原除權息與分割，股利視為再投入）",
            "未計入交易成本、證交稅、股利稅與滑價",
            "報酬以各標的原幣計算，未做匯率換算",
            "只使用所有標的與基準皆有收盤價的共同交易日，不補值",
            f"Sharpe ratio 以無風險利率 0 計算，年化以每年 {TRADING_DAYS} 個交易日計",
            "買進持有（none）於首日依權重買進後不再調整；monthly/quarterly/yearly 於每期首個交易日收盤再平衡",
        ],
        "warnings": warnings,
    }
    sources = [{"name": label, "url": pf.source_url} for label, pf in frames.items()]
    return ok(
        data,
        BT_NAME,
        frames[labels[0]].source_url,
        max(pf.fetched_at for pf in frames.values()),
        sources=sources,
    )
