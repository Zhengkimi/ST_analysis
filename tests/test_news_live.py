"""新聞：真實連線臺灣證券交易所／櫃買中心重大訊息與 Yahoo Finance，確認每則都可溯源（已不使用 Google News）。"""

from datetime import datetime, timedelta, timezone

import httpx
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
        assert it["url"].startswith("https://")
        assert "news.google.com" not in it["url"]
        assert it["kind"] in ("重大訊息", "新聞")
        assert datetime.fromisoformat(it["published_at"]) >= cutoff


def test_tw_stock_news_uses_official_and_yahoo_sources():
    r = get_stock_news("2330", limit=5, days=7)
    names = [s["name"] for s in r["meta"]["sources"]]
    assert names == [n for n, _, _ in news_mod.MATERIAL_SOURCES] + [news_mod.YAHOO_NEWS_NAME]
    assert r["meta"]["material_note"]
    if r["status"] == "error":  # 近期真的沒有公告也沒有新聞：如實回報每個來源的查詢結果
        assert "查無" in r["error"]
        return
    d = assert_ok(r)
    assert len(d["items"]) <= 5
    _check_items(d["items"], 7)
    for it in d["items"]:
        if it["kind"] == "新聞":
            assert len(it["related_tickers"]) <= news_mod.MAX_RELATED_TICKERS, "多檔綜合報導應被濾除"
    assert "Google" not in r["source_name"]


@pytest.mark.parametrize("url,code_key", [
    ("https://openapi.twse.com.tw/v1/opendata/t187ap04_L", "公司代號"),
    ("https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O", "SecuritiesCompanyCode"),
])
def test_material_info_matches_official_list(url, code_key):
    """直接讀交易所原始清單，挑一家公司，比對 get_stock_news 回傳的重大訊息逐筆一致。"""
    rows = httpx.get(url, timeout=30, headers={"User-Agent": "Mozilla/5.0"}).json()
    rows = [{k.strip(): v for k, v in r.items()} for r in rows]
    codes = [str(r[code_key]).strip() for r in rows if str(r.get(code_key, "")).strip().isdigit()]
    if not codes:
        pytest.skip("今日清單沒有公告（例如假日）")
    code = codes[0]
    expected = sorted(" ".join(r["主旨"].split()) for r in rows if str(r[code_key]).strip() == code)
    r = get_stock_news(code, limit=50, days=30)
    d = assert_ok(r)
    got = sorted(it["title"] for it in d["items"] if it["kind"] == "重大訊息")
    assert got == expected
    for it in d["items"]:
        if it["kind"] == "重大訊息":
            assert it["url"] == url
            assert datetime.fromisoformat(it["published_at"]).utcoffset() == timedelta(hours=8)


def test_us_stock_news():
    r = get_stock_news("NVDA", limit=5, days=7)
    d = assert_ok(r)
    assert "finance.yahoo.com" in r["source_url"]
    _check_items(d["items"], 7)
    assert all(it["publisher"] for it in d["items"])


def test_search_news_by_company_name():
    r = search_news("Nvidia", market="US", limit=5, days=7)
    d = assert_ok(r)
    assert r["source_url"].startswith(news_mod.YAHOO_SEARCH_URL)
    _check_items(d["items"], 7)
    for it in d["items"]:
        assert news_mod.classify_non_news(it["title"]) is None


def test_index_without_news_source_is_error():
    assert "沒有可用的新聞來源" in assert_error(get_stock_news("TPEX"))


def test_invalid_params_are_errors():
    assert_error(search_news("", market="TW"))
    assert_error(search_news("台股", market="JP"))
    assert_error(get_stock_news("2330", limit=0))


def test_material_source_timeout_is_reported(monkeypatch):
    monkeypatch.setattr(news_mod, "MATERIAL_SOURCES", [("測試來源", "http://10.255.255.1/t187ap04_L", "測試")])
    monkeypatch.setattr(news_mod, "_material_cache", {})
    r = get_stock_news("2330", limit=3, days=7, timeout=1)
    src = r["meta"]["sources"][0]
    assert src["status"] == "error" and "讀取失敗" in src["error"]
    if r["status"] == "ok":  # Yahoo 仍有新聞：只引用 Yahoo，來源名稱不可包含失敗的來源
        assert all(it["kind"] == "新聞" for it in r["data"]["items"])
        assert "測試來源" not in r["source_name"]
    else:
        assert "讀取失敗" in r["error"]
