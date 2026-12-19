"""新聞抓取。每則新聞都附原始連結、發佈者與發佈時間，供下游逐條溯源。

已停用 Google News RSS（其條款限定個人、非商業用途，不適合公開發佈的圖卡與推播）。目前來源：

- get_stock_news(symbol)：
    * 台股個股 → ① 臺灣證券交易所／櫃買中心 OpenAPI「每日重大訊息」（官方公告，依政府資料開放授權條款可商用，
      需標示來源）＋ ② Yahoo Finance 個股新聞（英文）。重大訊息列在前面。
      Yahoo 對台股常回傳同時標註多檔股票的綜合報導（例如 2330 混入 SpaceX、Anthropic 的新聞），
      因此台股只保留「相關代號不超過 MAX_RELATED_TICKERS 檔」的報導，濾除筆數記於 meta.filtered_multi_ticker。
    * 台股指數 → Yahoo Finance（^TWII）；櫃買指數在 Yahoo 沒有代號，回傳 error
    * 美股 → Yahoo Finance 個股新聞（含摘要與原文 canonical URL）
- search_news(query)：Yahoo Finance 搜尋的新聞結果（英文關鍵字效果較佳，中文關鍵字常無結果）

限制：重大訊息 API 只提供「最新一日」的公告，不是 days 天內的完整紀錄（記於 meta.material_note）。
非新聞內容（論壇貼文、資料頁）仍會被濾除，筆數記於 meta.filtered_non_news。
"""

from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote as urlquote
from zoneinfo import ZoneInfo

import yfinance as yf

from .http import DEFAULT_TIMEOUT, describe_exc, http_get
from .schema import fail, now_iso, ok
from .symbols import resolve

YAHOO_NEWS_NAME = "Yahoo Finance News (via yfinance)"
YAHOO_SEARCH_NAME = "Yahoo Finance Search (via yfinance)"
YAHOO_SEARCH_URL = "https://query2.finance.yahoo.com/v1/finance/search"
MATERIAL_SOURCES = [
    ("臺灣證券交易所 OpenAPI（上市公司每日重大訊息）", "https://openapi.twse.com.tw/v1/opendata/t187ap04_L", "證交所重大訊息"),
    ("證券櫃檯買賣中心 OpenAPI（上櫃公司每日重大訊息）", "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O", "櫃買中心重大訊息"),
]
MATERIAL_NOTE = "重大訊息 API 只提供最新一日的公告"
MAX_RELATED_TICKERS = 3
SUMMARY_MAX = 300
_TPE = ZoneInfo("Asia/Taipei")


# 非新聞內容過濾：社群論壇貼文、個股／ETF 資料頁不是報導，不可作為漲跌原因的依據。比對不分大小寫。
NON_NEWS_TITLE_MARKERS: dict[str, str] = {
    "股市爆料同學會": "論壇貼文",
    "爆料同學會": "論壇貼文",
    "批踢踢": "論壇貼文",
    "ptt": "論壇貼文",
    "dcard": "論壇貼文",
    "mobile01": "論壇貼文",
    "討論區": "論壇貼文",
    "個股概覽": "資料頁",
    "持股明細總覽": "資料頁",
}
NON_NEWS_DOMAINS: dict[str, str] = {
    "ptt.cc": "論壇貼文",
    "dcard.tw": "論壇貼文",
    "mobile01.com": "論壇貼文",
}


def classify_non_news(title: str, publisher_url: str | None = None) -> str | None:
    """若為非新聞內容回傳類別（論壇貼文／資料頁），否則回傳 None。"""
    low = title.lower()
    for marker, kind in NON_NEWS_TITLE_MARKERS.items():
        if marker.lower() in low:
            return kind
    host = (publisher_url or "").lower()
    for domain, kind in NON_NEWS_DOMAINS.items():
        if domain in host:
            return kind
    return None


def _cutoff(days: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days)


def _validate(limit: int, days: int) -> None:
    if not 1 <= limit <= 50:
        raise ValueError("limit 需介於 1~50")
    if not 1 <= days <= 30:
        raise ValueError("days 需介於 1~30")


def _clean(s: str | None) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


# ---------------------------------------------------------------- 官方重大訊息

_material_cache: dict[str, tuple[float, list[dict[str, Any]], str]] = {}
_material_lock = threading.Lock()
MATERIAL_TTL = 300  # 秒；建置 Dashboard 時數十檔共用同一份公告清單


def _material_rows(url: str, timeout: float) -> tuple[list[dict[str, Any]], str]:
    with _material_lock:
        hit = _material_cache.get(url)
        if hit and time.monotonic() - hit[0] < MATERIAL_TTL:
            return hit[1], hit[2]
    rows = http_get(url, timeout=timeout).json()
    if not isinstance(rows, list):
        raise ValueError("回應格式不是清單")
    rows = [{k.strip(): v for k, v in r.items()} for r in rows]  # 上市資料的「主旨 」欄名帶尾端空白
    fetched_at = now_iso()
    with _material_lock:
        _material_cache[url] = (time.monotonic(), rows, fetched_at)
    return rows, fetched_at


