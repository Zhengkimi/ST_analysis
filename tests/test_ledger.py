"""記帳與持倉：成本計算以手算驗證；持倉估值使用真實報價（live）。"""

import os

import pytest

from src.core import ledger
from src.core.quotes import get_quote
from tests.conftest import assert_envelope, assert_error, assert_ok
from tests.memory_store import MemoryStore

U = "U-test"


def _trade(side, code, qty, price, market="TW"):
    return {"動作": side, "代號": code, "市場": market, "股數": str(qty), "價格": str(price)}


def test_moving_average_cost_matches_hand_calculation():
    trades = [
        _trade("買", "2330", 1000, 600),
        _trade("買", "2330", 1000, 700),   # 均價 650
        _trade("賣", "2330", 500, 800),    # 已實現 (800-650)*500 = 75,000
        _trade("買", "2330", 500, 500),    # 1500 股成本 975,000 → 均價 650；再加 250,000 → 2000 股 1,225,000
        _trade("買", "AAPL", 10, 200, "US"),
        _trade("賣", "AAPL", 10, 150, "US"),  # 全數賣出，已實現 -500
    ]
    pos, realized = ledger.compute_positions(trades)
    assert set(pos) == {"2330"}, "全數賣出的標的不列入持倉"
    p = pos["2330"]
    assert p["shares"] == 2000
    assert p["cost"] == pytest.approx(1_225_000)
    assert p["cost"] / p["shares"] == pytest.approx(612.5)
    assert realized == {"TWD": pytest.approx(75_000), "USD": pytest.approx(-500)}


def test_oversell_is_rejected():
    with pytest.raises(ValueError, match="超過持有"):
        ledger.compute_positions([_trade("買", "2330", 100, 600), _trade("賣", "2330", 200, 600)])


def test_cash_records_and_monthly_summary():
    s = MemoryStore()
    assert_ok(ledger.add_cash(s, U, "支出", "午餐", 120))
    assert_ok(ledger.add_cash(s, U, "支出", "交通", 30, "捷運"))
    assert_ok(ledger.add_cash(s, U, "支出", "午餐", 80))
    assert_ok(ledger.add_cash(s, U, "收入", "薪水", 50000))
    assert_ok(ledger.add_cash(s, "someone-else", "支出", "午餐", 999))  # 不同使用者不可混算
    d = assert_ok(ledger.cash_summary(s, U))
    assert (d["count"], d["income"], d["expense"], d["net"]) == (4, 50000, 230, 49770)
    assert d["expense_by_category"] == {"午餐": 200, "交通": 30}
    assert "沒有收支紀錄" in assert_error(ledger.cash_summary(s, U, "1999-01"))


@pytest.mark.parametrize("args,msg", [
    (("收入", "薪水", 0), "金額"),
    (("轉帳", "薪水", 10), "類型"),
    (("支出", " ", 10), "類別"),
])
def test_invalid_cash_inputs(args, msg):
    assert msg in assert_error(ledger.add_cash(MemoryStore(), U, *args))


def test_trade_validation_and_undo():
    s = MemoryStore()
    assert "指數" in assert_error(ledger.add_trade(s, U, "買", "TAIEX", 1, 1))
    assert "不足以賣出" in assert_error(ledger.add_trade(s, U, "賣", "2330", 1, 1))
    assert_ok(ledger.add_trade(s, U, "買", "2330.TW", 1000, 600))
    assert s.sheets["交易"][1][3:5] == ["2330", "TW"], "代號應正規化"
    assert_ok(ledger.add_trade(s, U, "賣", "2330", 400, 650))
    assert "不足以賣出" in assert_error(ledger.add_trade(s, U, "賣", "2330", 601, 650))
    assert_ok(ledger.add_cash(s, U, "支出", "午餐", 100))
    # 刪除最近一筆：先刪收支，再刪賣出
    assert assert_ok(ledger.undo_last(s, U))["sheet"] == "收支"
    assert assert_ok(ledger.undo_last(s, U))["record"]["動作"] == "賣"
    assert len(s.sheets["交易"]) == 2


