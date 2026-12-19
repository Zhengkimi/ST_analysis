"""Dashboard 前端：以真實瀏覽器（Playwright Chromium）載入 docs/index.html，資料為本次真實抓取。

- 渲染與互動：大盤卡片、選股排行分頁、搜尋、K 線＋三條均線、失敗項目標示
- 瀏覽器端回測引擎與 src/core/backtest.py 逐項比對（同一份還原股價，單筆＋再平衡、定期定額）

需要網路（Tailwind / Plotly CDN 與即時資料），標記為 live。
"""

import functools
import http.server
import json
import os
import shutil
import threading
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.core.backtest import REBALANCE_RULES, compute_metrics, simulate
from src.core.dashboard import build_snapshot, write_snapshot

pytestmark = pytest.mark.live
playwright = pytest.importorskip("playwright.sync_api")

DOCS = Path(__file__).resolve().parents[1] / "docs"

CFG = {
    "market": ["TAIEX", "^GSPC", "ZZZZZQ"],  # ZZZZZQ 不存在：必須顯示為失敗卡片
    "screen": {"top_n": 3, "categories": ["tw_etf"]},
    "custom": ["2330", "2454", "AAPL", "00981A", "9999"],  # 9999 不存在；00981A 上市未滿五年
    "benchmarks": ["0050", "SPY"],
    "kline_days": 1827,
    "backtest_years": 5,
    "news_per_stock": 2,
    "news_days": 7,
    "backtest_default": {"symbols": ["2330", "2454"], "weights": [0.6, 0.4], "mode": "dca", "contribution": 10000,
                         "dca_day": 6, "years": 3, "benchmark": "0050", "rebalance": "none", "initial_capital": 1000000},
}


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):  # 不輸出每筆請求
        pass


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    """真實抓取一次小型資料集，連同 index.html 放進暫存目錄並起本機伺服器。"""
    root = tmp_path_factory.mktemp("site")
    snap, files = build_snapshot(CFG)
    assert snap["status"] == "ok", snap["error"]
    write_snapshot(snap, files, root)
    shutil.copy(DOCS / "index.html", root / "index.html")
    handler = functools.partial(_QuietHandler, directory=str(root))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield root, f"http://127.0.0.1:{server.server_address[1]}/index.html", snap
    server.shutdown()


@pytest.fixture()
def page(site):
    _, url, _ = site
    p = playwright.sync_playwright().start()
    # PW_CHANNEL=chrome 可改用系統安裝的 Google Chrome（未下載 Playwright Chromium 時）
    browser = p.chromium.launch(channel=os.getenv("PW_CHANNEL") or None)
    pg = browser.new_page(viewport={"width": 1280, "height": 900})
    errors: list[str] = []
    pg.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    pg.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
    pg.goto(url, wait_until="networkidle", timeout=60000)  # CDN 在慢速網路下可能超過預設 30 秒
    pg.wait_for_function("document.body.dataset.ready", timeout=60000)
    pg.errors = errors
    yield pg
    browser.close()
    p.stop()


def test_initial_render_without_errors(page, site):
    _, _, snap = site
    assert page.evaluate("document.body.dataset.ready") == "1"
    assert page.errors == [], page.errors
    # 大盤：3 張卡片，ZZZZZQ 為失敗卡片，成功卡片都有來源連結
    assert page.locator("#market > div").count() == 3
    assert page.locator("#market .err").count() == 1
    assert "資料取得失敗" in page.locator("#market .err").inner_text()
    assert page.locator("#market > div:not(.err) .src a").count() == 2
    assert page.locator("#market .err .src a").count() == 1  # 失敗卡片也附上嘗試抓取的來源
    assert "項資料取得失敗" in page.locator("#notice").inner_text()
    # 選股排行：類別分頁（tw_etf + 自選）、4 種排行、表格列數 = 該排行筆數
    assert page.locator("#cat-tabs button").count() == 2
    assert page.locator("#rank-tabs button").count() == 4
    rows = snap["data"]["screens"]["tw_etf"]["data"]["rankings"]["market_cap"]
    assert page.locator("#screen-panel tbody tr").count() == len(rows)
    assert page.locator("#screen-panel .src a").count() >= 1
    # 個股：預設第一個自選標的，K 線含 3 條均線＋成交量
    names = page.evaluate("document.getElementById('kline').data.map(t => t.name)")
    assert names == ["K 線", "月線 MA20", "季線 MA60", "年線 MA240", "成交量"]
    assert "2330" in page.locator("#stock-panel").inner_text()
    # 回測：預設定期定額已執行並出圖
    page.wait_for_selector("#bt-chart .main-svg")
    assert "每月定期定額" in page.locator("#bt-result").inner_text()
    assert "XIRR" in page.locator("#bt-result").inner_text()


