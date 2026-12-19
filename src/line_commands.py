"""LINE Bot 指令解析與回覆文字（不含 LINE API 呼叫，方便離線測試）。

數字一律來自 src/core 的 envelope；來源失敗時回覆失敗原因，不推估。
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from src.core import get_quote, run_backtest
from src.core import ledger
from src.core.dashboard import get_market_overview, load_config
from src.core.screener import US_MIN_PRICE, US_MIN_VOLUME, US_STOCK_MIN_CAP, screen_market
from src.core.sheets import Store

TZ = ZoneInfo("Asia/Taipei")
DISCLAIMER = "本內容僅為資訊整理，非投資建議。"

HELP = """📖 指令說明
【回測】/回測 標的[:權重%] … [選項]
・/回測 0050（預設單筆 100 萬、近 5 年）
・/回測 2330:60 2454:40 3年
・/回測 0050 定額 10000 6日 5年
・/回測 AAPL MSFT 2020~2024 基準 QQQ
・選項：N年｜YYYY-MM-DD~YYYY-MM-DD｜單筆 金額｜定額 金額 [N日]｜再平衡 月/季/年｜基準 代號
【記帳】
・/記帳 支出 午餐 120 [備註]
・/記帳 收入 薪水 50000
・/記帳 買 2330 1000 2100（股數可寫 2張）
・/記帳 賣 2330 500 2200
・/記帳 持倉｜/記帳 本月｜/記帳 月報 2026-11｜/記帳 刪除（刪最近一筆）
【其他】/報價 2330｜/訂閱（每日快報）｜/取消訂閱｜/說明"""


# ---------------------------------------------------------------- 共用格式

def fmt_time(iso: str | None) -> str:
    if not iso:
        return "—"
    return datetime.fromisoformat(iso).astimezone(TZ).strftime("%Y/%m/%d %H:%M")


def fmt_num(x: float | None, nd: int = 2) -> str:
    return "—" if x is None else f"{x:,.{nd}f}"


def fmt_pct(x: float | None, nd: int = 2) -> str:
    return "—" if x is None else f"{x * 100:+.{nd}f}%"


def fmt_upct(x: float | None, nd: int = 2) -> str:
    """不帶正負號的百分比（波動度等）。"""
    return "—" if x is None else f"{x * 100:.{nd}f}%"


def arrow(x: float | None) -> str:
    return "▲" if x and x > 0 else "▼" if x and x < 0 else "－"


def parse_amount(s: str) -> float:
    """1000、1,000、10萬、1.5萬、100萬。"""
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(萬|億)?", s.replace(",", ""))
    if not m:
        raise ValueError(f"無法辨識的金額：{s}")
    return float(m.group(1)) * {None: 1, "萬": 1e4, "億": 1e8}[m.group(2)]


def parse_shares(s: str) -> float:
    """1000、1,000、2張（=2000 股）。"""
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(張|股)?", s.replace(",", ""))
    if not m:
        raise ValueError(f"無法辨識的股數：{s}")
    return float(m.group(1)) * (1000 if m.group(2) == "張" else 1)


def error_text(env: dict[str, Any], prefix: str = "") -> str:
    return f"⚠ {prefix}資料取得失敗：{env['error']}\n來源：{env['source_name']}"


# ---------------------------------------------------------------- /回測

_SYMBOL = re.compile(r"^([A-Za-z0-9.\-^]+)(?::(\d+(?:\.\d+)?)%?)?$")
_RANGE = re.compile(r"^(\d{4}(?:-\d{2}-\d{2})?)[~～](\d{4}(?:-\d{2}-\d{2})?)$")
_REBAL = {"月": "monthly", "每月": "monthly", "季": "quarterly", "每季": "quarterly", "年": "yearly", "每年": "yearly"}


def parse_backtest(args: str, today: date | None = None) -> dict[str, Any]:
    """把 /回測 後面的文字轉成 run_backtest 參數；無法辨識時拋出 ValueError（不猜測）。"""
    today = today or datetime.now(TZ).date()
    tokens = args.split()
    symbols: list[str] = []
    weights: list[float | None] = []
    kw: dict[str, Any] = {"mode": "lump_sum", "initial_capital": 1_000_000.0, "rebalance": "none"}
    start = end = None
    i = 0

    def need(name: str) -> str:
        nonlocal i
        i += 1
        if i >= len(tokens):
            raise ValueError(f"「{name}」後面需要接數值")
        return tokens[i]

    while i < len(tokens):
        t = tokens[i]
        if m := re.fullmatch(r"(單筆|定額)(.*)", t):
            amount = m.group(2) or need(m.group(1))
            if m.group(1) == "單筆":
                kw.update(mode="lump_sum", initial_capital=parse_amount(amount))
            else:
                kw.update(mode="dca", contribution=parse_amount(amount))
        elif m := re.fullmatch(r"(?:每月)?(\d{1,2})日", t):
            kw["dca_day"] = int(m.group(1))
        elif m := re.fullmatch(r"(\d+(?:\.\d+)?)年", t):
            years = float(m.group(1))
            if not 0 < years <= 30:
                raise ValueError("年數需介於 0~30")
            end = today
            start = today - timedelta(days=round(years * 365.25))
        elif m := _RANGE.fullmatch(t):
            a, b = m.groups()
            start = date.fromisoformat(a if len(a) > 4 else f"{a}-01-01")
            end = date.fromisoformat(b if len(b) > 4 else f"{b}-12-31")
        elif t in ("基準", "再平衡"):
            v = need(t)
            if t == "基準":
                kw["benchmark"] = v
            elif v in _REBAL:
                kw["rebalance"] = _REBAL[v]
            else:
                raise ValueError("再平衡只接受 月／季／年")
        elif m := _SYMBOL.fullmatch(t):
            symbols.append(m.group(1).upper())
            weights.append(float(m.group(2)) if m.group(2) else None)
        else:
            raise ValueError(f"無法辨識：「{t}」")
        i += 1

    if not symbols:
        raise ValueError("請至少輸入一個標的，例如：/回測 0050")
    if all(w is None for w in weights):
        kw["weights"] = None
    elif any(w is None for w in weights):
        raise ValueError("權重請全部填寫或全部省略（省略時為等權重）")
    else:
        total = sum(weights)  # type: ignore[arg-type]
        if abs(total - 100) > 0.01:
            raise ValueError(f"權重合計需為 100%，目前為 {total:g}%")
        kw["weights"] = [w / 100 for w in weights]  # type: ignore[operator]
    if kw["mode"] == "dca" and kw["rebalance"] != "none":
        raise ValueError("定期定額每次依權重買入，不支援再平衡")
    if "dca_day" in kw and kw["mode"] != "dca":
        raise ValueError("扣款日只適用於定期定額（例如：定額 10000 6日）")
    if start is None:
        end, start = today, today - timedelta(days=round(5 * 365.25))
    kw.update(symbols=symbols, start=start.isoformat(), end=end.isoformat())
    return kw


def format_backtest(env: dict[str, Any]) -> str:
    if env["status"] != "ok":
        return error_text(env, "回測")
    d = env["data"]
    pm, bm = d["portfolio"]["metrics"], d["benchmark"]["metrics"]
    cur = d["assets"][0]["currency"] or ""
    assets = "、".join(f"{a['symbol']} {a['weight'] * 100:g}%" for a in d["assets"])
    if d["mode"] == "dca":
        how = f"每月 {d['dca_day']} 日定期定額 {fmt_num(d['contribution'], 0)} {cur}"
        ann_label, ann = "年化（XIRR）", "xirr"
    else:
        rb = {"none": "不再平衡", "monthly": "每月再平衡", "quarterly": "每季再平衡", "yearly": "每年再平衡"}[d["rebalance"]]
        how = f"單筆投入 {fmt_num(d['initial_capital'], 0)} {cur}｜{rb}"
        ann_label, ann = "年化（CAGR）", "cagr"
    p = d["period"]
    lines = [
        "📊 回測結果（還原股價 Adjusted Close）",
        f"組合：{assets}",
        f"方式：{how}",
        f"區間：{p['actual_start']} ~ {p['actual_end']}（{p['trading_days']} 個交易日）",
        f"基準：{d['benchmark']['symbol']}（相同現金流）",
        "",
        "　　　　　組合｜基準",
        f"累計投入：{fmt_num(pm['total_invested'], 0)}｜{fmt_num(bm['total_invested'], 0)}",
        f"期末市值：{fmt_num(pm['final_value'], 0)}｜{fmt_num(bm['final_value'], 0)}",
        f"總報酬：{fmt_pct(pm['total_return'])}｜{fmt_pct(bm['total_return'])}",
        f"{ann_label}：{fmt_pct(pm[ann])}｜{fmt_pct(bm[ann])}",
        f"最大回撤：{fmt_pct(pm['max_drawdown'])}｜{fmt_pct(bm['max_drawdown'])}",
        f"年化波動：{fmt_upct(pm['annual_volatility'])}｜{fmt_upct(bm['annual_volatility'])}",
    ]
    if d["warnings"]:
        lines += ["", "⚠ 注意：", *[f"・{w}" for w in d["warnings"]]]
    lines += ["", "未計交易成本與稅負；波動與回撤以時間加權報酬計算。",
              f"來源：Yahoo Finance（抓取 {fmt_time(env['fetched_at'])}）", DISCLAIMER]
    return "\n".join(lines)


def cmd_backtest(args: str) -> str:
    try:
        kw = parse_backtest(args)
    except ValueError as exc:
        return f"⚠ {exc}\n\n輸入 /說明 查看回測指令格式"
    return format_backtest(run_backtest(**kw))


# ---------------------------------------------------------------- /報價

def format_quote(env: dict[str, Any]) -> str:
    if env["status"] != "ok":
        return error_text(env, "報價")
    q = env["data"]
    pct = q["change_pct"]
    lines = [
        f"{q.get('name') or q['symbol']}（{q['symbol']}）",
        f"{fmt_num(q['price'])} {q.get('currency') or ''}".rstrip(),
        f"{arrow(q['change'])} {fmt_num(abs(q['change'])) if q['change'] is not None else '—'}"
        f"（{'+' if pct and pct > 0 else ''}{fmt_num(pct)}%）",
        f"市場時間：{q['as_of']}",
        f"來源：{env['source_name']}（抓取 {fmt_time(env['fetched_at'])}）",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------- /記帳

def _recorded(env: dict[str, Any], what: str) -> str:
    if env["status"] != "ok":
        return f"⚠ 未記錄：{env['error']}"
    return f"✅ 已記錄：{what}\n（{env['source_name']}，{fmt_time(env['fetched_at'])}）"


def format_holdings(env: dict[str, Any]) -> str:
    if env["status"] != "ok":
        return f"⚠ {env['error']}"
    d = env["data"]
    if not d["positions"]:
        return "目前無持股（已全數賣出）"
    lines = ["💼 目前持倉（移動平均成本法）"]
    for p in d["positions"]:
        head = f"{p['symbol']} {p['name'] or ''}".rstrip()
        lines.append(f"\n{head}｜{p['shares']:,.0f} 股｜均價 {fmt_num(p['avg_cost'])} {p['currency']}")
        if p["quote_status"] == "ok":
            lines.append(f"現價 {fmt_num(p['price'])}（{p['as_of']}）市值 {fmt_num(p['market_value'], 0)}")
            lines.append(f"未實現 {arrow(p['unrealized'])} {fmt_num(abs(p['unrealized']), 0)}（{fmt_pct(p['unrealized_pct'])}）")
        else:
            lines.append(f"⚠ 報價取得失敗，未估值：{p['quote_error']}")
    for cur, t in d["totals_priced"].items():
        lines.append(f"\n合計（{cur}，僅含有報價者）：成本 {fmt_num(t['cost'], 0)}｜市值 {fmt_num(t['market_value'], 0)}｜"
                     f"未實現 {arrow(t['unrealized'])} {fmt_num(abs(t['unrealized']), 0)}")
    for cur, r in d["realized"].items():
        lines.append(f"已實現損益（{cur}）：{arrow(r)} {fmt_num(abs(r), 0)}")
    srcs = sorted({p["source_name"] for p in d["positions"] if p["quote_status"] == "ok"})
    lines += ["", "未計手續費與交易稅；原幣計價、未換匯。",
              f"來源：Google Sheets 交易紀錄；報價 {'、'.join(srcs) or '—'}（抓取 {fmt_time(env['fetched_at'])}）"]
    return "\n".join(lines)


def format_cash_summary(env: dict[str, Any]) -> str:
    if env["status"] != "ok":
        return f"⚠ {env['error']}"
    d = env["data"]
    lines = [f"🧾 {d['month']} 收支（{d['count']} 筆）",
             f"收入 {fmt_num(d['income'], 0)}｜支出 {fmt_num(d['expense'], 0)}｜結餘 {fmt_num(d['net'], 0)}"]
    if d["expense_by_category"]:
        lines.append("支出分類：" + "、".join(f"{k} {fmt_num(v, 0)}" for k, v in d["expense_by_category"].items()))
    lines.append(f"來源：Google Sheets（讀取 {fmt_time(env['fetched_at'])}）")
    return "\n".join(lines)


def cmd_ledger(args: str, user: str, store: Store) -> str:
    t = args.split()
    if not t:
        return HELP
    op, rest = t[0], t[1:]
    try:
        if op in ledger.CASH_KINDS:
            if len(rest) < 2:
                raise ValueError(f"格式：/記帳 {op} 類別 金額 [備註]")
            amount = parse_amount(rest[1])
            env = ledger.add_cash(store, user, op, rest[0], amount, " ".join(rest[2:]))
            return _recorded(env, f"{op} {rest[0]} {fmt_num(amount, 0)}")
        if op in ledger.TRADE_SIDES:
            if len(rest) < 3:
                raise ValueError(f"格式：/記帳 {op} 代號 股數 價格 [備註]")
            shares, price = parse_shares(rest[1]), parse_amount(rest[2])
            env = ledger.add_trade(store, user, op, rest[0], shares, price, " ".join(rest[3:]))
            code = env["data"]["row"][3] if env["status"] == "ok" else rest[0]
            return _recorded(env, f"{op} {code} {shares:,.0f} 股 @ {fmt_num(price)}")
        if op == "持倉":
            return format_holdings(ledger.get_holdings(store, user))
        if op in ("本月", "月報", "收支"):
            month = rest[0] if rest else None
            if month and not re.fullmatch(r"\d{4}-\d{2}", month):
                raise ValueError("月份格式為 YYYY-MM，例如 2026-11")
            return format_cash_summary(ledger.cash_summary(store, user, month))
        if op in ("刪除", "撤銷"):
            env = ledger.undo_last(store, user)
            if env["status"] != "ok":
                return f"⚠ 未刪除：{env['error']}"
            r = env["data"]["record"]
            desc = " ".join(str(r.get(k, "")) for k in ("類型", "動作", "類別", "代號", "金額", "股數", "價格") if r.get(k) not in (None, ""))
            return f"🗑 已刪除最近一筆（{env['data']['sheet']}）：{desc}"
    except ValueError as exc:
        return f"⚠ {exc}"
    return f"⚠ 無法辨識的記帳指令：{op}\n\n{HELP}"


# ---------------------------------------------------------------- 每日快報

REPORT_SCREENS = [("tw_stock", "gainers", "台股漲幅"), ("tw_stock", "losers", "台股跌幅"),
                  ("us_stock", "gainers", "美股漲幅"), ("us_stock", "losers", "美股跌幅")]
REPORT_TOP_N = 3


def build_daily_report() -> tuple[str, dict[str, Any]]:
    """回傳（推播文字, 統計）。每一項都來自本次抓取；失敗項目寫明原因。"""
    symbols = load_config()["market"]
    overview = get_market_overview(symbols)
    items = overview["data"]["items"] if overview["status"] == "ok" else []
    screens = {cat: screen_market(cat, REPORT_TOP_N) for cat in dict.fromkeys(c for c, _, _ in REPORT_SCREENS)}

    now = datetime.now(TZ)
    lines = [f"📈 每日市場快報｜{now:%Y/%m/%d %H:%M}（台北時間）", "", "【大盤】"]
    sources: dict[tuple[str, str], None] = {}  # (名稱, 網址)，保留順序、去重
    ok_count = err_count = 0
    for sym, env in zip(symbols, items or [None] * len(symbols)):
        if env is None or env["status"] != "ok":
            err_count += 1
            lines.append(f"{sym}：⚠ 資料取得失敗（{env['error'] if env else overview['error']}）")
            continue
        ok_count += 1
        q = env["data"]
        pct = q["change_pct"]
        lines.append(f"{q.get('name') or sym} {fmt_num(q['price'])} {arrow(q['change'])}"
                     f"{fmt_num(abs(q['change'])) if q['change'] is not None else '—'}"
                     f"（{'+' if pct and pct > 0 else ''}{fmt_num(pct)}%）｜{q['as_of'][:10]}")
        sources[(env["source_name"], env["source_url"])] = None

    for cat, rank, label in REPORT_SCREENS:
        env = screens[cat]
        if env["status"] != "ok":
            err_count += 1
            lines += ["", f"【{label}前 {REPORT_TOP_N}】⚠ 資料取得失敗（{env['error']}）"]
            continue
        ok_count += 1
        d = env["data"]
        lines += ["", f"【{label}前 {REPORT_TOP_N}】{d['trade_date']}"]
        for r in d["rankings"][rank]:
            pct = r["change_pct"]
            lines.append(f"{r['symbol']} {r['name']} {fmt_num(r['close'])} {arrow(pct)}{fmt_num(abs(pct) if pct is not None else None)}%")
        for src in env["meta"].get("sources") or [{"name": env["source_name"], "url": env["source_url"]}]:
            sources[(src["name"], src["url"])] = None
    if screens.get("us_stock", {}).get("status") == "ok":
        lines.append(f"（美股排行僅含市值 ≥ {US_STOCK_MIN_CAP / 1e8:.0f} 億美元、股價 ≥ {US_MIN_PRICE} 美元、"
                     f"成交量 ≥ {US_MIN_VOLUME:,} 股）")

    lines += ["", "來源："] + [f"・{name} {url}" for name, url in sources]
    lines.append(DISCLAIMER)
    return "\n".join(lines), {"ok_count": ok_count, "error_count": err_count}


# ---------------------------------------------------------------- 入口

def handle_text(text: str, user: str, target: str, store: Store | None) -> str | None:
    """回傳要回覆的文字；不是指令時回傳 None（不回覆，避免在群組中洗版）。
    user 為發話者（記帳歸屬），target 為推播對象（群組或個人，訂閱用）。"""
    text = text.strip()
    if not text.startswith("/"):
        return None
    cmd, _, args = text[1:].partition(" ")
    cmd, args = cmd.strip(), args.strip()
    if cmd in ("說明", "help", "幫助"):
        return HELP
    if cmd == "回測":
        return cmd_backtest(args) if args else HELP
    if cmd == "報價":
        return format_quote(get_quote(args.split()[0])) if args else "格式：/報價 代號，例如 /報價 2330"
    if cmd in ("記帳", "訂閱", "取消訂閱"):
        if store is None:
            return "⚠ 記帳與訂閱功能尚未設定 Google Sheets（缺少 SHEET_ID）"
        if cmd == "記帳":
            return cmd_ledger(args, user, store)
        env = ledger.subscribe(store, target) if cmd == "訂閱" else ledger.unsubscribe(store, target)
        if env["status"] != "ok":
            return f"⚠ {env['error']}"
        if cmd == "訂閱":
            return "已在訂閱名單中" if env["data"].get("already") else "✅ 已訂閱每日市場快報"
        return "✅ 已取消訂閱"
    return f"⚠ 未知指令：/{cmd}\n輸入 /說明 查看可用指令"