def test_undo_refuses_to_create_oversell():
    s = MemoryStore()
    assert_ok(ledger.add_trade(s, U, "買", "2330", 100, 600))
    assert_ok(ledger.add_trade(s, U, "賣", "2330", 100, 650))
    # 手動把買進列移到最後，模擬「最近一筆是買進、但後面依賴它的賣出存在」的情況
    s.sheets["交易"][1][0], s.sheets["交易"][2][0] = s.sheets["交易"][2][0], s.sheets["交易"][1][0]
    assert "不一致" in assert_error(ledger.undo_last(s, U))


def test_subscriptions():
    s = MemoryStore()
    assert "沒有訂閱者" in assert_error(ledger.subscribers(s))
    assert_ok(ledger.subscribe(s, "C-group"))
    assert assert_ok(ledger.subscribe(s, "C-group"))["already"] is True
    assert_ok(ledger.subscribe(s, "U-1"))
    assert assert_ok(ledger.subscribers(s))["targets"] == ["C-group", "U-1"]
    assert_ok(ledger.unsubscribe(s, "C-group"))
    assert assert_ok(ledger.subscribers(s))["targets"] == ["U-1"]
    assert "尚未訂閱" in assert_error(ledger.unsubscribe(s, "C-group"))


@pytest.mark.live
def test_holdings_valued_with_real_quotes():
    s = MemoryStore()
    assert_ok(ledger.add_trade(s, U, "買", "2330", 1000, 600))
    assert_ok(ledger.add_trade(s, U, "買", "AAPL", 10, 150))
    assert_ok(ledger.add_trade(s, U, "買", "9999", 1, 10))  # 不存在的代號：報價失敗，不估值
    env = ledger.get_holdings(s, U)
    d = assert_ok(env)
    pos = {p["symbol"]: p for p in d["positions"]}
    for code in ("2330", "AAPL"):
        p = pos[code]
        if p["quote_status"] != "ok":  # 盤中 MIS 偶爾沒有成交價：必須如實標示而不是估值
            assert p["market_value"] is None and p["quote_error"]
            continue
        q = assert_ok(get_quote(code))
        assert p["price"] == pytest.approx(q["price"], rel=0.02)
        assert p["market_value"] == pytest.approx(p["price"] * p["shares"], abs=0.01)
        assert p["unrealized"] == pytest.approx(p["market_value"] - p["cost"], abs=0.01)
    bad = pos["9999"]
    assert bad["quote_status"] == "error" and bad["market_value"] is None and bad["unrealized"] is None
    assert "9999" in d["unpriced"]
    if pos["2330"]["quote_status"] == "ok":  # 9999 的成本（10 元）不可混入台幣合計
        assert d["totals_priced"]["TWD"]["cost"] == pytest.approx(600_000)
    assert env["meta"]["error_count"] >= 1


def test_sheets_unconfigured_is_error():
    from src.core.sheets import SheetStore

    env = SheetStore(spreadsheet_id="").records("收支")
    assert_envelope(env)
    assert "SHEET_ID" in assert_error(env)


@pytest.mark.live
@pytest.mark.skipif(not os.getenv("SHEET_ID"), reason="未設定 SHEET_ID 與 Google 憑證，略過真實 Google Sheets 測試")
def test_real_google_sheets_roundtrip():
    """寫入一筆測試收支、讀回、刪除；使用唯一的使用者 ID，不影響其他資料。"""
    import uuid

    from src.core.sheets import SheetStore

    store, user = SheetStore(), f"pytest-{uuid.uuid4().hex[:8]}"
    assert_ok(ledger.add_cash(store, user, "支出", "測試", 1))
    rows = [r for r in assert_ok(store.records("收支"))["rows"] if r["使用者"] == user]
    assert len(rows) == 1 and float(rows[0]["金額"]) == 1
    assert_ok(ledger.undo_last(store, user))
    assert not [r for r in assert_ok(store.records("收支"))["rows"] if r["使用者"] == user]