def _roc_datetime(d: str, t: str) -> datetime:
    d, t = str(d).strip(), str(t).strip().zfill(6)
    return datetime(int(d[:-4]) + 1911, int(d[-4:-2]), int(d[-2:]), int(t[:2]), int(t[2:4]), int(t[4:6]), tzinfo=_TPE)


def _material_info(code: str, days: int, timeout: float) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """回傳（該公司的重大訊息, 各來源狀態）。"""
    items: list[dict[str, Any]] = []
    status: list[dict[str, Any]] = []
    cutoff = _cutoff(days)
    for name, url, publisher in MATERIAL_SOURCES:
        try:
            rows, fetched_at = _material_rows(url, timeout)
        except Exception as exc:  # noqa: BLE001
            status.append({"name": name, "url": url, "status": "error", "error": f"讀取失敗：{describe_exc(exc)}", "count": 0})
            continue
        found = 0
        for r in rows:
            if str(r.get("公司代號") or r.get("SecuritiesCompanyCode") or "").strip() != code:
                continue
            try:
                published = _roc_datetime(r["發言日期"], r.get("發言時間") or "0")
            except (KeyError, ValueError):
                continue  # 缺發言日期的公告無法溯源時間，略過
            title = _clean(r.get("主旨"))
            if published < cutoff or not title:
                continue
            summary = _clean(r.get("說明"))
            items.append({
                "title": title,
                "summary": (summary[:SUMMARY_MAX] + ("…" if len(summary) > SUMMARY_MAX else "")) if summary else None,
                "summary_truncated": len(summary) > SUMMARY_MAX,
                "publisher": publisher,
                "publisher_url": None,
                "url": url,
                "published_at": published.isoformat(),
                "kind": "重大訊息",
            })
            found += 1
        status.append({"name": name, "url": url, "status": "ok", "error": None, "count": found, "fetched_at": fetched_at})
    items.sort(key=lambda x: x["published_at"], reverse=True)
    return items, status


# ---------------------------------------------------------------- Yahoo Finance

def _yahoo_news(ysym: str, limit: int, days: int, max_tickers: int | None) -> dict[str, Any]:
    """Yahoo 個股新聞。回傳 {items, url, error, filtered_multi_ticker, filtered_non_news}。"""
    url = f"https://finance.yahoo.com/quote/{urlquote(ysym)}/news"
    out: dict[str, Any] = {"items": [], "url": url, "error": None, "filtered_multi_ticker": 0, "filtered_non_news": {}}
    try:
        raw = yf.Ticker(ysym).get_news(count=max(limit * 3, 20))
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"Yahoo Finance 新聞讀取失敗：{describe_exc(exc)}"
        return out
    cutoff = _cutoff(days)
    for entry in raw or []:
        c = entry.get("content") or {}
        title = (c.get("title") or "").strip()
        link = (c.get("canonicalUrl") or {}).get("url") or (c.get("clickThroughUrl") or {}).get("url")
        pub_raw = c.get("pubDate")
        if not title or not link or not pub_raw:
            continue  # 缺連結或時間的條目無法溯源
        try:
            published = datetime.fromisoformat(pub_raw.replace("Z", "+00:00")).astimezone(timezone.utc)
        except ValueError:
            continue
        if published < cutoff:
            continue
        provider = c.get("provider") or {}
        kind = classify_non_news(title, provider.get("url"))
        if kind:
            out["filtered_non_news"][kind] = out["filtered_non_news"].get(kind, 0) + 1
            continue
        stock_tickers = (c.get("finance") or {}).get("stockTickers") or []
        tickers = list(dict.fromkeys(t["symbol"] for t in stock_tickers if t.get("symbol")))
        if max_tickers is not None and len(tickers) > max_tickers:
            out["filtered_multi_ticker"] += 1
            continue
        out["items"].append({
            "title": title,
            "summary": c.get("summary") or None,
            "publisher": provider.get("displayName"),
            "publisher_url": provider.get("url"),
            "url": link,
            "published_at": published.isoformat(),
            "kind": "新聞",
            "related_tickers": tickers,
        })
        if len(out["items"]) >= limit:
            break
    return out


