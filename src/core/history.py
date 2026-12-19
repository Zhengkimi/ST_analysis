"""歷史日 K（含還原股價 Adjusted Close），資料源：Yahoo Finance（yfinance）。

- 日期區間 start / end 皆為「含當日」（yfinance 的 end 是不含，這裡已換算）。
- 任一列 Adj Close 為 NaN 即整列丟棄並計數回報（meta.dropped_nan_rows），不補值。
- 台股會依序嘗試 .TW（上市）與 .TWO（上櫃）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import quote as urlquote
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf

from .http import DEFAULT_TIMEOUT, describe_exc
from .schema import SourceError, fail, from_source_error, now_iso, ok
from .symbols import Symbol, resolve

YAHOO_NAME = "Yahoo Finance (via yfinance)"
_TPE = ZoneInfo("Asia/Taipei")


def yahoo_history_url(yahoo_symbol: str) -> str:
    return f"https://finance.yahoo.com/quote/{urlquote(yahoo_symbol)}/history"


def parse_range(start: str | date | None, end: str | date | None, default_days: int = 365) -> tuple[date, date]:
    def _d(v: str | date) -> date:
        return v if isinstance(v, date) else datetime.strptime(v, "%Y-%m-%d").date()

    end_d = _d(end) if end else datetime.now(_TPE).date()
    start_d = _d(start) if start else end_d - timedelta(days=default_days)
    if start_d > end_d:
        raise ValueError(f"start ({start_d}) 不可晚於 end ({end_d})")
    return start_d, end_d


@dataclass
class PriceFrame:
    df: pd.DataFrame          # index: 交易日（naive date）；欄位 Open High Low Close Adj Close Volume
    yahoo_symbol: str
    source_url: str
    fetched_at: str
    dropped_nan_rows: int
    currency: str | None
    name: str | None = None


def fetch_price_frame(sym: Symbol, start: date, end: date, timeout: float = DEFAULT_TIMEOUT) -> PriceFrame:
    """抓歷史日 K；失敗或無資料拋 SourceError。"""
    if not sym.yahoo:
        raise SourceError(
            f"{sym.display} 在 Yahoo Finance 沒有歷史資料，無法提供日 K",
            YAHOO_NAME, "https://finance.yahoo.com/",
        )
    last_error = None
    for ysym in sym.yahoo:
        url = yahoo_history_url(ysym)
        try:
            ticker = yf.Ticker(ysym)
            raw = ticker.history(
                start=start.isoformat(),
                end=(end + timedelta(days=1)).isoformat(),
                interval="1d",
                auto_adjust=False,
                timeout=timeout,
            )
        except Exception as exc:  # noqa: BLE001
            last_error = SourceError(f"Yahoo Finance 連線失敗（{ysym}）：{describe_exc(exc)}", YAHOO_NAME, url)
            continue
        fetched_at = now_iso()
        if raw.empty or "Adj Close" not in raw.columns:
            last_error = SourceError(f"Yahoo Finance 查無 {ysym} 在 {start}~{end} 的資料", YAHOO_NAME, url)
            continue

        df = raw[["Open", "High", "Low", "Close", "Adj Close", "Volume"]].copy()
        idx = df.index.tz_localize(None) if df.index.tz is not None else df.index
        df.index = pd.DatetimeIndex(idx).normalize()
        df = df[(df.index >= pd.Timestamp(start)) & (df.index <= pd.Timestamp(end))]
        before = len(df)
        df = df.dropna(subset=["Adj Close", "Close"])
        if df.empty:
            last_error = SourceError(f"Yahoo Finance 的 {ysym} 在 {start}~{end} 無有效收盤價", YAHOO_NAME, url)
            continue
        meta = getattr(ticker, "history_metadata", None) or {}
        return PriceFrame(df, ysym, url, fetched_at, before - len(df), meta.get("currency"),
                          meta.get("longName") or meta.get("shortName"))

    assert last_error is not None
    raise last_error


def get_history(
    symbol: str,
    market: str | None = None,
    start: str | date | None = None,
    end: str | date | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """取得日 K 與還原股價（統一 envelope）。未給 start 時預設抓 end 往前 365 天。"""
    try:
        sym = resolve(symbol, market)
        start_d, end_d = parse_range(start, end)
    except ValueError as exc:
        return fail(str(exc), YAHOO_NAME, "https://finance.yahoo.com/", symbol=symbol)

    try:
        pf = fetch_price_frame(sym, start_d, end_d, timeout)
    except SourceError as exc:
        return from_source_error(exc, symbol=symbol, requested_start=start_d.isoformat(), requested_end=end_d.isoformat())

    def _f(v: Any, nd: int = 4) -> float | None:
        return None if pd.isna(v) else round(float(v), nd)

    rows = [
        {
            "date": ts.date().isoformat(),
            "open": _f(r["Open"]),
            "high": _f(r["High"]),
            "low": _f(r["Low"]),
            "close": _f(r["Close"]),
            "adj_close": _f(r["Adj Close"], 6),
            "volume": None if pd.isna(r["Volume"]) else int(r["Volume"]),
        }
        for ts, r in pf.df.iterrows()
    ]
    data = {
        "symbol": sym.code if sym.market == "US" else sym.raw.upper(),
        "yahoo_symbol": pf.yahoo_symbol,
        "market": sym.market,
        "currency": pf.currency,
        "first_date": rows[0]["date"],
        "last_date": rows[-1]["date"],
        "rows": rows,
    }
    return ok(
        data, YAHOO_NAME, pf.source_url, pf.fetched_at,
        requested_start=start_d.isoformat(),
        requested_end=end_d.isoformat(),
        dropped_nan_rows=pf.dropped_nan_rows,
        price_note="open/high/low/close 為原始價格；adj_close 為還原除權息後收盤價",
    )
