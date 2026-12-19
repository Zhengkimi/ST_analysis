"""防幻覺統一回傳格式（Provenance Envelope）。

src/core 所有公開函式都必須透過 ok() / fail() 回傳 dict，格式固定為：

    {
      "status": "ok" | "error",
      "data": <實際資料> | None,
      "source_name": "資料來源名稱",
      "source_url": "實際查詢的 URL",
      "fetched_at": "ISO 8601（含時區）",
      "error": None | "失敗原因",
      "meta": {...補充說明...}
    }

強制規則（由 Envelope 驗證器執行，違反即拋例外）：
- status="ok" 時 data 不可為空；空資料一律降級為 error，不可回傳空殼。
- status="error" 時必須附 error 訊息，且不得夾帶任何 data（不回傳半套或推估值）。
- source_url 必須是 http(s) URL；fetched_at 必須是含時區的 ISO 8601。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def now_iso() -> str:
    """目前 UTC 時間（ISO 8601，秒精度）。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, (list, tuple, dict, set, str)) and len(value) == 0:
        return True
    return False


class Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "error"]
    data: Any = None
    source_name: str = Field(min_length=1)
    source_url: str
    fetched_at: str
    error: str | None = None
    meta: dict[str, Any] = Field(default_factory=dict)

    @field_validator("source_url")
    @classmethod
    def _check_url(cls, v: str) -> str:
        if not v.startswith(("http://", "https://")):
            raise ValueError(f"source_url 必須是 http(s) URL，收到：{v!r}")
        return v

    @field_validator("fetched_at")
    @classmethod
    def _check_iso(cls, v: str) -> str:
        dt = datetime.fromisoformat(v)
        if dt.tzinfo is None:
            raise ValueError("fetched_at 必須包含時區資訊")
        return v

    @model_validator(mode="after")
    def _check_consistency(self) -> "Envelope":
        if self.status == "ok":
            if _is_empty(self.data):
                raise ValueError("status='ok' 但 data 為空：無資料必須回報 error")
            if self.error is not None:
                raise ValueError("status='ok' 不可同時帶 error")
        else:
            if not self.error:
                raise ValueError("status='error' 必須附上 error 訊息")
            if self.data is not None:
                raise ValueError("status='error' 不可夾帶 data（禁止回傳推估或半套資料）")
        return self


class SourceError(Exception):
    """核心模組內部使用：外部來源失敗時拋出，由公開函式轉成 error envelope。"""

    def __init__(self, message: str, source_name: str, source_url: str):
        super().__init__(message)
        self.message = message
        self.source_name = source_name
        self.source_url = source_url


def ok(
    data: Any,
    source_name: str,
    source_url: str,
    fetched_at: str | None = None,
    **meta: Any,
) -> dict[str, Any]:
    """成功回傳。若 data 為空，自動降級為 error（零假資料原則的最後防線）。"""
    if _is_empty(data):
        return fail("來源回傳空資料", source_name, source_url, **meta)
    return Envelope(
        status="ok",
        data=data,
        source_name=source_name,
        source_url=source_url,
        fetched_at=fetched_at or now_iso(),
        meta=meta,
    ).model_dump(mode="json")


def fail(
    error: str,
    source_name: str,
    source_url: str,
    **meta: Any,
) -> dict[str, Any]:
    """失敗回傳：如實說明原因，不帶任何資料。"""
    return Envelope(
        status="error",
        data=None,
        source_name=source_name,
        source_url=source_url,
        fetched_at=now_iso(),
        error=error,
        meta=meta,
    ).model_dump(mode="json")


def from_source_error(exc: SourceError, **meta: Any) -> dict[str, Any]:
    return fail(exc.message, exc.source_name, exc.source_url, **meta)


def aggregate(label: str, data: Any, parts: list[dict[str, Any]], **meta: Any) -> dict[str, Any]:
    """多來源彙整：data 內保留每個子 envelope（各自帶溯源），外層列出全部來源。

    - 全部子項失敗 → error（不輸出空殼彙整）。
    - 部分失敗 → ok，但 meta.error_count > 0，失敗項目仍以 error envelope 原樣保留在 data 中。
    """
    if not parts:
        raise ValueError("aggregate 至少需要一個子 envelope")
    oks = [p for p in parts if p["status"] == "ok"]
    sources: list[dict[str, str]] = []
    seen: set[str] = set()
    for p in parts:
        if p["source_url"] not in seen:
            seen.add(p["source_url"])
            sources.append({"name": p["source_name"], "url": p["source_url"]})
    counts = {"ok_count": len(oks), "error_count": len(parts) - len(oks)}
    if not oks:
        return fail(
            f"{label}：全部 {len(parts)} 項資料來源皆失敗",
            f"彙整：{label}", parts[0]["source_url"], sources=sources, **counts, **meta,
        )
    names = "、".join(dict.fromkeys(p["source_name"] for p in oks))
    return ok(
        data,
        f"彙整：{names}",
        oks[0]["source_url"],
        max(p["fetched_at"] for p in parts),
        sources=sources, **counts, **meta,
    )