def search_news(
    query: str,
    market: str = "TW",
    limit: int = 10,
    days: int = 7,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Yahoo Finance 搜尋的新聞結果，只保留最近 days 天。market 僅作標記（Yahoo 搜尋不分市場）。"""
    url = f"{YAHOO_SEARCH_URL}?q={urlquote(query or '')}"
    try:
        _validate(limit, days)
        if (market or "").upper() not in ("TW", "US"):
            raise ValueError(f"market 只接受 TW 或 US，收到：{market!r}")
        if not query or not query.strip():
            raise ValueError("query 不可為空")
    except ValueError as exc:
        return fail(str(exc), YAHOO_SEARCH_NAME, url, query=query)

    try:
        raw = yf.Search(query.strip(), max_results=1, news_count=max(limit * 2, 10), timeout=int(timeout)).news
    except Exception as exc:  # noqa: BLE001
        return fail(f"Yahoo Finance 搜尋失敗：{describe_exc(exc)}", YAHOO_SEARCH_NAME, url, query=query)
    fetched_at = now_iso()
    cutoff = _cutoff(days)
    items: list[dict[str, Any]] = []
    non_news: dict[str, int] = {}
    for n in raw or []:
        title, link, ts = (n.get("title") or "").strip(), n.get("link"), n.get("providerPublishTime")
        if not title or not link or not ts:
            continue
        published = datetime.fromtimestamp(int(ts), timezone.utc)
        if published < cutoff:
            continue
        kind = classify_non_news(title)
        if kind:
            non_news[kind] = non_news.get(kind, 0) + 1
            continue
        items.append({
            "title": title, "summary": None, "publisher": n.get("publisher"), "publisher_url": None,
            "url": link, "published_at": published.isoformat(), "kind": "新聞",
            "related_tickers": n.get("relatedTickers") or [],
        })
        if len(items) >= limit:
            break
    if not items:
        return fail(f"Yahoo Finance 搜尋「{query}」近 {days} 天查無新聞（英文關鍵字效果較佳，中文關鍵字常無結果）",
                    YAHOO_SEARCH_NAME, url, query=query, filtered_non_news=non_news)
    return ok({"query": query, "market": market.upper(), "items": items}, YAHOO_SEARCH_NAME, url, fetched_at,
              filtered_non_news=non_news, language_note="Yahoo Finance 新聞以英文為主")


# ---------------------------------------------------------------- 個股新聞

def get_stock_news(
    symbol: str,
    market: str | None = None,
    limit: int = 10,
    days: int = 7,
    timeout: float = DEFAULT_TIMEOUT,
    name: str | None = None,  # noqa: ARG001 — 舊介面保留（原用於 Google News 查詢字串）
) -> dict[str, Any]:
    """個股（或指數）近期新聞。台股：官方重大訊息＋Yahoo 新聞；美股：Yahoo 新聞。"""
    try:
        _validate(limit, days)
        sym = resolve(symbol, market)
    except ValueError as exc:
        return fail(str(exc), YAHOO_NEWS_NAME, "https://finance.yahoo.com/", symbol=symbol)

    display = sym.code if not sym.is_index else sym.raw.upper()

    if sym.market == "US" or sym.is_index:
        if not sym.yahoo:
            return fail(f"{sym.display} 在 Yahoo Finance 沒有代號，目前沒有可用的新聞來源", YAHOO_NEWS_NAME,
                        "https://finance.yahoo.com/", symbol=display)
        y = _yahoo_news(sym.yahoo[0], limit, days, None)
        if y["error"]:
            return fail(y["error"], YAHOO_NEWS_NAME, y["url"], symbol=display)
        meta = {"filtered_non_news": y["filtered_non_news"]}
        if not y["items"]:
            return fail(f"Yahoo Finance 近 {days} 天查無 {display} 新聞", YAHOO_NEWS_NAME, y["url"], symbol=display, **meta)
        return ok({"symbol": display, "market": sym.market, "items": y["items"]}, YAHOO_NEWS_NAME, y["url"], now_iso(), **meta)

    # 台股個股：官方重大訊息 ＋ Yahoo（依序嘗試 .TW / .TWO）
    material, material_status = _material_info(sym.code, days, timeout)
    y: dict[str, Any] = {}
    for ysym in sym.yahoo:
        y = _yahoo_news(ysym, limit, days, MAX_RELATED_TICKERS)
        if y["items"] or y["error"]:
            break
    yahoo_status = {"name": YAHOO_NEWS_NAME, "url": y["url"], "status": "error" if y["error"] else "ok",
                    "error": y["error"], "count": len(y["items"])}
    sources = [*material_status, yahoo_status]
    meta = {
        "sources": sources,
        "material_note": MATERIAL_NOTE,
        "filtered_multi_ticker": y["filtered_multi_ticker"],
        "filter_note": f"Yahoo 台股新聞只保留相關代號不超過 {MAX_RELATED_TICKERS} 檔的報導（濾除多檔綜合報導）",
        "filtered_non_news": y["filtered_non_news"],
    }
    items = (material + y["items"])[:limit]
    if not items:
        detail = "；".join(f"{s['name']}：{s['error'] or str(s['count']) + ' 則'}" for s in sources)
        return fail(f"近 {days} 天查無 {sym.code} 的重大訊息或新聞（{detail}）",
                    "、".join(s["name"] for s in sources), MATERIAL_SOURCES[0][1], symbol=display, **meta)

    # 來源名稱只列出實際被引用的來源（重大訊息以 url 對應，新聞對應 Yahoo）
    used: list[dict[str, Any]] = []
    for it in items:
        src = next(s for s in sources if (s["url"] == it["url"] if it["kind"] == "重大訊息" else s is yahoo_status))
        if src not in used:
            used.append(src)
    return ok({"symbol": display, "market": "TW", "items": items},
              "、".join(s["name"] for s in used), used[0]["url"], now_iso(), **meta)
