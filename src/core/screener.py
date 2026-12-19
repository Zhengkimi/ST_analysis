"""選股排行：台股個股／台股 ETF／美股個股／美股 ETF × 市值／成交量／漲幅／跌幅 前 N 名。

台股（官方資料，自行計算排行）
- 行情：臺灣證券交易所 OpenAPI `STOCK_DAY_ALL`（上市）＋ 櫃買中心 OpenAPI 日收盤行情（上櫃）
- 股數：上市公司基本資料 `t187ap03_L`（已發行普通股數）、上市基金基本資料 `t187ap47_L`（發行單位數）；
  上櫃則使用日收盤行情的 `Capitals` 欄位
- 市值 = 收盤價 × 已發行股數（ETF 為發行單位數）；漲跌幅 = 漲跌 ÷ 參考價（收盤價 − 漲跌）
- 個股：4 碼數字且不以 0 開頭，排除 TDR（91xx）；ETF：00 開頭代號

美股（Yahoo Finance 篩選器）
- 個股：美國主要交易所普通股；ETF：美國掛牌 ETF
- 成交量／漲幅／跌幅排行套用流動性門檻（預設：個股市值 ≥ 20 億美元且股價 ≥ 5 美元，
  與 Yahoo「Day Gainers / Most Actives」定義一致；ETF 資產規模 ≥ 10 億美元且價格 ≥ 5 美元），
  避免雞蛋水餃股與權證洗版；門檻會寫進回傳的 filters 供前端揭露。
- 僅保留最新交易日的報價（剔除 regularMarketTime 落後的過期資料）。

任一來源失敗：該來源涵蓋的範圍會從排行中消失，並在 warnings 明確寫出，不以其他資料補齊。
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

import yfinance as yf
from yfinance import EquityQuery, ETFQuery

from .http import DEFAULT_TIMEOUT, describe_exc, http_get
from .schema import fail, now_iso, ok

Category = Literal["tw_stock", "tw_etf", "us_stock", "us_etf"]
CATEGORIES: dict[str, str] = {
    "tw_stock": "台股個股",
    "tw_etf": "台股ETF",
    "us_stock": "美股個股",
    "us_etf": "美股ETF",
}
RANKINGS: dict[str, str] = {
    "market_cap": "市值",
    "volume": "成交量",
    "gainers": "漲幅",
    "losers": "跌幅",
}

TWSE_DAY_ALL = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
TWSE_COMPANY = "https://openapi.twse.com.tw/v1/opendata/t187ap03_L"
TWSE_FUND = "https://openapi.twse.com.tw/v1/opendata/t187ap47_L"
TPEX_DAY_ALL = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes"
YAHOO_SCREENER = "https://query1.finance.yahoo.com/v1/finance/screener"

TWSE_NAME = "臺灣證券交易所 OpenAPI"
TPEX_NAME = "證券櫃檯買賣中心 OpenAPI"
YAHOO_NAME = "Yahoo Finance Screener (via yfinance)"

_TW_STOCK = re.compile(r"^[1-9]\d{3}$")
_TW_TDR = re.compile(r"^91\d{2}$")
_TW_ETF = re.compile(r"^00\d{2,4}[A-Z]?$")
_NY = ZoneInfo("America/New_York")

US_EXCHANGES = ["NMS", "NGM", "NCM", "NYQ", "ASE"]
US_STOCK_MIN_CAP = 2_000_000_000
US_ETF_MIN_AUM = 1_000_000_000
US_MIN_PRICE = 5
US_MIN_VOLUME = 100_000


def _f(v: Any) -> float | None:
    if v is None:
        return None
    s = str(v).replace(",", "").strip()
    if s in ("", "-", "--", "---", "X"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _roc_date(s: str | None) -> str | None:
    """民國日期 1151218 → 2026-12-18。"""
    if not s or not re.fullmatch(r"\d{7}", s.strip()):
        return None
    s = s.strip()
    return date(int(s[:3]) + 1911, int(s[3:5]), int(s[5:7])).isoformat()


def _rank(rows: list[dict[str, Any]], top_n: int) -> dict[str, list[dict[str, Any]]]:
    """依四種指標排序。缺值的列不參與該項排行（不補值）；同值以成交值／成交量決勝。"""
    def tiebreak(r: dict[str, Any]) -> float:
        return r.get("trade_value") or r.get("volume") or 0

    with_cap = [r for r in rows if r.get("market_cap")]
    with_vol = [r for r in rows if r.get("volume")]
    with_pct = [r for r in rows if r.get("change_pct") is not None]
    return {
        "market_cap": sorted(with_cap, key=lambda r: r["market_cap"], reverse=True)[:top_n],
        "volume": sorted(with_vol, key=lambda r: r["volume"], reverse=True)[:top_n],
        "gainers": sorted(with_pct, key=lambda r: (r["change_pct"], tiebreak(r)), reverse=True)[:top_n],
        "losers": sorted(with_pct, key=lambda r: (r["change_pct"], -tiebreak(r)))[:top_n],
    }


# ---------------------------------------------------------------- 台股

def _get_json(url: str, timeout: float) -> list[dict[str, Any]]:
    data = http_get(url, timeout=timeout).json()
    if not isinstance(data, list) or not data:
        raise ValueError("回應不是非空陣列")
    return data


def _tw_row(code: str, name: str, exchange: str, close: float | None, change: float | None,
            volume: float | None, trade_value: float | None, shares: float | None, trade_date: str | None) -> dict[str, Any]:
    pct = None
    if close is not None and change is not None and close - change > 0:
        pct = round(change / (close - change) * 100, 4)
    return {
        "symbol": code,
        "name": name.strip(),
        "market": "TW",
        "exchange": exchange,
        "close": close,
        "change": change,
        "change_pct": pct,
        "volume": int(volume) if volume else None,
        "volume_unit": "股",
        "trade_value": int(trade_value) if trade_value else None,
        "shares": int(shares) if shares else None,
        "market_cap": round(close * shares) if close and shares else None,
        "currency": "TWD",
        "trade_date": trade_date,
    }


def screen_tw(kind: Literal["stock", "etf"], top_n: int = 5, timeout: float = 30) -> dict[str, Any]:
    category = f"tw_{kind}"
    pattern = _TW_STOCK if kind == "stock" else _TW_ETF
    shares_url = TWSE_COMPANY if kind == "stock" else TWSE_FUND
    warnings: list[str] = []
    sources: list[dict[str, str]] = []
    rows: list[dict[str, Any]] = []
    scope: list[str] = []
    dates: set[str] = set()

    # 上市：行情 + 股數
    try:
        day_all = _get_json(TWSE_DAY_ALL, timeout)
        sources.append({"name": f"{TWSE_NAME}（上市每日收盤行情）", "url": TWSE_DAY_ALL})
        shares: dict[str, float] = {}
        try:
            for x in _get_json(shares_url, timeout):
                if kind == "stock":
                    code, n = x.get("公司代號", ""), _f(x.get("已發行普通股數或TDR原股發行股數"))
                else:
                    code, n = x.get("基金代號", ""), _f(x.get("發行單位數/轉換數"))
                if code and n:
                    shares[code.strip()] = n
            sources.append({"name": f"{TWSE_NAME}（{'上市公司基本資料' if kind == 'stock' else '上市基金基本資料'}）", "url": shares_url})
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"上市股數資料取得失敗（{describe_exc(exc)}），上市標的無法計算市值")
        missing = 0
        for x in day_all:
            code = (x.get("Code") or "").strip()
            if not pattern.match(code) or (kind == "stock" and _TW_TDR.match(code)):
                continue
            d = _roc_date(x.get("Date"))
            if d:
                dates.add(d)
            close = _f(x.get("ClosingPrice"))
            if close is None:
                continue  # 當日無成交
            if code not in shares:
                missing += 1
            rows.append(_tw_row(code, x.get("Name", ""), "TWSE", close, _f(x.get("Change")),
                                _f(x.get("TradeVolume")), _f(x.get("TradeValue")), shares.get(code), d))
        scope.append("上市")
        if missing and shares:
            warnings.append(f"上市有 {missing} 檔查無股數資料，未列入市值排行")
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"上市行情取得失敗（{describe_exc(exc)}），排行不含上市標的")

    # 上櫃：行情（含 Capitals 股數）
    try:
        tpex = _get_json(TPEX_DAY_ALL, timeout)
        sources.append({"name": f"{TPEX_NAME}（上櫃每日收盤行情）", "url": TPEX_DAY_ALL})
        for x in tpex:
            code = (x.get("SecuritiesCompanyCode") or "").strip()
            if not pattern.match(code) or (kind == "stock" and _TW_TDR.match(code)):
                continue
            d = _roc_date(x.get("Date"))
            if d:
                dates.add(d)
            close = _f(x.get("Close"))
            if close is None:
                continue
            rows.append(_tw_row(code, x.get("CompanyName", ""), "TPEx", close, _f(x.get("Change")),
                                _f(x.get("TradingShares")), _f(x.get("TransactionAmount")), _f(x.get("Capitals")), d))
        scope.append("上櫃")
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"上櫃行情取得失敗（{describe_exc(exc)}），排行不含上櫃標的")

    if not rows:
        return fail(f"{CATEGORIES[category]}：上市與上櫃行情皆取得失敗（{'；'.join(warnings)}）",
                    TWSE_NAME, TWSE_DAY_ALL, category=category)
    if len(dates) > 1:
        warnings.append(f"上市與上櫃資料日期不一致：{sorted(dates)}")

    data = {
        "category": category,
        "label": CATEGORIES[category],
        "trade_date": max(dates) if dates else None,
        "scope": scope,
        "universe_size": len(rows),
        "rankings": _rank(rows, top_n),
        "filters": {
            "universe": "4 碼普通股（不含 TDR 91xx）" if kind == "stock" else "00 開頭 ETF 代號",
            "market_cap": "收盤價 × 已發行普通股數" if kind == "stock" else "收盤價 × 發行單位數",
            "change_pct": "漲跌 ÷ 參考價（收盤價 − 漲跌）",
            "liquidity": "無額外門檻（當日有成交即納入）；漲跌幅同值時以成交值較大者優先",
        },
        "warnings": warnings,
    }
    return ok(data, f"{TWSE_NAME}、{TPEX_NAME}", sources[0]["url"] if sources else TWSE_DAY_ALL,
              now_iso(), sources=sources)


# ---------------------------------------------------------------- 美股

def _us_screen(query: Any, sort_field: str, asc: bool, size: int = 50) -> list[dict[str, Any]]:
    return yf.screen(query, size=size, sortField=sort_field, sortAsc=asc).get("quotes", [])


def screen_us(kind: Literal["stock", "etf"], top_n: int = 5) -> dict[str, Any]:
    category = f"us_{kind}"
    if kind == "stock":
        base = [EquityQuery("eq", ["region", "us"]), EquityQuery("is-in", ["exchange", *US_EXCHANGES])]
        liquid = base + [EquityQuery("gte", ["intradaymarketcap", US_STOCK_MIN_CAP]),
                         EquityQuery("gte", ["intradayprice", US_MIN_PRICE]),
                         EquityQuery("gte", ["dayvolume", US_MIN_VOLUME])]
        Q, cap_field, quote_type = EquityQuery, "intradaymarketcap", "EQUITY"
        filters = {
            "universe": f"美國主要交易所普通股（{', '.join(US_EXCHANGES)}）",
            "market_cap": "Yahoo 盤中市值，無額外門檻",
            "liquidity": f"成交量／漲幅／跌幅排行：市值 ≥ {US_STOCK_MIN_CAP / 1e8:.0f} 億美元、股價 ≥ {US_MIN_PRICE} 美元、當日成交量 ≥ {US_MIN_VOLUME:,} 股",
        }
    else:
        base = [ETFQuery("eq", ["region", "us"])]
        liquid = base + [ETFQuery("gte", ["fundnetassets", US_ETF_MIN_AUM]),
                         ETFQuery("gte", ["intradayprice", US_MIN_PRICE]),
                         ETFQuery("gte", ["dayvolume", US_MIN_VOLUME])]
        Q, cap_field, quote_type = ETFQuery, "fundnetassets", "ETF"
        filters = {
            "universe": "美國掛牌 ETF",
            "market_cap": "Yahoo 基金淨資產（資產規模），無額外門檻",
            "liquidity": f"成交量／漲幅／跌幅排行：資產規模 ≥ {US_ETF_MIN_AUM / 1e8:.0f} 億美元、價格 ≥ {US_MIN_PRICE} 美元、當日成交量 ≥ {US_MIN_VOLUME:,} 股",
        }
    filters["change_pct"] = "Yahoo regularMarketChangePercent（相對前一交易日收盤）"
    filters["freshness"] = "僅保留最新交易日的報價"
    filters["sorting"] = "向 Yahoo 取前 50 筆候選後，於本地依回傳數值重新排序"

    def combine(parts: list[Any]) -> Any:
        return parts[0] if len(parts) == 1 else Q("and", parts)  # yfinance 的 and 至少要兩個條件

    plan = {
        "market_cap": (combine(base), cap_field, False),
        "volume": (combine(liquid), "dayvolume", False),
        "gainers": (combine(liquid), "percentchange", False),
        "losers": (combine(liquid), "percentchange", True),
    }
    raw: dict[str, list[dict[str, Any]]] = {}
    try:
        for key, (q, field, asc) in plan.items():
            raw[key] = _us_screen(q, field, asc)
    except Exception as exc:  # noqa: BLE001
        return fail(f"{CATEGORIES[category]}：Yahoo 篩選器查詢失敗（{describe_exc(exc)}）",
                    YAHOO_NAME, YAHOO_SCREENER, category=category)
    fetched_at = now_iso()

    def to_row(q: dict[str, Any]) -> dict[str, Any] | None:
        if q.get("quoteType") != quote_type or q.get("regularMarketPrice") is None or not q.get("regularMarketTime"):
            return None
        t = datetime.fromtimestamp(int(q["regularMarketTime"]), _NY)
        cap = q.get("marketCap") if kind == "stock" else q.get("netAssets")
        return {
            "symbol": q["symbol"],
            "name": q.get("longName") or q.get("shortName") or q["symbol"],
            "market": "US",
            "exchange": q.get("fullExchangeName") or q.get("exchange"),
            "close": round(float(q["regularMarketPrice"]), 4),
            "change": round(float(q["regularMarketChange"]), 4) if q.get("regularMarketChange") is not None else None,
            "change_pct": round(float(q["regularMarketChangePercent"]), 4) if q.get("regularMarketChangePercent") is not None else None,
            "volume": int(q["regularMarketVolume"]) if q.get("regularMarketVolume") else None,
            "volume_unit": "股",
            "trade_value": None,
            "market_cap": round(float(cap)) if cap else None,
            "currency": q.get("currency"),
            "trade_date": t.date().isoformat(),
        }

    parsed = {k: [r for r in (to_row(q) for q in v) if r] for k, v in raw.items()}
    all_dates = [r["trade_date"] for rows in parsed.values() for r in rows]
    if not all_dates:
        return fail(f"{CATEGORIES[category]}：Yahoo 篩選器沒有回傳有效報價", YAHOO_NAME, YAHOO_SCREENER, category=category)
    latest = max(all_dates)
    stale = 0
    rankings: dict[str, list[dict[str, Any]]] = {}
    for key, rows in parsed.items():
        fresh = [r for r in rows if r["trade_date"] == latest]
        stale += len(rows) - len(fresh)
        if key != "market_cap":  # 本地再驗一次流動性門檻，不完全依賴 Yahoo 端條件
            fresh = [r for r in fresh if (r["volume"] or 0) >= US_MIN_VOLUME and r["close"] >= US_MIN_PRICE]
        # Yahoo 端的排序與回傳數值不完全一致（實測 dayvolume 排序有誤），以候選清單在本地重新排序
        rankings[key] = _rank(fresh, top_n)[key]

    warnings = []
    if stale:
        warnings.append(f"已剔除 {stale} 筆非最新交易日（{latest}）的過期報價")
    data = {
        "category": category,
        "label": CATEGORIES[category],
        "trade_date": latest,
        "scope": ["美國"],
        "universe_size": None,
        "rankings": rankings,
        "filters": filters,
        "warnings": warnings,
    }
    return ok(data, YAHOO_NAME, YAHOO_SCREENER, fetched_at)


def screen_market(category: str, top_n: int = 5) -> dict[str, Any]:
    """統一入口：category 為 tw_stock / tw_etf / us_stock / us_etf。"""
    if category not in CATEGORIES:
        return fail(f"category 只接受 {list(CATEGORIES)}，收到：{category!r}", YAHOO_NAME, YAHOO_SCREENER)
    if not 1 <= top_n <= 20:
        return fail("top_n 需介於 1~20", YAHOO_NAME, YAHOO_SCREENER)
    market, kind = category.split("_")
    return screen_tw(kind, top_n) if market == "tw" else screen_us(kind, top_n)  # type: ignore[arg-type]
