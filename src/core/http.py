"""共用 HTTP 存取：統一逾時、User-Agent 與有限次重試。

重試只針對連線錯誤與 5xx；4xx 直接失敗。重試耗盡就拋出例外，
呼叫端必須轉成 error envelope，絕不以舊資料或推估值頂替。
"""

from __future__ import annotations

import os
from typing import Any

import httpx

DEFAULT_TIMEOUT = float(os.getenv("ST_HTTP_TIMEOUT", "15"))
USER_AGENT = "Mozilla/5.0 (compatible; st-analysis/0.1)"


def http_get(
    url: str,
    params: dict[str, Any] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    retries: int = 1,
) -> httpx.Response:
    last_exc: Exception | None = None
    for _ in range(retries + 1):
        try:
            resp = httpx.get(
                url,
                params=params,
                headers={"User-Agent": USER_AGENT},
                timeout=timeout,
                follow_redirects=True,
            )
            resp.raise_for_status()
            return resp
        except httpx.HTTPStatusError as exc:
            last_exc = exc
            if exc.response.status_code < 500:
                break
        except httpx.TransportError as exc:
            last_exc = exc
    assert last_exc is not None
    raise last_exc


def describe_exc(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
