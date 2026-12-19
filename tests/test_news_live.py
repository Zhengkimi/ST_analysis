"""新聞：真實連線 Google News RSS 與 Yahoo Finance，確認每則新聞都可溯源。"""

from datetime import datetime, timedelta, timezone

import pytest

from src.core import get_stock_news, search_news
from src.core import news as news_mod
from tests.conftest import assert_error, assert_ok

pytestmark = pytest.mark.live


def _check_items(items: list[dict], days: int) -> None:
    assert items
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    for it in items:
        assert it["title"]
        assert it["url"].startswith("http")
        assert datetime.fromisoformat(it["published_at"]) >= cutoff


def test_tw_stock_news():
    r = get_stock_news("2330", limit=5, days=7)
    d = assert_ok(r)
    assert "news.google.com" in r["source_url"]
    assert "台積電" in d["query"], "台股新聞應以 MIS 取得的公司名稱查詢"
    assert len(d["items"]) <= 5
    _check_items(d["items"], 7)


def test_us_stock_news():
    r = get_stock_news("NVDA", limit=5, days=7)
    d = assert_ok(r)
    assert "finance.yahoo.com" in r["source_url"]
    _check_items(d["items"], 7)
    assert all(it["publisher"] for it in d["items"])


def test_search_news_market_level():
    d = assert_ok(search_news("台股 加權指數", market="TW", limit=5, days=3))
    _check_items(d["items"], 3)


def test_forum_posts_are_filtered_from_real_results():
    """「台股 加權指數」的原始結果以論壇貼文為主，過濾後不得殘留任何非新聞內容。"""
    r = search_news("台股 加權指數", market="TW", limit=20, days=7)
    d = assert_ok(r)
    for it in d["items"]:
        assert news_mod.classify_non_news(it["title"], it["publisher_url"]) is None
        assert "爆料同學會" not in it["title"]
    assert isinstance(r["meta"]["filtered_non_news"], dict)


def test_invalid_params_are_errors():
    assert_error(search_news("", market="TW"))
    assert_error(search_news("台股", market="JP"))
    assert_error(get_stock_news("2330", limit=0))


def test_news_timeout_reports_error(monkeypatch):
    monkeypatch.setattr(news_mod, "GOOGLE_NEWS_RSS", "http://10.255.255.1/rss/search")
    msg = assert_error(search_news("台股", market="TW", timeout=1))
    assert "讀取失敗" in msg
