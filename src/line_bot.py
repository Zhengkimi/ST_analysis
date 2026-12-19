"""LINE Bot（FastAPI），可部署至 Google Cloud Run。

端點
- POST /callback            LINE Messaging API webhook（驗證 X-Line-Signature）
- POST /cron/daily-report   每日市場快報推播給訂閱者（由 Cloud Scheduler 呼叫，需帶 X-Cron-Token）
                            ?dry_run=true 只回傳快報文字、不推播
- GET  /healthz             健康檢查

環境變數
- LINE_CHANNEL_SECRET、LINE_CHANNEL_ACCESS_TOKEN：LINE Developers Console 取得
- CRON_TOKEN：自訂的長隨機字串，Cloud Scheduler 以 X-Cron-Token 標頭帶入
- SHEET_ID：Google 試算表 ID（記帳、訂閱名單）；認證見 src/core/sheets.py

本機執行：uv run uvicorn src.line_bot:app --reload --port 8080
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
from typing import Any

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from src.core import ledger
from src.core.sheets import SheetStore, Store
from src.line_commands import build_daily_report, handle_text

log = logging.getLogger("line_bot")
logging.getLogger("yfinance").setLevel(logging.CRITICAL)

LINE_API = "https://api.line.me/v2/bot/message"
MAX_TEXT = 5000      # LINE 單則文字上限
MAX_MESSAGES = 5     # 單次 reply / push 最多 5 則

app = FastAPI(title="ST_analysis LINE Bot", version="0.1.0")


# ---------------------------------------------------------------- LINE API

def split_text(text: str, limit: int = MAX_TEXT) -> list[str]:
    """依行切成不超過 limit 字的訊息，最多 MAX_MESSAGES 則；超過時最後一則註明截斷。"""
    chunks, cur = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(line[:limit])
            line = line[limit:]
        candidate = f"{cur}\n{line}" if cur else line
        if len(candidate) > limit:
            chunks.append(cur)
            cur = line
        else:
            cur = candidate
    if cur:
        chunks.append(cur)
    if len(chunks) > MAX_MESSAGES:
        chunks = chunks[:MAX_MESSAGES]
        chunks[-1] = chunks[-1][: limit - 20] + "\n…（內容過長，已截斷）"
    return chunks


class LineClient:
    def __init__(self, access_token: str):
        self._headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}

    def _post(self, path: str, payload: dict[str, Any]) -> None:
        r = httpx.post(f"{LINE_API}/{path}", headers=self._headers, json=payload, timeout=15)
        if r.status_code != 200:
            raise RuntimeError(f"LINE API {path} 回應 {r.status_code}：{r.text[:200]}")

    def reply(self, reply_token: str, text: str) -> None:
        self._post("reply", {"replyToken": reply_token,
                             "messages": [{"type": "text", "text": t} for t in split_text(text)]})

    def push(self, to: str, text: str) -> None:
        self._post("push", {"to": to, "messages": [{"type": "text", "text": t} for t in split_text(text)]})


def get_line_client() -> LineClient | None:
    token = os.getenv("LINE_CHANNEL_ACCESS_TOKEN")
    return LineClient(token) if token else None


_store: SheetStore | None = None


def get_store() -> Store | None:
    """未設定 SHEET_ID 時回傳 None：回測與報價照常，記帳與訂閱會回覆尚未設定。"""
    global _store
    if not os.getenv("SHEET_ID"):
        return None
    if _store is None or _store.spreadsheet_id != os.getenv("SHEET_ID"):
        _store = SheetStore()
    return _store


def verify_signature(body: bytes, signature: str | None, secret: str) -> bool:
    if not signature:
        return False
    digest = hmac.new(secret.encode(), body, hashlib.sha256).digest()
    return hmac.compare_digest(base64.b64encode(digest).decode(), signature)


# ---------------------------------------------------------------- 端點

@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/callback")
async def callback(
    request: Request,
    x_line_signature: str | None = Header(default=None),
    client: LineClient | None = Depends(get_line_client),
    store: Store | None = Depends(get_store),
) -> dict[str, Any]:
    secret = os.getenv("LINE_CHANNEL_SECRET")
    if not secret or client is None:
        raise HTTPException(503, "未設定 LINE_CHANNEL_SECRET 或 LINE_CHANNEL_ACCESS_TOKEN")
    body = await request.body()
    if not verify_signature(body, x_line_signature, secret):
        raise HTTPException(400, "X-Line-Signature 驗證失敗")
    events = json.loads(body).get("events", [])
    handled = 0
    for ev in events:
        if ev.get("type") != "message" or ev.get("message", {}).get("type") != "text" or "replyToken" not in ev:
            continue
        src = ev.get("source", {})
        user = src.get("userId", "")
        target = src.get("groupId") or src.get("roomId") or user
        try:
            reply = await run_in_threadpool(handle_text, ev["message"]["text"], user, target, store)
        except Exception as exc:  # noqa: BLE001 — 回覆真實錯誤，而不是沉默或編造
            log.exception("處理訊息失敗")
            reply = f"⚠ 系統錯誤：{type(exc).__name__}，請稍後再試"
        if reply is None:
            continue
        try:
            await run_in_threadpool(client.reply, ev["replyToken"], reply)
            handled += 1
        except Exception:  # noqa: BLE001
            log.exception("LINE 回覆失敗")
    return {"status": "ok", "handled": handled}


@app.post("/cron/daily-report")
async def daily_report(
    dry_run: bool = False,
    x_cron_token: str | None = Header(default=None),
    client: LineClient | None = Depends(get_line_client),
    store: Store | None = Depends(get_store),
) -> dict[str, Any]:
    expected = os.getenv("CRON_TOKEN")
    if not expected:
        raise HTTPException(503, "未設定 CRON_TOKEN，拒絕執行未驗證的推播")
    if not x_cron_token or not hmac.compare_digest(x_cron_token, expected):
        raise HTTPException(401, "X-Cron-Token 錯誤")

    text, stats = await run_in_threadpool(build_daily_report)
    if stats["ok_count"] == 0:
        # 全部來源失敗：不推播空報告；回 502 讓 Cloud Scheduler 記錄失敗並依設定重試
        raise HTTPException(502, {"error": "所有資料來源皆失敗，未推播", "report": text})
    if dry_run:
        return {"status": "ok", "dry_run": True, "report": text, **stats}
    if store is None or client is None:
        raise HTTPException(503, "未設定 SHEET_ID 或 LINE_CHANNEL_ACCESS_TOKEN，無法推播")
    subs = await run_in_threadpool(ledger.subscribers, store)
    if subs["status"] != "ok":
        if subs["error"] == "沒有訂閱者":
            return {"status": "ok", "sent": 0, "note": "沒有訂閱者", **stats}
        raise HTTPException(502, f"讀取訂閱名單失敗：{subs['error']}")
    sent, failed = 0, []
    for to in subs["data"]["targets"]:
        try:
            await run_in_threadpool(client.push, to, text)
            sent += 1
        except Exception as exc:  # noqa: BLE001
            failed.append({"to": to, "error": str(exc)})
    return {"status": "ok", "sent": sent, "failed": failed, **stats}