def test_screen_tabs_and_search(page):
    page.click('#rank-tabs [data-rank="volume"]')
    assert page.locator('#rank-tabs [data-rank="volume"]').get_attribute("aria-pressed") == "true"
    # 自選清單：9999 標示為資料取得失敗
    page.click('#cat-tabs [data-cat="custom"]')
    assert page.locator("#rank-tabs button").count() == 0
    assert "資料取得失敗" in page.locator("#screen-panel").inner_text()
    page.click('#screen-panel tr.pick[data-sym="AAPL"]')
    page.wait_for_function("document.getElementById('stock-panel').innerText.includes('AAPL') && document.querySelector('#kline .main-svg')")
    # 搜尋資料集外的代號：明確告知，不嘗試編造
    page.fill("#search-input", "ZZZZ")
    page.click("#search button")
    msg = page.locator("#search-msg")
    assert msg.is_visible() and "不在本次資料集中" in msg.inner_text()
    # 搜尋資料集內的代號（大小寫、.TW 後綴皆可）
    page.fill("#search-input", "2454.tw")
    page.click("#search button")
    page.wait_for_function("document.getElementById('stock-panel').innerText.includes('2454')")
    assert not msg.is_visible()
    assert page.errors == [], page.errors


def test_form_validation_messages(page):
    page.locator(".bt-asset .bt-w").first.fill("10")
    page.click("#bt-form button[type=submit]")
    assert "權重合計必須為 100%" in page.locator("#bt-result").inner_text()
    page.click("#bt-equal")
    page.fill("#bt-start", "2025-06-01")
    page.fill("#bt-end", "2025-01-01")
    page.click("#bt-form button[type=submit]")
    assert "開始日期需早於結束日期" in page.locator("#bt-result").inner_text()
    # 混幣別：明確拒絕，不做匯率假設
    r = page.evaluate("""runBacktest({symbols: ["2330", "AAPL"], weights: [0.5, 0.5], benchmark: "0050", mode: "lump_sum",
        start: "2024-01-01", end: "2024-12-31", rebalance: "none", initial_capital: 1000})""")
    assert "幣別不同" in r["error"]
    r = page.evaluate("""runBacktest({symbols: ["9999"], weights: [1], benchmark: "0050", mode: "lump_sum",
        start: "2024-01-01", end: "2024-12-31", rebalance: "none", initial_capital: 1000})""")
    assert "取得失敗" in r["error"]
    r = page.evaluate("""runBacktest({symbols: ["TSLA"], weights: [1], benchmark: "SPY", mode: "lump_sum",
        start: "2024-01-01", end: "2024-12-31", rebalance: "none", initial_capital: 1000})""")
    assert "不在本次資料集中" in r["error"]


# ---------------------------------------------------------------- JS 回測引擎 ↔ Python 比對

def _adj(root: Path, snap: dict, symbol: str) -> pd.Series:
    u = next(u for u in snap["data"]["universe"] if u["symbol"] == symbol)
    adj = json.loads((root / u["file"]).read_text(encoding="utf-8"))["series"]["data"]["adj"]
    return pd.Series(adj["a"], index=pd.to_datetime(adj["d"]), dtype=float).dropna()


def _python_reference(root, snap, p):
    cols = [*p["symbols"], p["benchmark"]]
    df = pd.concat([_adj(root, snap, s) for s in cols], axis=1, join="inner", keys=cols).sort_index()
    df = df.loc[p["start"]:p["end"]]
    kw = dict(mode=p["mode"], initial_capital=p.get("initial_capital", 0.0),
              contribution=p.get("contribution", 0.0), dca_day=p.get("dca_day", 1))
    port, pf = simulate(df[p["symbols"]], np.array(p["weights"]), rule=REBALANCE_RULES[p["rebalance"]], **kw)
    bench, bf = simulate(df[[p["benchmark"]]], np.array([1.0]), rule=None, **kw)
    return df.index, port, pf, compute_metrics(port, pf), bench, compute_metrics(bench, bf)


def _end_date(snap):
    return min(u["last_date"] for u in snap["data"]["universe"] if u["symbol"] in ("2330", "2454", "0050"))


