"""Envelope 防線測試（離線）：確保無法產出空殼成功或夾帶資料的失敗。"""

import pytest
from pydantic import ValidationError

from src.core.schema import Envelope, fail, now_iso, ok
from tests.conftest import assert_envelope, assert_error

SRC = dict(source_name="unit-test", source_url="https://example.com/")


def test_ok_envelope_has_provenance():
    r = ok({"k": "v"}, **SRC)
    assert_envelope(r)
    assert r["status"] == "ok" and r["error"] is None


@pytest.mark.parametrize("empty", [None, [], {}, ""])
def test_ok_with_empty_data_degrades_to_error(empty):
    msg = assert_error(ok(empty, **SRC))
    assert "空資料" in msg


def test_fail_envelope():
    msg = assert_error(fail("逾時", **SRC))
    assert msg == "逾時"


def test_error_cannot_carry_data():
    with pytest.raises(ValidationError):
        Envelope(status="error", data={"k": "v"}, error="x", fetched_at=now_iso(), **SRC)


def test_error_requires_message():
    with pytest.raises(ValidationError):
        Envelope(status="error", data=None, error=None, fetched_at=now_iso(), **SRC)


def test_source_url_must_be_http():
    with pytest.raises(ValidationError):
        Envelope(status="ok", data={"k": "v"}, source_name="x", source_url="not-a-url", fetched_at=now_iso())


def test_fetched_at_must_have_timezone():
    with pytest.raises(ValidationError):
        Envelope(status="ok", data={"k": "v"}, fetched_at="2026-01-01T00:00:00", **SRC)


def test_no_extra_fields():
    with pytest.raises(ValidationError):
        Envelope(status="ok", data={"k": "v"}, fetched_at=now_iso(), extra="x", **SRC)
