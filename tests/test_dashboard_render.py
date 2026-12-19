"""Dashboard 前端渲染：以真實瀏覽器（Playwright Chromium）載入 docs/index.html。

需要網路（Tailwind / Plotly CDN 與即時資料），標記為 live。
"""

import functools
import http.server
import json
import os
import shutil
import threading
from pathlib import Path

import pytest

from src.core.dashboard import build_snapshot, write_snapshot

pytestmark = pytest.mark.live
playwright = pytest.importorskip("playwright.sync_api")

DOCS = Path(__file__).resolve().parents[1] / "docs"


@pytest.fixture()
def site(tmp_path):
    """把 index.html 複製到暫存目錄，搭配測試專用 data.json 起本機伺服器。"""
    shutil.copy(DOCS / "index.html", tmp_path / "index.html")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield tmp_path, f"http://127.0.0.1:{server.server_address[1]}/index.html"
    server.shutdown()


def _open(url):
    p = playwright.sync_playwright().start()
    # PW_CHANNEL=chrome 可改用系統安裝的 Google Chrome（未下載 Playwright Chromium 時）
    browser = p.chromium.launch(channel=os.getenv("PW_CHANNEL") or None)
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
    page.goto(url, wait_until="networkidle", timeout=60000)  # CDN 在慢速網路下可能超過預設 30 秒
    return p, browser, page, errors


CFG = {
    "market": ["TAIEX", "^GSPC", "^IXIC"],
    "watchlist": ["2330", "AAPL"],
    "history_days": 90,
    "news_per_stock": 2,
    "portfolios": [{"name": "測試組合", "symbols": ["AAPL", "MSFT"], "years": 1}],
}


def test_dashboard_renders_real_snapshot_without_errors(site):
    root, url = site
    snap = build_snapshot(CFG)
    write_snapshot(snap, root / "data.json")
    p, browser, page, errors = _open(url)
    try:
        page.wait_for_selector("#kline .main-svg", timeout=15000)
        page.wait_for_selector("#bt-0 .main-svg", timeout=15000)
        assert errors == [], errors
        assert page.locator("#market > div").count() == len(CFG["market"])
        assert "資料更新時間" in page.locator("#meta").inner_text()
        # 每張大盤卡片都要有來源連結
        assert page.locator("#market .src a").count() == len(CFG["market"])
        # 切換個股後 K 線重繪
        page.locator("#stock-tabs button").nth(1).click()
        page.wait_for_selector("#kline .main-svg", timeout=15000)
        assert "AAPL" in page.locator("#stock-panel").inner_text()
        assert errors == [], errors
    finally:
        browser.close()
        p.stop()


def test_failed_items_render_as_error_cards(site):
    root, url = site
    cfg = dict(CFG, market=["TAIEX", "ZZZZZQ"], watchlist=["9999"], portfolios=[])
    snap = build_snapshot(cfg)
    assert snap["status"] == "ok" and snap["meta"]["error_count"] >= 3
    (root / "data.json").write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
    p, browser, page, errors = _open(url)
    try:
        page.wait_for_selector("#market .err", timeout=15000)
        assert errors == [], errors
        assert page.locator("#market .err").count() == 1
        assert "資料取得失敗" in page.locator("#market .err").inner_text()
        stock = snap["data"]["stocks"][0]
        expected = sum(stock[k]["status"] == "error" for k in ("quote", "history", "news"))
        assert expected >= 2  # 報價與歷史必定失敗；新聞以代號搜尋，可能真的有結果
        assert page.locator("#stock-panel .err").count() == expected
        assert "項資料取得失敗" in page.locator("#notice").inner_text()
    finally:
        browser.close()
        p.stop()
