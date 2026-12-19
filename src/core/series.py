"""單一標的的 Dashboard 資料檔：近 N 天 K 線＋均線、長期還原股價（供瀏覽器端回測）、最新一根日 K。

- 均線以「原始收盤價」計算（與 K 線同口徑），月線 MA20、季線 MA60、年線 MA240（台灣慣例的交易日數）。
- 均線需要完整視窗才計算：資料不足 N 日的位置為 null，不以較短視窗代替。
- 還原股價（adj）涵蓋 years 年，給前端回測使用；K 線區間另取最近 kline_days 天（Dashboard 設定約 5 年，
  前端可切換月／季／年／五年）。
- 抓取區間至少為 K 線區間再加 MA_LOOKBACK_DAYS，讓年線在 K 線起點就有完整 240 日視窗。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from .history import YAHOO_NAME, fetch_price_frame
from .http import DEFAULT_TIMEOUT
from .schema import SourceError, fail, from_source_error, ok
from .symbols import resolve

MA_WINDOWS: dict[str, int] = {"ma20": 20, "ma60": 60, "ma240": 240}
MA_LABELS: dict[str, str] = {"ma20": "月線 MA20", "ma60": "季線 MA60", "ma240": "年線 MA240"}
MA_LOOKBACK_DAYS = 380  # 240 個交易日約 350 個日曆天，多留長假緩衝
_TPE = ZoneInfo("Asia/Taipei")


def _arr(s: pd.Series, nd: int) -> list[float | None]:
    return [None if pd.isna(v) else round(float(v), nd) for v in s]


def build_series(symbol: str, years: float = 10, kline_days: int = 365, timeout: float = DEFAULT_TIMEOUT) -> dict[str, Any]:
    try:
        sym = resolve(symbol)
    except ValueError as exc:
        return fail(str(exc), YAHOO_NAME, "https://finance.yahoo.com/", symbol=symbol)
    end = datetime.now(_TPE).date()
    adj_days = round(365.25 * years)
    start = end - timedelta(days=max(adj_days, kline_days + MA_LOOKBACK_DAYS))
    try:
        pf = fetch_price_frame(sym, start, end, timeout)
    except SourceError as exc:
        return from_source_error(exc, symbol=symbol)

    df = pf.df
    close = df["Close"]
    mas = {k: close.rolling(w, min_periods=w).mean() for k, w in MA_WINDOWS.items()}
    win = df.index >= pd.Timestamp(end - timedelta(days=kline_days))
    k = df[win]
    kline = {
        "d": [t.date().isoformat() for t in k.index],
        "o": _arr(k["Open"], 4), "h": _arr(k["High"], 4), "l": _arr(k["Low"], 4), "c": _arr(k["Close"], 4),
        "v": [None if pd.isna(x) else int(x) for x in k["Volume"]],
        **{name: _arr(ma[win], 4) for name, ma in mas.items()},
    }
    adj = df[df.index >= pd.Timestamp(end - timedelta(days=adj_days))]
    last = df.iloc[-1]
    prev = df.iloc[-2] if len(df) > 1 else None
    change = float(last["Close"] - prev["Close"]) if prev is not None else None
    data = {
        "symbol": sym.code if sym.market == "US" or sym.is_index else symbol.upper().split(".")[0],
        "yahoo_symbol": pf.yahoo_symbol,
        "name": pf.name,
        "market": sym.market,
        "currency": pf.currency,
        "last": {
            "date": df.index[-1].date().isoformat(),
            "close": round(float(last["Close"]), 4),
            "prev_close": round(float(prev["Close"]), 4) if prev is not None else None,
            "change": round(change, 4) if change is not None else None,
            "change_pct": round(change / float(prev["Close"]) * 100, 4) if change is not None and prev["Close"] else None,
            "volume": None if pd.isna(last["Volume"]) else int(last["Volume"]),
        },
        "kline": kline,
        "adj": {"d": [t.date().isoformat() for t in adj.index], "a": _arr(adj["Adj Close"], 4)},
    }
    return ok(
        data, YAHOO_NAME, pf.source_url, pf.fetched_at,
        kline_start=kline["d"][0] if kline["d"] else None,
        adj_start=data["adj"]["d"][0],
        dropped_nan_rows=pf.dropped_nan_rows,
        ma_note="均線以原始收盤價計算：月線 MA20、季線 MA60、年線 MA240（交易日）；資料不足完整視窗處為 null",
        price_note="K 線為原始價格；adj 為還原股價（供回測）",
    )
