"""新聞抓取。每則新聞都附原始連結、發佈者與發佈時間，供下游逐條溯源。

- search_news(query, market)：Google News RSS 關鍵字搜尋（台股用繁中、美股用英文版）
- get_stock_news(symbol)：
    * 台股 → Google News RSS，查詢字串為「公司名稱 代號」（名稱取自 TWSE MIS；取不到則只用代號，並記於 meta.query）
    * 美股 → Yahoo Finance 個股新聞（yfinance），含摘要與原文 canonical URL

非新聞內容（論壇貼文、個股／ETF 資料頁）會被濾除，筆數記於 meta.filtered_non_news。

注意：Google News RSS 的使用條款限定「個人、非商業的 feed reader 用途」，
若要做商業或公開再散布，需另行評估授權（詳見 README）。
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote as urlquote

import httpx
import yfinance as yf

from .http import DEFAULT_TIMEOUT, describe_exc, http_get
from .quotes import mis_lookup
from .schema import SourceError, fail, now_iso, ok
from .symbols import resolve

GOOGLE_NEWS_RSS = "https://news.google.com/rss/search"
GOOGLE_NEWS_NAME = "Google News RSS"
YAHOO_NEWS_NAME = "Yahoo Finance News (via yfinance)"
_LOCALES = {
    "TW": {"hl": "zh-TW", "gl": "TW", "ceid": "TW:zh-Hant"},
    "US": {"hl": "en-US", "gl": "US", "ceid": "US:en"},
}


# 非新聞內容過濾：社群論壇貼文、個股／ETF 資料頁不是報導，不可作為漲跌原因的依據。
# 規則依 2026-12-19 實測 Google News RSS 結果歸納；比對不分大小寫。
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


def search_news(
    query: str,
    market: str = "TW",
    limit: int = 10,
    days: int = 7,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Google News RSS 關鍵字搜尋，只保留最近 days 天內的新聞。"""
    market = (market or "TW").upper()
    try:
        _validate(limit, days)
        if market not in _LOCALES:
            raise ValueError(f"market 只接受 TW 或 US，收到：{market!r}")
        if not query or not query.strip():
            raise ValueError("query 不可為空")
    except ValueError as exc:
        return fail(str(exc), GOOGLE_NEWS_NAME, GOOGLE_NEWS_RSS, query=query)

    params = {"q": f"{query.strip()} when:{days}d", **_LOCALES[market]}
    url = str(httpx.Request("GET", GOOGLE_NEWS_RSS, params=params).url)
    try:
        resp = http_get(GOOGLE_NEWS_RSS, params=params, timeout=timeout)
        root = ET.fromstring(resp.content)
    except Exception as exc:  # noqa: BLE001
        return fail(f"Google News RSS 讀取失敗：{describe_exc(exc)}", GOOGLE_NEWS_NAME, url, query=query)
    fetched_at = now_iso()

    cutoff = _cutoff(days)
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    filtered: dict[str, int] = {}
    for node in root.iter("item"):
        title = (node.findtext("title") or "").strip()
        link = (node.findtext("link") or "").strip()
        pub_raw = node.findtext("pubDate")
        src = node.find("source")
        publisher = (src.text or "").strip() if src is not None else None
        if not title or not link or not pub_raw:
            continue  # 缺連結或時間的條目無法溯源，直接略過
        try:
            published = parsedate_to_datetime(pub_raw).astimezone(timezone.utc)
        except (TypeError, ValueError):
            continue
        if published < cutoff:
            continue
        publisher_url = src.get("url") if src is not None else None
        kind = classify_non_news(title, publisher_url)
        if kind:
            filtered[kind] = filtered.get(kind, 0) + 1
            continue
        if publisher and title.endswith(f" - {publisher}"):
            title = title[: -len(f" - {publisher}")].strip()
        if title in seen:
            continue
        seen.add(title)
        items.append({
            "title": title,
            "summary": None,  # Google News RSS 不提供內文摘要
            "publisher": publisher,
            "publisher_url": publisher_url,
            "url": link,
            "published_at": published.isoformat(),
        })
        if len(items) >= limit:
            break

    if not items:
        return fail(
            f"Google News 近 {days} 天查無「{query}」相關新聞（已濾除非新聞內容：{filtered or '無'}）",
            GOOGLE_NEWS_NAME, url, query=query, filtered_non_news=filtered,
        )
    return ok(
        {"query": query, "market": market, "items": items},
        GOOGLE_NEWS_NAME, url, fetched_at,
        url_note="url 為 Google News 轉址連結，點擊後導向原始報導",
        filtered_non_news=filtered,
        filter_note="已濾除論壇貼文與個股／ETF 資料頁（規則見 news.NON_NEWS_TITLE_MARKERS）",
    )