@pytest.mark.parametrize("mode,extra", [
    ("lump_sum", {"rebalance": "quarterly", "initial_capital": 1_000_000}),
    ("lump_sum", {"rebalance": "none", "initial_capital": 500_000}),
    ("dca", {"rebalance": "none", "contribution": 10_000, "dca_day": 6}),
    ("dca", {"rebalance": "none", "contribution": 3_000, "dca_day": 28}),
])
def test_browser_backtest_matches_python_engine(page, site, mode, extra):
    root, _, snap = site
    end = _end_date(snap)
    start = (date.fromisoformat(end) - timedelta(days=3 * 365)).isoformat()
    p = {"symbols": ["2330", "2454"], "weights": [0.6, 0.4], "benchmark": "0050", "mode": mode,
         "start": start, "end": end, **extra}
    js = page.evaluate("p => runBacktest(p)", p)
    assert "error" not in js, js.get("error")
    idx, port, pf, pm, bench, bm = _python_reference(root, snap, p)

    assert js["dates"] == [d.date().isoformat() for d in idx]
    np.testing.assert_allclose(js["portfolio"]["values"], port.to_numpy(), rtol=1e-10)
    np.testing.assert_allclose(js["benchmark"]["values"], bench.to_numpy(), rtol=1e-10)
    np.testing.assert_allclose(js["invested"], pf.cumsum().to_numpy(), rtol=1e-12)
    for js_m, py_m in ((js["portfolio"]["metrics"], pm), (js["benchmark"]["metrics"], bm)):
        for k in ("total_invested", "final_value", "profit"):
            assert js_m[k] == pytest.approx(py_m[k], abs=0.01), k
        for k in ("total_return", "cagr", "xirr", "annual_volatility", "sharpe", "max_drawdown"):
            assert js_m[k] == pytest.approx(py_m[k], abs=1e-6), k  # Python 端四捨五入至 6 位
        assert js_m["max_drawdown_peak"] == py_m["max_drawdown_peak"]
        assert js_m["max_drawdown_trough"] == py_m["max_drawdown_trough"]
    if mode == "dca":
        assert pm["total_invested"] == extra["contribution"] * int((pf > 0).sum())


def _kline_x(page):
    return page.evaluate("document.getElementById('kline').data[0].x")


def test_kline_time_scale_chips(page):
    """時間尺度：預設「年」，可切換月／季／五年；資料不足五年的標的要明確標示。"""
    chips = page.locator("#krange button")
    assert chips.all_inner_texts() == ["月", "季", "年", "五年"]
    assert page.locator('#krange [data-range="1y"]').get_attribute("aria-pressed") == "true"
    x = _kline_x(page)
    last = date.fromisoformat(x[-1])
    assert timedelta(days=350) <= last - date.fromisoformat(x[0]) <= timedelta(days=366)
    assert "近一年" in page.locator("#kline-title").inner_text()

    page.click('#krange [data-range="1m"]')
    x = _kline_x(page)
    assert 15 <= len(x) <= 24 and "近一個月" in page.locator("#kline-title").inner_text()
    assert page.locator("#kline-span").inner_text().startswith(x[0])
    page.click('#krange [data-range="1q"]')
    assert 50 <= len(_kline_x(page)) <= 66

    page.click('#krange [data-range="5y"]')
    x = _kline_x(page)
    assert timedelta(days=1800) <= date.fromisoformat(x[-1]) - date.fromisoformat(x[0]) <= timedelta(days=1827)
    assert page.locator("#kline-note").is_hidden()
    ma240 = page.evaluate("document.getElementById('kline').data[3].y")
    assert ma240[0] is not None, "抓取時多留回看區間，五年圖起點就有年線"

    # 切換標的時保留尺度；00981A 上市未滿五年 → 從第一個交易日開始並標示不足
    page.click('#cat-tabs [data-cat="custom"]')
    page.click('#screen-panel tr.pick[data-sym="00981A"]')
    page.wait_for_function("document.getElementById('stock-panel').innerText.includes('00981A') && document.querySelector('#kline .main-svg')")
    assert page.locator('#krange [data-range="5y"]').get_attribute("aria-pressed") == "true"
    note = page.locator("#kline-note")
    assert note.is_visible() and "不足五年" in note.inner_text()
    assert _kline_x(page)[0] >= "2025-05-01"
    assert page.errors == [], page.errors
