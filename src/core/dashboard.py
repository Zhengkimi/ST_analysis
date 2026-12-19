"""Dashboard 資料彙整。

產出（皆為真實抓取，失敗項目以 error envelope 原樣保留，前端據此顯示「資料取得失敗」）：
- data.json：大盤指數、四類選股排行（台股個股／台股ETF／美股個股／美股ETF × 市值／成交量／漲幅／跌幅）、
  資料集索引（排行上榜標的 ∪ 自選清單 ∪ 基準）、回測預設值。
- data/series/<代號>.json：每檔標的的 K 線＋均線、長期還原股價（供瀏覽器端回測）、近期新聞。

設定檔（自選清單、回測預設）屬使用者選擇，不是資料。
"""

from __future__ import annotations

import json
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .news import get_stock_news
from .quotes import get_quote
from .schema import aggregate
from .screener import CATEGORIES, RANKINGS, screen_market
from .series import MA_LABELS, build_series
from .symbols import resolve

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "dashboard.json"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "docs"
SERIES_DIR = "data/series"


def load_config(path: str | Path = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    for key in ("market", "custom", "benchmarks"):
        if not isinstance(cfg.get(key), list):
            raise ValueError(f"設定檔缺少 list 欄位：{key}")
    for cat in cfg.get("screen", {}).get("categories", []):
        if cat not in CATEGORIES:
            raise ValueError(f"screen.categories 含未知類別：{cat}")
    bt = cfg.get("backtest_default")
    if not bt or not bt.get("symbols"):
        raise ValueError("設定檔需有 backtest_default.symbols")
    return cfg


def get_market_overview(symbols: list[str]) -> dict[str, Any]:
    """多個指數報價彙整；每個 item 都是獨立的 envelope。"""
    items = [get_quote(s) for s in symbols]
    return aggregate("大盤概況", {"items": items}, items)


def series_filename(symbol: str) -> str:
    return re.sub(r"[^A-Za-z0-9-]", "_", symbol) + ".json"


def _canonical(symbol: str) -> str:
    s = resolve(symbol)
    return s.code if s.market == "US" or s.is_index else s.code


def _build_symbol(item: dict[str, Any], years: float, kline_days: int, news_limit: int, news_days: int) -> dict[str, Any]:
    sym = item["symbol"]
    series = build_series(sym, years=years, kline_days=kline_days)
    name = item.get("name") or (series["data"]["name"] if series["status"] == "ok" else None)
    news = get_stock_news(sym, limit=news_limit, days=news_days,
                          name=name if item["market"] == "TW" else None)
    return {"symbol": sym, "series": series, "news": news}


def build_snapshot(config: dict[str, Any], workers: int = 8) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """回傳 (data.json 內容, {series 檔名: 內容})。"""
    screen_cfg = config.get("screen", {})
    top_n = int(screen_cfg.get("top_n", 5))
    categories = screen_cfg.get("categories", list(CATEGORIES))
    years = float(config.get("backtest_years", 10))
    kline_days = int(config.get("kline_days", 365))
    news_limit = int(config.get("news_per_stock", 3))
    news_days = int(config.get("news_days", 7))

    market = [get_quote(s) for s in config["market"]]
    screens = {cat: screen_market(cat, top_n) for cat in categories}

    # 資料集：排行上榜 ∪ 自選 ∪ 基準（保留每檔的來源標籤）
    universe: dict[str, dict[str, Any]] = {}

    def add(symbol: str, tag: str, name: str | None = None) -> None:
        try:
            key = _canonical(symbol)
            mkt = resolve(symbol).market
        except ValueError:
            return
        entry = universe.setdefault(key, {"symbol": key, "name": name, "market": mkt, "tags": []})
        entry["name"] = entry["name"] or name
        if tag not in entry["tags"]:
            entry["tags"].append(tag)

    for cat, env in screens.items():
        if env["status"] != "ok":
            continue
        for rk, rows in env["data"]["rankings"].items():
            for row in rows:
                add(row["symbol"], f"{cat}:{rk}", row.get("name"))
    for s in config["custom"]:
        add(s, "custom")
    for s in config["benchmarks"]:
        add(s, "benchmark")
    for s in config["backtest_default"]["symbols"]:
        add(s, "backtest_default")

    with ThreadPoolExecutor(max_workers=workers) as pool:
        built = list(pool.map(lambda it: _build_symbol(it, years, kline_days, news_limit, news_days), universe.values()))

    files: dict[str, dict[str, Any]] = {}
    index = []
    for item, b in zip(universe.values(), built):
        fname = series_filename(item["symbol"])
        files[fname] = b
        s = b["series"]
        index.append({
            **item,
            "name": item["name"] or (s["data"]["name"] if s["status"] == "ok" else None),
            "currency": s["data"]["currency"] if s["status"] == "ok" else None,
            "file": f"{SERIES_DIR}/{fname}",
            "series_status": s["status"],
            "series_error": s["error"],
            "adj_start": s["data"]["adj"]["d"][0] if s["status"] == "ok" else None,
            "last_date": s["data"]["last"]["date"] if s["status"] == "ok" else None,
            "news_status": b["news"]["status"],
            "news_error": b["news"]["error"],
        })

    parts = [*market, *screens.values()]
    for b in built:
        parts += [b["series"], b["news"]]

    data = {
        "market": market,
        "market_symbols": config["market"],
        "screens": screens,
        "categories": {c: CATEGORIES[c] for c in categories},
        "rankings": RANKINGS,
        "universe": index,
        "custom": [_canonical(s) for s in config["custom"]],
        "benchmarks": [_canonical(s) for s in config["benchmarks"]],
        "backtest_default": config["backtest_default"],
        "ma_labels": MA_LABELS,
        "settings": {"top_n": top_n, "kline_days": kline_days, "backtest_years": years,
                     "news_per_stock": news_limit, "news_days": news_days},
    }
    return aggregate("Dashboard 快照", data, parts), files


def summarize_errors(snapshot: dict[str, Any]) -> list[dict[str, str]]:
    """列出所有失敗子項（給 CI log 與 dashboard_deployer 檢查用）。"""
    if snapshot["status"] != "ok":
        return [{"where": "snapshot", "error": snapshot["error"], "source_url": snapshot["source_url"]}]
    d = snapshot["data"]
    out = []

    def _add(where: str, env: dict[str, Any]) -> None:
        if env["status"] == "error":
            out.append({"where": where, "error": env["error"], "source_url": env["source_url"]})

    for sym, env in zip(d["market_symbols"], d["market"]):
        _add(f"market:{sym}", env)
    for cat, env in d["screens"].items():
        _add(f"screen:{cat}", env)
    for u in d["universe"]:
        if u["series_status"] == "error":
            out.append({"where": f"series:{u['symbol']}", "error": u["series_error"], "source_url": ""})
        if u["news_status"] == "error":
            out.append({"where": f"news:{u['symbol']}", "error": u["news_error"], "source_url": ""})
    return out


def write_snapshot(snapshot: dict[str, Any], files: dict[str, dict[str, Any]], out_dir: str | Path = DEFAULT_OUTPUT_DIR) -> Path:
    """寫入 out_dir/data.json 與 out_dir/data/series/*.json（先寫暫存目錄再替換，避免半套檔案）。"""
    out = Path(out_dir)
    series_dir = out / SERIES_DIR
    tmp_dir = out / "data" / ".series.tmp"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True)
    dump = lambda obj: json.dumps(obj, ensure_ascii=False, separators=(",", ":"))  # noqa: E731
    for name, content in files.items():
        (tmp_dir / name).write_text(dump(content), encoding="utf-8")
    if series_dir.exists():
        shutil.rmtree(series_dir)
    tmp_dir.replace(series_dir)
    tmp = out / "data.json.tmp"
    tmp.write_text(dump(snapshot), encoding="utf-8")
    tmp.replace(out / "data.json")
    return out / "data.json"
