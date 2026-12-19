"""即時／最新報價。

- 台股（含加權、櫃買指數）：臺灣證券交易所「基本市況報導網站」MIS JSON 端點
- 美股（含指數）：Yahoo Finance（yfinance）最近一根日 K

注意：MIS 快照若無成交價（z='-'），直接回報 error，
不以委買／委賣價或前一筆價格替代。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import quote as urlquote
from zoneinfo import ZoneInfo

import httpx
import yfinance as yf

from .http import DEFAULT_TIMEOUT, describe_exc, http_get
from .schema import SourceError, fail, from_source_error, now_iso, ok
from .symbols import Symbol, resolve

MIS_URL = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp"
MIS_NAME = "臺灣證券交易所 基本市況報導網站 (MIS)"
YAHOO_NAME = "Yahoo Finance (via yfinance)"
_TPE = ZoneInfo("Asia/Taipei")


def _num(value: Any) -> float | None:
    """MIS 欄位轉數字；'-'、空字串、None 視為缺值（回 None，不補值）。"""
    if value in (None, "", "-"):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _change(price: float | None, prev: float | None) -> tuple[float | None, float | None]:
    if price is None or prev is None or prev == 0:
        return None, None
    return round(price - prev, 4), round((price / prev - 1) * 100, 4)


def mis_lookup(sym: Symbol, timeout: float = DEFAULT_TIMEOUT) -> tuple[dict[str, Any], str, str]:
    """查 MIS 原始資料列。回傳 (row, source_url, fetched_at)；失敗拋 SourceError。"""
    params = {"ex_ch": "|".join(sym.mis_channels), "json": "1", "delay": "0"}
    url = str(httpx.Request("GET", MIS_URL, params=params).url)
    try:
        payload = http_get(MIS_URL, params=params, timeout=timeout).json()
    except Exception as exc:  # noqa: BLE001 — 任何失敗都要如實回報
        raise SourceError(f"TWSE MIS 連線失敗：{describe_exc(exc)}", MIS_NAME, url) from exc
    fetched_at = now_iso()
    if payload.get("rtcode") != "0000":
        raise SourceError(
            f"TWSE MIS 回應異常：rtcode={payload.get('rtcode')} {payload.get('rtmessage')}",
            MIS_NAME, url,
        )
    rows = [m for m in payload.get("msgArray", []) if m.get("c")]
    if not rows:
        raise SourceError(f"TWSE / TPEx 查無代號 {sym.code}", MIS_NAME, url)
    return rows[0], url, fetched_at


def _tw_quote(sym: Symbol, timeout: float) -> dict[str, Any]:
    try:
        m, url, fetched_at = mis_lookup(sym, timeout)
    except SourceError as exc:
        return from_source_error(exc, symbol=sym.raw)

    price = _num(m.get("z"))
    if price is None:
        return fail(
            f"MIS 快照目前沒有 {m.get('c')} 的成交價（z='-'），不以委買賣價替代",
            MIS_NAME, url, symbol=sym.raw,
        )
    prev = _num(m.get("y"))
    change, change_pct = _change(price, prev)
    as_of = None
    if m.get("d") and m.get("t"):
        as_of = datetime.strptime(f"{m['d']} {m['t']}", "%Y%m%d %H:%M:%S").replace(tzinfo=_TPE).isoformat()

    data = {
        "symbol": m["c"] if not sym.is_index else sym.raw.upper(),
        "name": m.get("n"),
        "market": "TW",
        "exchange": {"tse": "TWSE", "otc": "TPEx"}.get(m.get("ex"), m.get("ex")),
        "is_index": sym.is_index,
        "currency": None if sym.is_index else "TWD",
        "price": price,
        "prev_close": prev,
        "change": change,
        "change_pct": change_pct,
        "open": _num(m.get("o")),
        "high": _num(m.get("h")),
        "low": _num(m.get("l")),
        "volume": _num(m.get("v")),
        "volume_unit": None if sym.is_index else "張（1張=1000股）",
        "as_of": as_of,
    }
    return ok(data, MIS_NAME, url, fetched_at)


def _us_quote(sym: Symbol, timeout: float) -> dict[str, Any]:
    ysym = sym.yahoo[0]
    url = f"https://finance.yahoo.com/quote/{urlquote(ysym)}"
    try:
        ticker = yf.Ticker(ysym)
        df = ticker.history(period="10d", interval="1d", auto_adjust=False, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return fail(f"Yahoo Finance 連線失敗：{describe_exc(exc)}", YAHOO_NAME, url, symbol=sym.raw)
    fetched_at = now_iso()

    df = df.dropna(subset=["Close"]) if not df.empty else df
    if df.empty:
        return fail(f"Yahoo Finance 查無 {ysym} 的報價資料", YAHOO_NAME, url, symbol=sym.raw)

    meta = getattr(ticker, "history_metadata", None) or {}
    last = df.iloc[-1]
    prev = float(df.iloc[-2]["Close"]) if len(df) >= 2 else None
    price = float(last["Close"])
    change, change_pct = _change(price, prev)

    def _opt(col: str) -> float | None:
        v = last.get(col)
        return None if v is None or v != v else float(v)  # v != v 判斷 NaN

    data = {
        "symbol": sym.code,
        "name": meta.get("longName") or meta.get("shortName"),
        "market": "US",
        "exchange": meta.get("fullExchangeName") or meta.get("exchangeName"),
        "is_index": sym.is_index,
        "currency": meta.get("currency"),
        "price": round(price, 4),
        "prev_close": round(prev, 4) if prev is not None else None,
        "change": change,
        "change_pct": change_pct,
        "open": _opt("Open"),
        "high": _opt("High"),
        "low": _opt("Low"),
        "volume": _opt("Volume"),
        "volume_unit": None if sym.is_index else "股",
        "as_of": df.index[-1].date().isoformat(),
    }
    return ok(data, YAHOO_NAME, url, fetched_at, note="價格為最近一根日 K 收盤；美股盤中時為當下成交價")


def get_quote(symbol: str, market: str | None = None, timeout: float = DEFAULT_TIMEOUT) -> dict[str, Any]:
    """取得單一標的最新報價（統一 envelope）。"""
    try:
        sym = resolve(symbol, market)
    except ValueError as exc:
        return fail(str(exc), "st-analysis symbol resolver", "https://finance.yahoo.com/", symbol=symbol)
    if sym.market == "TW":
        return _tw_quote(sym, timeout)
    return _us_quote(sym, timeout)
