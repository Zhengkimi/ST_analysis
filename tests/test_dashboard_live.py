"""Dashboard 快照：真實連線產生資料，確認每個子項都保有溯源，失敗項目如實保留。"""

import json

import pytest

from src.build_dashboard import main as build_main
from src.core.dashboard import build_snapshot, load_config, summarize_errors
from src.core.schema import Envelope
from tests.conftest import assert_ok

pytestmark = pytest.mark.live

SMALL = {
    "market": ["TAIEX", "^GSPC"],
    "watchlist": ["2330", "AAPL"],
    "history_days": 60,
    "news_per_stock": 2,
    "portfolios": [{"name": "測試組合", "symbols": ["AAPL", "MSFT"], "years": 1, "rebalance": "monthly"}],
}


def _leaves(d):
    yield from d["market"]
    for s in d["stocks"]:
        yield s["quote"]
        yield s["history"]
        yield s["news"]
    for p in d["portfolios"]:
        yield p["result"]


def test_snapshot_every_leaf_is_valid_envelope():
    snap = build_snapshot(SMALL)
    d = assert_ok(snap)
    leaves = list(_leaves(d))
    assert len(leaves) == 2 + 2 * 3 + 1
    for env in leaves:
        Envelope.model_validate(env)  # 每個子項都必須是合法 envelope
    m = snap["meta"]
    assert m["ok_count"] + m["error_count"] == len(leaves)
    assert m["ok_count"] == sum(e["status"] == "ok" for e in leaves)
    assert len(summarize_errors(snap)) == m["error_count"]


def test_failed_leaf_is_kept_as_error_not_filled():
    cfg = dict(SMALL, watchlist=["9999"])  # 不存在的台股代號
    snap = build_snapshot(cfg)
    d = assert_ok(snap)
    q = d["stocks"][0]["quote"]
    assert q["status"] == "error" and q["data"] is None
    assert any(e["where"] == "stock:9999:quote" for e in summarize_errors(snap))


def test_all_failed_does_not_overwrite(tmp_path):
    cfg = {"market": ["ZZZZZQ"], "watchlist": [], "portfolios": []}
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    out = tmp_path / "data.json"
    out.write_text("previous", encoding="utf-8")
    assert build_main(["--config", str(cfg_path), "--out", str(out)]) == 1
    assert out.read_text(encoding="utf-8") == "previous"


def test_cli_writes_json(tmp_path):
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text(json.dumps(SMALL), encoding="utf-8")
    out = tmp_path / "data.json"
    assert build_main(["--config", str(cfg_path), "--out", str(out)]) == 0
    snap = json.loads(out.read_text(encoding="utf-8"))
    Envelope.model_validate(snap)
    assert snap["data"]["portfolios"][0]["result"]["data"]["price_type"] == "Adjusted Close"


def test_repo_config_is_valid():
    cfg = load_config()
    assert cfg["market"] and cfg["watchlist"] and cfg["portfolios"]
