"""IG / Threads 圖卡（1080×1350 PNG）與附來源的短評文案。

流程（兩段式，確保文案與圖卡用的是同一份資料）：
1. prepare_card(symbol)：抓報價、近 3 個月收盤價、近期新聞，存成 output/social/<card_id>/card.json
2. render_card(card_id, caption)：檢查文案 → 以 Playwright 渲染 templates/ig_card.html → card.png ＋ caption.txt

文案由 social-editor 子代理撰寫（約 100 字）；未提供時使用 draft_caption() 產生「只陳述事實」的草稿。
verify_caption() 是防幻覺閘門：
- 文案中每個數字都必須能對應到本次抓取的資料（報價、區間統計、日期、新聞標題與摘要中的數字）
- 查無新聞時，文案必須寫明「無明確新聞原因」
- 有新聞時須至少引用一則（寫出媒體名稱，官方公告寫「公告」）
- 可提出「客觀建議」（觀察重點、風險提示），但禁止買賣操作建議與價格預測用語；長度約 100 字（80～160 字）
來源清單由程式依實際資料自動附在文案後，不由撰稿者手寫。

CLI：uv run python -m src.social_renderer 2330 [--caption "…" | --caption-file 檔案]
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from src.core import get_history, get_quote, get_stock_news
from src.core.schema import aggregate, fail
from src.core.symbols import resolve

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_DIR = PROJECT_ROOT / "templates"
OUTPUT_DIR = PROJECT_ROOT / "output" / "social"
TZ = ZoneInfo("Asia/Taipei")
WIDTH, HEIGHT = 1080, 1350
SPARK_MONTHS = 3
NEWS_DAYS = 3
NEWS_LIMIT = 3
CAPTION_MIN, CAPTION_MAX = 80, 160
NO_NEWS_PHRASE = "無明確新聞原因"
DISCLAIMER = "本內容僅為資訊整理，非投資建議。"
# 「客觀建議」只限觀察重點與風險提示；以下為買賣操作建議、價格預測或誇大用語，一律不得出現在文案中。
# （在台灣對特定個股公開提供買賣建議，可能涉及證券投資顧問的執照規範）
BANNED = ["建議買", "建議賣", "建議加碼", "建議減碼", "建議持有", "可以買", "值得買", "應該買", "該買", "該賣",
          "買進訊號", "賣出訊號", "買點", "賣點", "進場", "出場", "上車", "下車", "抄底", "逢低買", "逢低布局",
          "逢高賣", "逢高減碼", "停損", "停利", "目標價", "上看", "必漲", "必跌", "穩賺", "保證獲利", "飆股", "明牌",
          "梭哈", "all in"]
RENDERER_NAME = "st-analysis social renderer"


# ---------------------------------------------------------------- 準備資料

def _unit(card: dict[str, Any]) -> str:
    if card["is_index"]:
        return "點"
    return {"TWD": "元", "USD": "美元"}.get(card.get("currency") or "", card.get("currency") or "")


def prepare_card(symbol: str, out_dir: Path = OUTPUT_DIR, news_days: int = NEWS_DAYS) -> dict[str, Any]:
    """抓取圖卡所需資料並存檔。報價失敗時整張圖卡失敗；走勢或新聞失敗時照常產生，圖卡上標示失敗。"""
    try:
        sym = resolve(symbol)
    except ValueError as exc:
        return fail(str(exc), RENDERER_NAME, "https://finance.yahoo.com/", symbol=symbol)

    quote = get_quote(symbol)
    if quote["status"] != "ok":
        return quote
    q = quote["data"]
    today = datetime.now(TZ).date()
    hist = get_history(symbol, start=(today - timedelta(days=SPARK_MONTHS * 31)).isoformat(), end=today.isoformat())
    news = get_stock_news(symbol, limit=NEWS_LIMIT, days=news_days,
                          name=q.get("name") if sym.market == "TW" and not sym.is_index else None)

    spark = None
    if hist["status"] == "ok":
        rows = [r for r in hist["data"]["rows"] if r["close"] is not None]
        closes = [r["close"] for r in rows]
        hi, lo = max(closes), min(closes)
        spark = {
            "dates": [r["date"] for r in rows],
            "closes": closes,
            "high": hi, "high_date": rows[closes.index(hi)]["date"],
            "low": lo, "low_date": rows[closes.index(lo)]["date"],
            "first": closes[0], "last": closes[-1],
            "return_pct": round((closes[-1] / closes[0] - 1) * 100, 4),
            "source_name": hist["source_name"], "source_url": hist["source_url"], "fetched_at": hist["fetched_at"],
        }

    now = datetime.now(TZ)
    card_id = f"{re.sub(r'[^A-Za-z0-9]', '', sym.code) or 'card'}_{now:%Y%m%d_%H%M%S}"
    card = {
        "card_id": card_id,
        "symbol": q["symbol"],
        "name": q.get("name") or q["symbol"],
        "market": sym.market,
        "is_index": sym.is_index,
        "currency": q.get("currency"),
        "quote": {k: q.get(k) for k in ("price", "prev_close", "change", "change_pct", "open", "high", "low", "volume", "as_of")},
        "quote_source": {"name": quote["source_name"], "url": quote["source_url"], "fetched_at": quote["fetched_at"]},
        "spark": spark,
        "spark_error": None if spark else hist["error"],
        "spark_months": SPARK_MONTHS,
        "news": news["data"]["items"] if news["status"] == "ok" else [],
        "news_error": None if news["status"] == "ok" else news["error"],
        "news_source": {"name": news["source_name"], "url": news["source_url"], "fetched_at": news["fetched_at"]},
        "news_days": news_days,
        "created_at": now.isoformat(timespec="seconds"),
    }
    folder = Path(out_dir) / card_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "card.json").write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
    env = aggregate("社群圖卡資料", card, [quote, hist, news])
    env["meta"]["card_path"] = str(folder / "card.json")
    return env


def load_card(card_id: str, out_dir: Path = OUTPUT_DIR) -> dict[str, Any]:
    if not re.fullmatch(r"[A-Za-z0-9]+_\d{8}_\d{6}", card_id):
        raise ValueError(f"card_id 格式不正確：{card_id}")
    path = Path(out_dir) / card_id / "card.json"
    if not path.exists():
        raise FileNotFoundError(f"找不到圖卡資料：{path}（請先執行 prepare_card）")
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 文案

_NUM = re.compile(r"(?<![A-Za-z])(\d[\d,]*(?:\.\d+)?)\s*(萬|億|兆)?")
_MULT = {None: 1, "萬": 1e4, "億": 1e8, "兆": 1e12}
# 新聞標題（含英文）的數字：$23 Billion、$1.2B、500 million 也要換算，文案才能寫成「230 億美元」
_TITLE_NUM = re.compile(r"(?<![A-Za-z])(\d[\d,]*(?:\.\d+)?)(?:\s*(萬|億|兆|trillion|billion|million|bn|mn)\b|(B|M|T)\b|\s*(萬|億|兆))?",
                        re.IGNORECASE)
_TITLE_MULT = {"萬": 1e4, "億": 1e8, "兆": 1e12, "trillion": 1e12, "billion": 1e9, "million": 1e6, "bn": 1e9, "mn": 1e6,
               "b": 1e9, "m": 1e6, "t": 1e12}


def _date_tokens(iso: str | None) -> set[str]:
    if not iso:
        return set()
    d = date.fromisoformat(iso[:10])
    return {str(d.year), str(d.month), f"{d.month:02d}", str(d.day), f"{d.day:02d}", str(d.year - 1911)}


def _allowed(card: dict[str, Any]) -> tuple[list[float], set[str]]:
    """可在文案中出現的數值（可四捨五入）與字面字串（代號、日期）。"""
    q = card["quote"]
    values = [abs(v) for v in (q["price"], q["prev_close"], q["change"], q["change_pct"], q["open"], q["high"], q["low"], q["volume"])
              if v is not None]
    tokens = {card["symbol"], str(card["news_days"]), str(card["spark_months"])} | _date_tokens(q["as_of"])
    tokens |= set(re.findall(r"\d+", card["symbol"]))
    s = card.get("spark")
    if s:
        values += [s["high"], s["low"], s["first"], s["last"], abs(s["return_pct"])]
        for k in ("high_date", "low_date"):
            tokens |= _date_tokens(s[k])
        tokens |= _date_tokens(s["dates"][0]) | _date_tokens(s["dates"][-1])
    for n in card["news"]:
        for num, *units in _TITLE_NUM.findall(f"{n['title']} {n.get('summary') or ''}"):  # 標題與摘要
            unit = next((u for u in units if u), "")
            tokens.add(num)
            values.append(float(num.replace(",", "")) * _TITLE_MULT.get(unit.lower(), 1))
        published = datetime.fromisoformat(n["published_at"]).astimezone(TZ).date().isoformat()
        tokens |= _date_tokens(published)
    return values, tokens


def _matches(num: str, unit: str | None, values: list[float]) -> bool:
    x = float(num.replace(",", ""))
    decimals = len(num.split(".")[1]) if "." in num else 0
    m = _MULT[unit or None]
    tol = 0.5 * 10 ** -decimals * m + 1e-9  # 文案數字必須是某個真實數值的四捨五入
    return any(abs(x * m - v) <= tol for v in values)


def caption_length(caption: str) -> int:
    return len(re.sub(r"\s", "", caption))


def cites_news(caption: str, card: dict[str, Any]) -> bool:
    """文案是否引用了至少一則本次新聞（寫出媒體名稱；官方重大訊息寫「公告」即可）。"""
    low = caption.lower()
    for n in card["news"]:
        if n.get("kind") == "重大訊息" and ("公告" in caption or "重大訊息" in caption):
            return True
        pub = (n.get("publisher") or "").strip()
        if pub and (pub.lower() in low or pub.lower().removesuffix(" video") in low):
            return True
    return False


def verify_caption(caption: str, card: dict[str, Any]) -> list[str]:
    """回傳問題清單；空清單代表通過。"""
    problems = []
    n = caption_length(caption)
    if not CAPTION_MIN <= n <= CAPTION_MAX:
        problems.append(f"長度 {n} 字，需介於 {CAPTION_MIN}～{CAPTION_MAX} 字（約 100 字）")
    for w in BANNED:
        if w.lower() in caption.lower():
            problems.append(f"含投資建議或誇大用語「{w}」")
    if not card["news"] and NO_NEWS_PHRASE not in caption:
        problems.append(f"本次查無相關新聞，文案必須寫明「{NO_NEWS_PHRASE}」，不可自行推測原因")
    if card["news"] and not cites_news(caption, card):
        names = "、".join(dict.fromkeys(n["publisher"] for n in card["news"] if n.get("publisher")))
        problems.append(f"文案須結合新聞並寫明出處：至少提到一則新聞的媒體名稱（{names}），官方公告可寫「公告」")
    values, tokens = _allowed(card)
    bad = [f"{num}{unit}" for num, unit in _NUM.findall(caption)
           if num not in tokens and not _matches(num, unit or None, values)]
    if bad:
        problems.append(f"以下數字無法對應到本次抓取的資料：{'、'.join(dict.fromkeys(bad))}")
    return problems


def _fmt(x: float, nd: int = 2) -> str:
    return f"{x:,.{nd}f}"


def draft_caption(card: dict[str, Any]) -> str:
    """只陳述事實的草稿（不推論原因、不含觀察重點）；結合新聞的客觀建議由 social-editor 撰寫。"""
    q, unit = card["quote"], _unit(card)
    d = date.fromisoformat(q["as_of"][:10])
    move = "上漲" if (q["change"] or 0) > 0 else "下跌" if (q["change"] or 0) < 0 else "平盤"
    head = f"{card['name']}（{card['symbol']}）{d.month}/{d.day} 收 {_fmt(q['price'])} {unit}"
    if q["change"] is not None and q["change"] != 0:
        head += f"，{move} {_fmt(abs(q['change']))} {unit}（{_fmt(abs(q['change_pct']))}%）"
    parts = [head + "。"]
    s = card.get("spark")
    if s:
        trend = "漲" if s["return_pct"] > 0 else "跌"
        parts.append(f"近 {card['spark_months']} 個月累計{trend} {_fmt(abs(s['return_pct']))}%，"
                     f"區間高點 {_fmt(s['high'])}、低點 {_fmt(s['low'])} {unit}。")
    if card["news"]:
        first = card["news"][0]
        src = "公告" if first.get("kind") == "重大訊息" else first["publisher"]
        more = f"等 {len(card['news'])} 則" if len(card["news"]) > 1 else ""
        parts.append(f"近 {card['news_days']} 日有 {src}{more}相關新聞或公告，標題見下方。")
    else:
        parts.append(f"近 {card['news_days']} 日{NO_NEWS_PHRASE}。")
    text = "".join(parts)
    extras = []  # 字數不足時依序補上當日行情（皆為本次報價）
    if q.get("high") is not None and q.get("low") is not None:
        extras.append(f"當日最高 {_fmt(q['high'])}、最低 {_fmt(q['low'])}。")
    if q.get("open") is not None:
        extras.append(f"開盤 {_fmt(q['open'])}。")
    if q.get("prev_close") is not None:
        extras.append(f"前一交易日收 {_fmt(q['prev_close'])}。")
    for e in extras:
        if caption_length(text) >= CAPTION_MIN:
            break
        text += e
    return text


def sources_block(card: dict[str, Any]) -> str:
    """依實際資料產生的來源清單（附在文案後）。"""
    qs = card["quote_source"]
    lines = ["資料來源：", f"・報價：{qs['name']}（市場時間 {card['quote']['as_of']}）"]
    if card.get("spark"):
        lines.append(f"・走勢：{card['spark']['source_name']}（近 {card['spark_months']} 個月收盤價）")
    else:
        lines.append(f"・走勢：取得失敗（{card['spark_error']}）")
    if card["news"]:
        for n in card["news"]:
            label = "公告" if n.get("kind") == "重大訊息" else "新聞"
            lines.append(f"・{label}：{n['publisher']}〈{n['title']}〉")
    else:  # 寫出實際原因：查無結果與「沒有可用來源」不同
        lines.append(f"・新聞：{card['news_error']}")
    tags = [f"#{card['symbol']}"] + ([f"#{card['name'].replace(' ', '')}"] if card["market"] == "TW" and card["name"] != card["symbol"] else [])
    tags.append("#台股" if card["market"] == "TW" else "#美股")
    lines += [" ".join(tags), DISCLAIMER]
    return "\n".join(lines)


def sources_links(card: dict[str, Any]) -> str:
    """完整來源網址（IG 文案不支援連結，另存一份供查核與 Threads 使用）。"""
    lines = [f"報價：{card['quote_source']['name']} {card['quote_source']['url']}（抓取 {card['quote_source']['fetched_at']}）"]
    if card.get("spark"):
        lines.append(f"走勢：{card['spark']['source_name']} {card['spark']['source_url']}（抓取 {card['spark']['fetched_at']}）")
    for n in card["news"]:
        lines.append(f"新聞：{n['publisher']}〈{n['title']}〉{n['url']}（發佈 {n['published_at']}）")
    if not card["news"]:
        lines.append(f"新聞：{card['news_error']}（{card['news_source']['name']} {card['news_source']['url']}）")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- 迷你走勢圖（SVG）

def sparkline_svg(spark: dict[str, Any], width: int = 856, height: int = 250) -> Markup:
    """單一序列，不需圖例；標出最新收盤與首末日期（高低點數值另列於圖下）。所有文字皆經 HTML 跳脫。"""
    closes = spark["closes"]
    left, right, top, bottom = 8, 140, 16, 44
    pw, ph = width - left - right, height - top - bottom
    lo, hi = min(closes), max(closes)
    span = (hi - lo) or 1.0
    n = len(closes)
    xs = [left + pw * i / max(n - 1, 1) for i in range(n)]
    ys = [top + ph * (1 - (c - lo) / span) for c in closes]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys))
    area = f"M{xs[0]:.1f},{top + ph:.1f} L" + " L".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys)) + f" L{xs[-1]:.1f},{top + ph:.1f} Z"
    hi_i, lo_i = closes.index(hi), closes.index(lo)
    e = html.escape

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img">',
        '<defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="var(--series)" stop-opacity="0.22"/>'
        '<stop offset="1" stop-color="var(--series)" stop-opacity="0"/></linearGradient></defs>',
        f'<line x1="{left}" y1="{top + ph}" x2="{left + pw}" y2="{top + ph}" class="axis"/>',
        f'<path d="{area}" fill="url(#g)"/>',
        f'<polyline points="{line}" fill="none" stroke="var(--series)" stroke-width="6" stroke-linejoin="round" stroke-linecap="round"/>',
        f'<circle cx="{xs[hi_i]:.1f}" cy="{ys[hi_i]:.1f}" r="7" fill="var(--surface)" stroke="var(--series)" stroke-width="4"/>',
        f'<circle cx="{xs[lo_i]:.1f}" cy="{ys[lo_i]:.1f}" r="7" fill="var(--surface)" stroke="var(--series)" stroke-width="4"/>',
        f'<circle cx="{xs[-1]:.1f}" cy="{ys[-1]:.1f}" r="12" fill="var(--series)" stroke="var(--surface)" stroke-width="5"/>',
        f'<text x="{xs[-1] + 24:.1f}" y="{ys[-1] + 11:.1f}" class="last">{e(_fmt(closes[-1]))}</text>',
        f'<text x="{left}" y="{height - 8}" class="lbl">{e(spark["dates"][0])}</text>',
        f'<text x="{left + pw}" y="{height - 8}" text-anchor="end" class="lbl">{e(spark["dates"][-1])}</text>',
        "</svg>",
    ]
    return Markup("".join(parts))


# ---------------------------------------------------------------- 渲染

def render_html(card: dict[str, Any], caption: str) -> str:
    env = Environment(loader=FileSystemLoader(TEMPLATE_DIR), autoescape=select_autoescape(["html"]))
    q = card["quote"]
    chg = q["change"] or 0
    asof = q["as_of"]
    asof_label = (datetime.fromisoformat(asof).astimezone(TZ).strftime("%Y/%m/%d %H:%M") if "T" in asof
                  else date.fromisoformat(asof).strftime("%Y/%m/%d"))
    ctx = {
        "card": card,
        "caption": caption,
        "unit": _unit(card),
        "price": _fmt(q["price"]),
        "direction": "up" if chg > 0 else "down" if chg < 0 else "flat",
        "arrow": "▲" if chg > 0 else "▼" if chg < 0 else "－",
        "change": _fmt(abs(q["change"])) if q["change"] is not None else "—",
        "change_pct": f"{'+' if chg > 0 else '-' if chg < 0 else ''}{_fmt(abs(q['change_pct']))}%" if q["change_pct"] is not None else "—",
        "asof_label": asof_label,
        "market_label": ("指數" if card["is_index"] else "台股" if card["market"] == "TW" else "美股"),
        "spark_svg": sparkline_svg(card["spark"]) if card.get("spark") else None,
        "spark_high": _fmt(card["spark"]["high"]) if card.get("spark") else None,
        "spark_low": _fmt(card["spark"]["low"]) if card.get("spark") else None,
        "spark_return": (f"{'+' if card['spark']['return_pct'] > 0 else ''}{_fmt(card['spark']['return_pct'])}%" if card.get("spark") else None),
        "news": card["news"][:2],
        "fetched_label": datetime.fromisoformat(card["quote_source"]["fetched_at"]).astimezone(TZ).strftime("%Y/%m/%d %H:%M"),
        "disclaimer": DISCLAIMER,
        "width": WIDTH, "height": HEIGHT,
    }
    return env.get_template("ig_card.html").render(**ctx)


def render_card(card_id: str, caption: str | None = None, out_dir: Path = OUTPUT_DIR,
                browser_channel: str | None = None) -> dict[str, Any]:
    """檢查文案並輸出 card.png 與 caption.txt。文案未通過檢查時不產圖。"""
    try:
        card = load_card(card_id, out_dir)
    except (ValueError, FileNotFoundError) as exc:
        return {"status": "error", "error": str(exc)}
    caption = (caption or draft_caption(card)).strip()
    problems = verify_caption(caption, card)
    if problems:
        return {"status": "error", "error": "文案未通過檢查，未產生圖卡", "problems": problems, "caption": caption}

    from playwright.sync_api import sync_playwright

    folder = Path(out_dir) / card_id
    page_html = render_html(card, caption)
    (folder / "card.html").write_text(page_html, encoding="utf-8")
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=browser_channel)
        try:
            page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
            page.set_content(page_html, wait_until="load")
            page.evaluate("document.fonts.ready")
            # 卡片內容超出可視範圍（或被壓縮）時拒絕產圖，避免裁掉來源或免責聲明
            over = page.evaluate("""() => { const c = document.querySelector('.card');
                return [c.scrollHeight - c.clientHeight, c.scrollWidth - c.clientWidth]; }""")
            if over[0] > 1 or over[1] > 1:
                return {"status": "error", "error": f"版面溢出 {over[0]}px，請縮短文案", "caption": caption}
            png = folder / "card.png"
            page.screenshot(path=str(png), clip={"x": 0, "y": 0, "width": WIDTH, "height": HEIGHT})
        finally:
            browser.close()
    full_caption = f"{caption}\n\n{sources_block(card)}"
    (folder / "caption.txt").write_text(full_caption, encoding="utf-8")
    (folder / "sources.txt").write_text(sources_links(card), encoding="utf-8")
    return {"status": "ok", "card_id": card_id, "png": str(png), "caption_path": str(folder / "caption.txt"),
            "sources_path": str(folder / "sources.txt"),
            "caption": full_caption, "caption_length": caption_length(caption)}


# ---------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="產生 IG / Threads 圖卡")
    ap.add_argument("symbol")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--caption")
    g.add_argument("--caption-file")
    ap.add_argument("--out-dir", default=str(OUTPUT_DIR))
    args = ap.parse_args(argv)

    env = prepare_card(args.symbol, Path(args.out_dir))
    if env["status"] != "ok":
        print(f"資料取得失敗：{env['error']}（{env['source_name']}）", file=sys.stderr)
        return 1
    card = env["data"]
    for label, err in (("走勢", card["spark_error"]), ("新聞", card["news_error"])):
        if err:
            print(f"[warn] {label}：{err}")
    caption = Path(args.caption_file).read_text(encoding="utf-8") if args.caption_file else args.caption
    res = render_card(card["card_id"], caption, Path(args.out_dir))
    if res["status"] != "ok":
        print(res["error"], file=sys.stderr)
        for p in res.get("problems", []):
            print(f"  - {p}", file=sys.stderr)
        return 1
    print(f"圖卡：{res['png']}\n文案：{res['caption_path']}\n\n{res['caption']}")
    return 0


if __name__ == "__main__":
    import logging

    logging.getLogger("yfinance").setLevel(logging.CRITICAL)
    sys.exit(main())
