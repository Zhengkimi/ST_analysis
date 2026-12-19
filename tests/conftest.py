from datetime import datetime, timedelta, timezone

REQUIRED_KEYS = {"status", "data", "source_name", "source_url", "fetched_at", "error", "meta"}


def assert_envelope(r: dict) -> None:
    """每個核心函式回傳都必須符合 provenance envelope。"""
    assert set(r) == REQUIRED_KEYS, f"envelope 欄位不符：{set(r)}"
    assert r["status"] in ("ok", "error")
    assert r["source_name"]
    assert r["source_url"].startswith(("http://", "https://"))
    fetched = datetime.fromisoformat(r["fetched_at"])
    assert fetched.tzinfo is not None
    assert abs(datetime.now(timezone.utc) - fetched) < timedelta(minutes=10), "fetched_at 必須是本次抓取時間"


def assert_ok(r: dict) -> dict:
    assert_envelope(r)
    assert r["status"] == "ok", f"預期成功，實際：{r['error']}"
    assert r["data"]
    return r["data"]


def assert_error(r: dict) -> str:
    assert_envelope(r)
    assert r["status"] == "error"
    assert r["data"] is None, "error 不可夾帶資料"
    assert r["error"]
    return r["error"]
