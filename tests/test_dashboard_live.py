"""Dashboard 快照：真實連線產生資料，確認資料集組成、溯源完整，失敗項目如實保留。"""

import json
from datetime import date, timedelta

import pandas as pd
import pytest

from src.build_dashboard import main as build_main
from src.core.dashboard import build_snapshot, load_config, summarize_errors, write_snapshot
from src.core.schema import Envelope
from tests.conftest import assert_ok

pytestmark = pytest.mark.live

SMALL = {
    "market": ["TAIEX", "^GSPC"],
    "screen": {"top_n": 3, "categories": ["tw_etf"]},
    "custom": ["2330", "AAPL", "9999"],  # 9999：不存在的台股代號，必須以 error 保留
    "benchmarks": ["0050"],
    "kline_days": 365,
    "backtest_years": 2,
    "news_per_stock": 2,
    "news_days": 7,
    "backtest_default": {"symbols": ["2330"], "weights": [1.0], "mode": "dca", "contribution": 10000,
                         "dca_day": 6, "years": 1, "benchmark": "0050", "rebalance": "none"},
}


@pytest.fixture(scope="module")
def built():
    return build_snapshot(SMALL)


def test_universe_is_screen_rows_plus_custom_and_benchmarks(built):
    snap, files = built
    d = assert_ok(snap)
    syms = {u["symbol"] for u in d["universe"]}
    screen_rows = {r["symbol"] for rows in d["screens"]["tw_etf"]["data"]["rankings"].values() for r in rows}
    assert screen_rows and screen_rows <= syms
    assert {"2330", "AAPL", "9999", "0050"} <= syms
    assert syms == screen_rows | {"2330", "AAPL", "9999", "0050"}
    assert set(d["categories"]) == {"tw_etf"} and set(d["rankings"]) == {"market_cap", "volume", "gainers", "losers"}
    # 每檔標的都有對應的資料檔
    assert {u["file"].rsplit("/", 1)[1] for u in d["universe"]} == set(files)


def test_every_leaf_is_valid_envelope_and_counted(built):
    snap, files = built
    d = snap["data"]
    leaves = [*d["market"], *d["screens"].values()]
    for f in files.values():
        leaves += [f["series"], f["news"]]
    for env in leaves:
        Envelope.model_validate(env)
    m = snap["meta"]
    assert m["ok_count"] + m["error_count"] == len(leaves)
    assert m["ok_count"] == sum(e["status"] == "ok" for e in leaves)
    assert len(summarize_errors(snap)) == m["error_count"]


def test_failed_symbol_is_kept_as_error_not_filled(built):
    snap, files = built
    u = next(u for u in snap["data"]["universe"] if u["symbol"] == "9999")
    assert u["series_status"] == "error" and u["series_error"]
    assert u["adj_start"] is None and u["last_date"] is None
    f = files[u["file"].rsplit("/", 1)[1]]
    assert f["series"]["status"] == "error" and f["series"]["data"] is None
    assert any(e["where"] == "series:9999" for e in summarize_errors(snap))


def test_series_file_has_one_year_kline_mas_and_adj(built):
    snap, files = built
    u = next(u for u in snap["data"]["universe"] if u["symbol"] == "2330")
    s = assert_ok(files[u["file"].rsplit("/", 1)[1]]["series"])
    k = s["kline"]
    first, last = date.fromisoformat(k["d"][0]), date.fromisoformat(k["d"][-1])
    assert timedelta(days=350) <= last - first <= timedelta(days=366)
    n = len(k["d"])
    assert all(len(k[c]) == n for c in ("o", "h", "l", "c", "v", "ma20", "ma60", "ma240"))
    # 均線以「原始收盤價」計算：用 K 線收盤價獨立重算最後一點（年線需 K 線區間外的資料，只驗有值）
    closes = pd.Series(k["c"])
    assert k["ma20"][-1] == pytest.approx(closes.tail(20).mean(), rel=1e-6)
    assert k["ma60"][-1] == pytest.approx(closes.tail(60).mean(), rel=1e-6)
    assert k["ma240"][-1] is not None, "回測抓 2 年資料，年線最後一點必須有值"
    # 長期還原股價：約 backtest_years 年
    a0 = date.fromisoformat(s["adj"]["d"][0])
    assert timedelta(days=700) <= date.fromisoformat(s["adj"]["d"][-1]) - a0 <= timedelta(days=732)
    assert u["adj_start"] == s["adj"]["d"][0] and u["last_date"] == s["last"]["date"]


def test_write_snapshot_writes_index_and_series(built, tmp_path):
    snap, files = built
    write_snapshot(snap, files, tmp_path)
    data = json.loads((tmp_path / "data.json").read_text(encoding="utf-8"))
    Envelope.model_validate(data)
    for u in data["data"]["universe"]:
        f = json.loads((tmp_path / u["file"]).read_text(encoding="utf-8"))
        assert f["symbol"] == u["symbol"]
    # 重寫時舊的資料檔會被整批替換，不留下孤兒檔
    (tmp_path / "data" / "series" / "OLD.json").write_text("{}", encoding="utf-8")
    write_snapshot(snap, files, tmp_path)
    assert not (tmp_path / "data" / "series" / "OLD.json").exists()


def test_all_failed_does_not_overwrite(tmp_path):
    cfg = {"market": ["ZZZZZQ"], "screen": {"categories": []}, "custom": [], "benchmarks": [],
           "backtest_years": 1, "backtest_default": {"symbols": ["ZZZZZQ"]}}
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    (tmp_path / "data.json").write_text("previous", encoding="utf-8")
    assert build_main(["--config", str(cfg_path), "--out-dir", str(tmp_path)]) == 1
    assert (tmp_path / "data.json").read_text(encoding="utf-8") == "previous"
    assert not (tmp_path / "data" / "series").exists()


def test_repo_config_is_valid():
    cfg = load_config()
    assert cfg["market"] and cfg["custom"] and cfg["benchmarks"]
    assert set(cfg["screen"]["categories"]) == {"tw_stock", "tw_etf", "us_stock", "us_etf"}
    assert cfg["kline_days"] == 1827  # 約 5 年，前端可切換月／季／年／五年
    bt = cfg["backtest_default"]
    assert len(bt["symbols"]) == len(bt["weights"]) and sum(bt["weights"]) == pytest.approx(1.0)
