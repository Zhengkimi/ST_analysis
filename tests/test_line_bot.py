"""LINE Bot：指令解析（離線）、webhook 簽章與路由（離線）、真實資料的回測／快報（live）。

LINE API 的送出以紀錄用的 client 取代（不對外發訊息）；行情資料一律真實抓取。
"""

import base64
import hashlib
import hmac
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from src import line_bot
from src.line_commands import handle_text, parse_amount, parse_backtest, parse_shares
from tests.memory_store import MemoryStore

TODAY = date(2026, 12, 19)
SECRET = "test-channel-secret"


# ---------------------------------------------------------------- 指令解析（離線）

def test_parse_backtest_defaults_and_options():
    kw = parse_backtest("0050", TODAY)
    assert kw["symbols"] == ["0050"] and kw["weights"] is None
    assert kw["mode"] == "lump_sum" and kw["initial_capital"] == 1_000_000
    assert (kw["start"], kw["end"]) == ("2021-12-19", "2026-12-19")  # 預設 5 年

    kw = parse_backtest("2330:60 2454:40 定額 1萬 6日 3年 基準 0050", TODAY)
    assert kw["symbols"] == ["2330", "2454"] and kw["weights"] == [0.6, 0.4]
    assert (kw["mode"], kw["contribution"], kw["dca_day"], kw["benchmark"]) == ("dca", 10_000, 6, "0050")
    assert kw["start"] == "2023-12-19"

    kw = parse_backtest("aapl msft 2020~2024 單筆100萬 再平衡 季", TODAY)
    assert kw["symbols"] == ["AAPL", "MSFT"]
    assert (kw["start"], kw["end"]) == ("2020-01-01", "2024-12-31")
    assert (kw["initial_capital"], kw["rebalance"]) == (1_000_000, "quarterly")

    kw = parse_backtest("SPY 2021-03-01~2022-06-30", TODAY)
    assert (kw["start"], kw["end"]) == ("2021-03-01", "2022-06-30")


@pytest.mark.parametrize("args,msg", [
    ("2330:60 2454", "全部填寫或全部省略"),
    ("2330:60 2454:30", "合計需為 100%"),
    ("0050 定額 1萬 再平衡 月", "不支援再平衡"),
    ("0050 6日", "只適用於定期定額"),
    ("0050 再平衡 週", "月／季／年"),
    ("0050 單筆", "後面需要接數值"),
    ("0050 我想看", "無法辨識"),
    ("5年", "至少輸入一個標的"),
])
def test_parse_backtest_rejects_ambiguous_input(args, msg):
    with pytest.raises(ValueError, match=msg):
        parse_backtest(args, TODAY)


def test_amount_and_share_units():
    assert parse_amount("1,000") == 1000 and parse_amount("10萬") == 100_000 and parse_amount("1.5萬") == 15_000
    assert parse_shares("2張") == 2000 and parse_shares("500") == 500
    with pytest.raises(ValueError):
        parse_amount("一萬")


def test_split_text_respects_line_limits():
    text = "\n".join(f"第 {i} 行 " + "字" * 50 for i in range(300))
    chunks = line_bot.split_text(text)
    assert 1 < len(chunks) <= line_bot.MAX_MESSAGES
    assert all(len(c) <= line_bot.MAX_TEXT for c in chunks)
    assert chunks[0].startswith("第 0 行")
    assert line_bot.split_text("短訊息") == ["短訊息"]


def test_non_commands_are_ignored_and_ledger_needs_sheets():
    assert handle_text("大家好", "U1", "G1", None) is None
    assert "SHEET_ID" in handle_text("/記帳 支出 午餐 100", "U1", "U1", None)
    assert "未知指令" in handle_text("/買股票", "U1", "U1", None)
    assert "回測" in handle_text("/說明", "U1", "U1", None)


def test_ledger_commands_with_store():
    s = MemoryStore()
    assert "已記錄：支出 午餐 120" in handle_text("/記帳 支出 午餐 120 便當", "U1", "U1", s)
    assert "已記錄：買 2330 2,000 股" in handle_text("/記帳 買 2330 2張 600", "U1", "U1", s)
    assert "不足以賣出" in handle_text("/記帳 賣 2330 3000 600", "U1", "U1", s)
    summary = handle_text("/記帳 本月", "U1", "U1", s)
    assert "支出 120" in summary and "來源：Google Sheets" in summary
    assert "月份格式" in handle_text("/記帳 月報 2026/11", "U1", "U1", s)
    assert "已刪除最近一筆（交易）" in handle_text("/記帳 刪除", "U1", "U1", s)
    # 群組中訂閱：以群組為推播對象
    assert "已訂閱" in handle_text("/訂閱", "U1", "C-group", s)
    assert s.sheets["訂閱"][1][0] == "C-group"