def _yahoo_stock_news(ysym: str, display: str, limit: int, days: int) -> dict[str, Any]:
    url = f"https://finance.yahoo.com/quote/{urlquote(ysym)}/news"
    try:
        raw = yf.Ticker(ysym).get_news(count=max(limit * 2, 20))
    except Exception as exc:  # noqa: BLE001
        return fail(f"Yahoo Finance 新聞讀取失敗：{describe_exc(exc)}", YAHOO_NEWS_NAME, url, symbol=display)
    fetched_at = now_iso()

    cutoff = _cutoff(days)
    items: list[dict[str, Any]] = []
    for entry in raw or []:
        c = entry.get("content") or {}
        title = (c.get("title") or "").strip()
        link = (c.get("canonicalUrl") or {}).get("url") or (c.get("clickThroughUrl") or {}).get("url")
        pub_raw = c.get("pubDate")
        if not title or not link or not pub_raw:
            continue
        try:
            published = datetime.fromisoformat(pub_raw.replace("Z", "+00:00")).astimezone(timezone.utc)
        except ValueError:
            continue
        if published < cutoff:
            continue
        provider = c.get("provider") or {}
        items.append({
            "title": title,
            "summary": (c.get("summary") or None),
            "publisher": provider.get("displayName"),
            "publisher_url": provider.get("url"),
            "url": link,
            "published_at": published.isoformat(),
        })
        if len(items) >= limit:
            break

    if not items:
        return fail(f"Yahoo Finance 近 {days} 天查無 {display} 新聞", YAHOO_NEWS_NAME, url, symbol=display)
    return ok({"symbol": display, "market": "US", "items": items}, YAHOO_NEWS_NAME, url, fetched_at)


def get_stock_news(
    symbol: str,
    market: str | None = None,
    limit: int = 10,
    days: int = 7,
    timeout: float = DEFAULT_TIMEOUT,
    name: str | None = None,
) -> dict[str, Any]:
    """個股（或指數）近期新聞。台股可傳入 name（例如取自官方行情）以省去 MIS 名稱查詢。"""
    try:
        _validate(limit, days)
        sym = resolve(symbol, market)
    except ValueError as exc:
        return fail(str(exc), GOOGLE_NEWS_NAME, GOOGLE_NEWS_RSS, symbol=symbol)

    if sym.market == "US":
        return _yahoo_stock_news(sym.yahoo[0], sym.code, limit, days)

    if sym.is_index:
        query = f"台股 {sym.display}"
        name_note = None
    elif name:
        query = f"{name.strip()} {sym.code}"
        name_note = None
    else:
        try:
            row, _, _ = mis_lookup(sym, timeout)
            query = f"{row.get('n')} {sym.code}" if row.get("n") else sym.code
            name_note = None
        except SourceError as exc:
            query = sym.code
            name_note = f"無法從 MIS 取得公司名稱（{exc.message}），改以代號搜尋"

    result = search_news(query, "TW", limit, days, timeout)
    if result["status"] == "ok":
        result["data"]["symbol"] = sym.code if not sym.is_index else sym.raw.upper()
    if name_note:
        result["meta"]["name_note"] = name_note
    return result
