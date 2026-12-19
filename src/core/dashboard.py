"""Dashboard 資料彙整：大盤概況、自選股（報價＋K 線＋新聞）、投組回測。

輸出本身也是 envelope（schema.aggregate），每個子項保留自己的 source_name / source_url / fetched_at；
抓取失敗的子項以 error envelope 原樣保留，前端據此顯示「資料取得失敗」，絕不補值。
設定檔（自選股、投組權重）屬使用者選擇，不是資料；數字全部來自即時抓取。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .backtest import run_backtest
from .history import get_history
from .news import get_stock_news
from .quotes import get_quote
from .schema import aggregate

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "dashboard.json"
DEFAULT_OUTPUT_PATH = PROJECT_ROOT / "docs" / "data.json"
_TPE = ZoneInfo("Asia/Taipei")


def load_config(path: str | Path = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    for key in ("market", "watchlist", "portfolios"):
        if not isinstance(cfg.get(key), list):
            raise ValueError(f"設定檔缺少 list 欄位：{key}")
    for p in cfg["portfolios"]:
        if not p.get("name") or not p.get("symbols"):
            raise ValueError(f"投組設定需有 name 與 symbols：{p}")
    return cfg


def get_market_overview(symbols: list[str]) -> dict[str, Any]:
    """多個指數報價彙整；每個 item 都是獨立的 envelope。"""
    items = [get_quote(s) for s in symbols]
    return aggregate("大盤概況", {"items": items}, items)


def build_snapshot(config: dict[str, Any]) -> dict[str, Any]:
    today = datetime.now(_TPE).date()
    history_days = int(config.get("history_days", 180))
    news_limit = int(config.get("news_per_stock", 3))
    news_days = int(config.get("news_days", 7))

    market_items = [get_quote(s) for s in config["market"]]

    stocks = []
    for sym in config["watchlist"]:
        stocks.append({
            "symbol": sym,
            "quote": get_quote(sym),
            "history": get_history(sym, start=today - timedelta(days=history_days), end=today),
            "news": get_stock_news(sym, limit=news_limit, days=news_days),
        })

    portfolios = []
    for p in config["portfolios"]:
        years = float(p.get("years", 3))
        portfolios.append({
            "name": p["name"],
            "result": run_backtest(
                p["symbols"],
                weights=p.get("weights"),
                start=today - timedelta(days=round(365.25 * years)),
                end=today,
                benchmark=p.get("benchmark"),
                initial_capital=float(p.get("initial_capital", 1_000_000)),
                rebalance=p.get("rebalance", "none"),
            ),
        })

    parts = [*market_items]
    for s in stocks:
        parts += [s["quote"], s["history"], s["news"]]
    parts += [p["result"] for p in portfolios]

    data = {
        "market": market_items,
        "stocks": stocks,
        "portfolios": portfolios,
        "config": {k: config[k] for k in ("market", "watchlist", "portfolios")},
    }
    return aggregate("Dashboard 快照", data, parts)


def summarize_errors(snapshot: dict[str, Any]) -> list[dict[str, str]]:
    """列出快照中所有失敗子項（給 CI log 與 dashboard_deployer 檢查用）。"""
    if snapshot["status"] != "ok":
        return [{"where": "snapshot", "error": snapshot["error"], "source_url": snapshot["source_url"]}]
    d = snapshot["data"]
    out = []

    def _add(where: str, env: dict[str, Any]) -> None:
        if env["status"] == "error":
            out.append({"where": where, "error": env["error"], "source_url": env["source_url"]})

    for sym, env in zip(d["config"]["market"], d["market"]):
        _add(f"market:{sym}", env)
    for s in d["stocks"]:
        for k in ("quote", "history", "news"):
            _add(f"stock:{s['symbol']}:{k}", s[k])
    for p in d["portfolios"]:
        _add(f"portfolio:{p['name']}", p["result"])
    return out


def write_snapshot(snapshot: dict[str, Any], path: str | Path = DEFAULT_OUTPUT_PATH) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)
    return path