# ---------------------------------------------------------------- Webhook（離線）

class RecordingClient:
    def __init__(self):
        self.replies, self.pushes = [], []

    def reply(self, token, text):
        self.replies.append((token, text))

    def push(self, to, text):
        self.pushes.append((to, text))


@pytest.fixture()
def bot(monkeypatch):
    monkeypatch.setenv("LINE_CHANNEL_SECRET", SECRET)
    monkeypatch.setenv("CRON_TOKEN", "cron-secret")
    rec, store = RecordingClient(), MemoryStore()
    line_bot.app.dependency_overrides[line_bot.get_line_client] = lambda: rec
    line_bot.app.dependency_overrides[line_bot.get_store] = lambda: store
    yield TestClient(line_bot.app), rec, store
    line_bot.app.dependency_overrides.clear()


def _event(text, user="U-1", group=None):
    src = {"type": "group", "groupId": group, "userId": user} if group else {"type": "user", "userId": user}
    return {"type": "message", "replyToken": f"rt-{text}", "source": src, "message": {"type": "text", "text": text}}


def _post(client, payload, secret=SECRET):
    body = json.dumps(payload, ensure_ascii=False).encode()
    sig = base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()
    return client.post("/callback", content=body, headers={"X-Line-Signature": sig, "Content-Type": "application/json"})


def test_signature_is_required(bot):
    client, rec, _ = bot
    assert _post(client, {"events": [_event("/說明")]}, secret="wrong").status_code == 400
    r = client.post("/callback", content=b'{"events":[]}')
    assert r.status_code == 400
    assert rec.replies == []


def test_webhook_routes_commands(bot):
    client, rec, store = bot
    r = _post(client, {"events": [
        _event("/說明"),
        _event("閒聊不回覆", group="C-1"),
        _event("/記帳 收入 薪水 50000"),
        {"type": "follow", "replyToken": "x", "source": {"userId": "U-1"}},
    ]})
    assert r.status_code == 200 and r.json()["handled"] == 2
    assert [t for t, _ in rec.replies] == ["rt-/說明", "rt-/記帳 收入 薪水 50000"]
    assert store.sheets["收支"][1][1:5] == ["U-1", "收入", "薪水", "50000.0"]
    # LINE 後台「Verify」送來的空事件也要回 200
    assert _post(client, {"events": []}).status_code == 200


def test_cron_requires_token(bot, monkeypatch):
    client, rec, _ = bot
    assert client.post("/cron/daily-report").status_code == 401
    assert client.post("/cron/daily-report", headers={"X-Cron-Token": "nope"}).status_code == 401
    monkeypatch.delenv("CRON_TOKEN")
    assert client.post("/cron/daily-report", headers={"X-Cron-Token": "cron-secret"}).status_code == 503
    assert rec.pushes == []


# ---------------------------------------------------------------- 真實資料（live）

@pytest.mark.live
def test_backtest_command_uses_real_engine(bot):
    client, rec, _ = bot
    _post(client, {"events": [_event("/回測 0050 定額 5000 6日 2023-01-01~2024-12-31")]})
    text = rec.replies[-1][1]
    from src.core import run_backtest

    env = run_backtest(["0050"], None, "2023-01-01", "2024-12-31", mode="dca", contribution=5000, dca_day=6)
    m = env["data"]["portfolio"]["metrics"]
    assert f"區間：{env['data']['period']['actual_start']} ~ {env['data']['period']['actual_end']}" in text
    assert f"累計投入：{m['total_invested']:,.0f}" in text
    assert f"{m['xirr'] * 100:+.2f}%" in text
    assert "還原股價" in text and "來源：Yahoo Finance" in text


@pytest.mark.live
def test_daily_report_push_to_subscribers(bot):
    client, rec, store = bot
    store.append("訂閱", ["C-group", "2026-12-19T08:00:00+08:00"])
    store.append("訂閱", ["U-2", "2026-12-19T08:00:00+08:00"])
    dry = client.post("/cron/daily-report?dry_run=true", headers={"X-Cron-Token": "cron-secret"})
    assert dry.status_code == 200 and rec.pushes == []
    report = dry.json()["report"]
    assert "【大盤】" in report and "來源：" in report and "非投資建議" in report
    r = client.post("/cron/daily-report", headers={"X-Cron-Token": "cron-secret"})
    assert r.status_code == 200 and r.json()["sent"] == 2
    assert [to for to, _ in rec.pushes] == ["C-group", "U-2"]
