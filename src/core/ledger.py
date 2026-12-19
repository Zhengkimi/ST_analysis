"""個人財務與持倉記帳（資料存 Google Sheets）。

- 收支：收入／支出、類別、金額
- 交易：買／賣、代號、股數、成交價（使用者自行輸入的成交紀錄）
- 持倉：由交易紀錄以「移動平均成本法」計算股數、平均成本與已實現損益，再以即時報價計算市值與未實現損益。
  報價取得失敗的持股只列出成本，市值與未實現損益標示失敗，不以成本或舊價格代替。

所有金額以各標的原幣計價（台股 TWD、美股 USD），不做匯率換算；未計手續費與交易稅。
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .quotes import get_quote
from .schema import aggregate, fail, ok
from .sheets import SHEETS_NAME, Store
from .symbols import resolve

TZ = ZoneInfo("Asia/Taipei")
CASH_KINDS = ("收入", "支出")
TRADE_SIDES = ("買", "賣")
CURRENCY = {"TW": "TWD", "US": "USD"}


_last_ts: datetime | None = None
_ts_lock = threading.Lock()


def _now() -> str:
    """記錄時間（毫秒）。同一行程內保證嚴格遞增，「刪除最近一筆」才能分辨先後。"""
    global _last_ts
    with _ts_lock:
        n = datetime.now(TZ)
        t = n.replace(microsecond=n.microsecond // 1000 * 1000)
        if _last_ts is not None and t <= _last_ts:
            t = _last_ts + timedelta(milliseconds=1)
        _last_ts = t
    return t.isoformat(timespec="milliseconds")


def _num(s: Any) -> float:
    return float(str(s).replace(",", "").strip())


def _user_rows(store: Store, sheet: str, user: str) -> tuple[list[dict[str, Any]] | None, dict[str, Any]]:
    env = store.records(sheet)
    if env["status"] != "ok":
        return None, env
    return [r for r in env["data"]["rows"] if r["使用者"] == user], env


# ---------------------------------------------------------------- 收支

def add_cash(store: Store, user: str, kind: str, category: str, amount: float, note: str = "") -> dict[str, Any]:
    if kind not in CASH_KINDS:
        return fail(f"類型只接受 {CASH_KINDS}", SHEETS_NAME, store.url)
    if not category.strip():
        return fail("請輸入類別（例如：午餐、薪水）", SHEETS_NAME, store.url)
    if not amount > 0:
        return fail("金額必須大於 0", SHEETS_NAME, store.url)
    row = [_now(), user, kind, category.strip(), float(amount), note.strip()]
    return store.append("收支", row)


def cash_summary(store: Store, user: str, month: str | None = None) -> dict[str, Any]:
    """某月（YYYY-MM，預設本月、台北時間）的收支合計與分類。"""
    month = month or datetime.now(TZ).strftime("%Y-%m")
    rows, env = _user_rows(store, "收支", user)
    if rows is None:
        return env
    rows = [r for r in rows if r["時間"].startswith(month)]
    if not rows:
        return fail(f"{month} 沒有收支紀錄", SHEETS_NAME, store.url, month=month)
    income = expense = 0.0
    by_cat: dict[str, float] = {}
    for r in rows:
        amt = _num(r["金額"])
        if r["類型"] == "收入":
            income += amt
        else:
            expense += amt
            by_cat[r["類別"]] = by_cat.get(r["類別"], 0.0) + amt
    data = {
        "month": month,
        "count": len(rows),
        "income": round(income, 2),
        "expense": round(expense, 2),
        "net": round(income - expense, 2),
        "expense_by_category": dict(sorted(((k, round(v, 2)) for k, v in by_cat.items()), key=lambda kv: -kv[1])),
    }
    return ok(data, SHEETS_NAME, store.url, env["fetched_at"])


# ---------------------------------------------------------------- 交易與持倉

def compute_positions(trades: list[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], dict[str, float]]:
    """移動平均成本法。trades 依時間先後排列，每筆含 動作、代號、市場、股數、價格。
    回傳 ({代號: 持倉}, {幣別: 已實現損益})；賣出超過持有股數時拋出 ValueError。"""
    pos: dict[str, dict[str, Any]] = {}
    realized: dict[str, float] = {}
    for t in trades:
        code, market = t["代號"], t["市場"]
        qty, price = _num(t["股數"]), _num(t["價格"])
        p = pos.setdefault(code, {"symbol": code, "market": market, "currency": CURRENCY[market], "shares": 0.0, "cost": 0.0})
        if t["動作"] == "買":
            p["shares"] += qty
            p["cost"] += qty * price
        else:
            if qty > p["shares"] + 1e-9:
                raise ValueError(f"{code} 賣出 {qty:g} 股超過持有 {p['shares']:g} 股")
            avg = p["cost"] / p["shares"]
            realized[p["currency"]] = realized.get(p["currency"], 0.0) + (price - avg) * qty
            p["shares"] -= qty
            p["cost"] -= avg * qty
            if p["shares"] < 1e-9:
                p["shares"], p["cost"] = 0.0, 0.0
    return {k: v for k, v in pos.items() if v["shares"] > 0}, realized


def add_trade(store: Store, user: str, side: str, symbol: str, shares: float, price: float, note: str = "") -> dict[str, Any]:
    if side not in TRADE_SIDES:
        return fail(f"動作只接受 {TRADE_SIDES}", SHEETS_NAME, store.url)
    try:
        sym = resolve(symbol)
    except ValueError as exc:
        return fail(str(exc), SHEETS_NAME, store.url)
    if sym.is_index:
        return fail(f"{symbol} 是指數，無法交易", SHEETS_NAME, store.url)
    if not shares > 0 or not price > 0:
        return fail("股數與價格都必須大於 0", SHEETS_NAME, store.url)
    if side == "賣":  # 先確認持有股數足夠，避免帳本出現負持倉
        rows, env = _user_rows(store, "交易", user)
        if rows is None:
            return env
        try:
            positions, _ = compute_positions(rows)
        except ValueError as exc:
            return fail(f"既有交易紀錄有誤：{exc}", SHEETS_NAME, store.url)
        held = positions.get(sym.code, {}).get("shares", 0.0)
        if shares > held + 1e-9:
            return fail(f"{sym.code} 目前持有 {held:g} 股，不足以賣出 {shares:g} 股", SHEETS_NAME, store.url)
    row = [_now(), user, side, sym.code, sym.market, float(shares), float(price), note.strip()]
    return store.append("交易", row)


def get_holdings(store: Store, user: str) -> dict[str, Any]:
    """目前持倉＋即時報價估值。每檔報價都是獨立 envelope，失敗者不估值。"""
    rows, env = _user_rows(store, "交易", user)
    if rows is None:
        return env
    if not rows:
        return fail("尚無交易紀錄", SHEETS_NAME, store.url)
    try:
        positions, realized = compute_positions(rows)
    except ValueError as exc:
        return fail(f"交易紀錄有誤：{exc}", SHEETS_NAME, store.url)

    quotes = {code: get_quote(code, p["market"]) for code, p in positions.items()}
    items = []
    totals: dict[str, dict[str, float]] = {}
    for code, p in positions.items():
        q = quotes[code]
        avg = p["cost"] / p["shares"]
        item = {
            "symbol": code, "market": p["market"], "currency": p["currency"],
            "shares": p["shares"], "avg_cost": round(avg, 4), "cost": round(p["cost"], 2),
            "quote_status": q["status"], "quote_error": q["error"],
            "price": None, "as_of": None, "market_value": None, "unrealized": None, "unrealized_pct": None,
            "name": None, "source_name": q["source_name"], "source_url": q["source_url"],
        }
        if q["status"] == "ok":
            price = q["data"]["price"]
            mv = price * p["shares"]
            item.update(price=price, as_of=q["data"]["as_of"], name=q["data"].get("name"),
                        market_value=round(mv, 2), unrealized=round(mv - p["cost"], 2),
                        unrealized_pct=round(mv / p["cost"] - 1, 6))
            t = totals.setdefault(p["currency"], {"cost": 0.0, "market_value": 0.0})
            t["cost"] += p["cost"]
            t["market_value"] += mv
        items.append(item)

    summary = {
        cur: {"cost": round(t["cost"], 2), "market_value": round(t["market_value"], 2),
              "unrealized": round(t["market_value"] - t["cost"], 2)}
        for cur, t in totals.items()
    }
    data = {
        "positions": items,
        "totals_priced": summary,
        "unpriced": [i["symbol"] for i in items if i["quote_status"] != "ok"],
        "realized": {k: round(v, 2) for k, v in realized.items()},
        "trade_count": len(rows),
        "method": "移動平均成本法；未計手續費與交易稅；原幣計價、未換匯",
    }
    if not items:
        return ok({**data, "positions": [], "note": "目前無持股（已全數賣出）"}, SHEETS_NAME, store.url, env["fetched_at"])
    return aggregate("持倉估值", data, [env, *quotes.values()])


# ---------------------------------------------------------------- 撤銷

def undo_last(store: Store, user: str) -> dict[str, Any]:
    """刪除此使用者最近一筆紀錄（收支或交易，以時間判斷）。"""
    latest: tuple[str, str, dict[str, Any]] | None = None
    for sheet in ("收支", "交易"):
        rows, env = _user_rows(store, sheet, user)
        if rows is None:
            return env
        for r in rows:
            if latest is None or r["時間"] >= latest[0]:  # 同時間取較後面的列
                latest = (r["時間"], sheet, r)
    if latest is None:
        return fail("沒有可刪除的紀錄", SHEETS_NAME, store.url)
    _, sheet, row = latest
    if sheet == "交易":  # 刪除買進後，後續賣出可能變成超賣
        rows, _ = _user_rows(store, "交易", user)
        rest = [r for r in rows if r["_row"] != row["_row"]]
        try:
            compute_positions(rest)
        except ValueError as exc:
            return fail(f"刪除後交易紀錄會不一致（{exc}），未刪除", SHEETS_NAME, store.url)
    env = store.delete_row(sheet, row["_row"])
    if env["status"] == "ok":
        env["data"]["record"] = {k: v for k, v in row.items() if k != "_row"}
    return env


# ---------------------------------------------------------------- 訂閱（每日推播名單）

def subscribe(store: Store, target: str) -> dict[str, Any]:
    env = store.records("訂閱")
    if env["status"] != "ok":
        return env
    if any(r["使用者"] == target for r in env["data"]["rows"]):
        return ok({"target": target, "already": True}, SHEETS_NAME, store.url, env["fetched_at"])
    return store.append("訂閱", [target, _now()])


def unsubscribe(store: Store, target: str) -> dict[str, Any]:
    env = store.records("訂閱")
    if env["status"] != "ok":
        return env
    rows = [r for r in env["data"]["rows"] if r["使用者"] == target]
    if not rows:
        return fail("尚未訂閱", SHEETS_NAME, store.url)
    for r in sorted(rows, key=lambda r: -r["_row"]):  # 由下往上刪，列號才不會位移
        res = store.delete_row("訂閱", r["_row"])
        if res["status"] != "ok":
            return res
    return ok({"target": target, "removed": len(rows)}, SHEETS_NAME, store.url, env["fetched_at"])


def subscribers(store: Store) -> dict[str, Any]:
    env = store.records("訂閱")
    if env["status"] != "ok":
        return env
    targets = list(dict.fromkeys(r["使用者"] for r in env["data"]["rows"]))
    if not targets:
        return fail("沒有訂閱者", SHEETS_NAME, store.url)
    return ok({"targets": targets}, SHEETS_NAME, store.url, env["fetched_at"])
