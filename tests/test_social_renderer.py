"""社群圖卡：真實資料產圖，並驗證文案防幻覺檢查。"""

import copy
import os
import struct

import pytest

from src import social_renderer as social
from tests.conftest import assert_ok

pytestmark = pytest.mark.live
pytest.importorskip("playwright.sync_api")

CHANNEL = os.getenv("PW_CHANNEL") or None


@pytest.fixture(scope="module")
def card(tmp_path_factory):
    out = tmp_path_factory.mktemp("social")
    env = social.prepare_card("2330", out)
    d = assert_ok(env)
    return d, out


def _png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    assert head[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", head[16:24])


def test_card_data_is_saved_with_provenance(card):
    d, out = card
    assert (out / d["card_id"] / "card.json").exists()
    assert d["quote_source"]["url"].startswith("https://")
    if d["spark"]:
        s = d["spark"]
        assert s["high"] == max(s["closes"]) and s["low"] == min(s["closes"])
        assert s["return_pct"] == pytest.approx((s["closes"][-1] / s["closes"][0] - 1) * 100, abs=1e-3)
    else:
        assert d["spark_error"]
    assert d["news"] or d["news_error"]


def test_render_draft_caption(card):
    d, out = card
    res = social.render_card(d["card_id"], None, out, browser_channel=CHANNEL)
    assert res["status"] == "ok", res
    assert _png_size(res["png"]) == (social.WIDTH, social.HEIGHT)
    caption = (out / d["card_id"] / "caption.txt").read_text(encoding="utf-8")
    assert "資料來源：" in caption and social.DISCLAIMER in caption
    sources = (out / d["card_id"] / "sources.txt").read_text(encoding="utf-8")
    assert d["quote_source"]["url"] in sources
    for n in d["news"]:
        assert n["url"] in sources
    html = (out / d["card_id"] / "card.html").read_text(encoding="utf-8")
    assert "http://" not in html.replace("http://www.w3.org/2000/svg", "") and "https://" not in html, "圖卡不可依賴外部資源"


def test_fabricated_numbers_are_rejected(card):
    d, out = card
    c = social.load_card(d["card_id"], out)
    draft = social.draft_caption(c)
    assert social.verify_caption(draft, c) == []
    q = c["quote"]
    fake_price = f"{q['price'] * 1.1 + 7:,.2f}"
    problems = social.verify_caption(draft + f"盤中一度觸及 {fake_price}。", c)
    assert any(fake_price in p for p in problems)
    problems = social.verify_caption(draft + "外資買超 123456 億元。", c)
    assert any("123456億" in p for p in problems)
    res = social.render_card(d["card_id"], draft + f"盤中一度觸及 {fake_price}。", out, browser_channel=CHANNEL)
    assert res["status"] == "error" and res["problems"]


def test_rounded_real_numbers_are_accepted(card):
    d, out = card
    c = social.load_card(d["card_id"], out)
    q = c["quote"]
    text = (f"{c['name']}（{c['symbol']}）收 {q['price']:,.0f} 元，"
            f"漲跌幅 {abs(q['change_pct']):.1f}%。" + "這是一段用來湊足字數的說明文字，不含任何其他數字。" * 3)
    if c["news"]:
        n = c["news"][0]
        text += "公告指出相關事項。" if n["kind"] == "重大訊息" else f"{n['publisher']} 有相關報導。"
    else:
        text += social.NO_NEWS_PHRASE
    assert social.verify_caption(text, c) == []


def test_rules_for_advice_length_and_missing_news(card):
    d, out = card
    c = social.load_card(d["card_id"], out)
    draft = social.draft_caption(c)
    assert any("目標價" in p for p in social.verify_caption(draft + "目標價看更高。", c))
    assert any("長度" in p for p in social.verify_caption("太短", c))
    no_news = copy.deepcopy(c)
    no_news["news"] = []
    text = draft.split("近 3 日")[0] + "後續觀察法人動向。" * 3
    assert any(social.NO_NEWS_PHRASE in p for p in social.verify_caption(text, no_news))
    assert social.NO_NEWS_PHRASE in social.draft_caption(no_news)


def test_index_without_history_still_renders_with_error(tmp_path):
    """櫃買指數在 Yahoo 沒有歷史資料：圖卡照常產生，走勢區塊標示失敗原因。"""
    env = social.prepare_card("TPEX", tmp_path)
    if env["status"] != "ok":  # MIS 報價失敗時整張卡片失敗，這也是正確行為
        assert env["error"]
        return
    d = env["data"]
    assert d["spark"] is None and d["spark_error"]
    res = social.render_card(d["card_id"], None, tmp_path, browser_channel=CHANNEL)
    assert res["status"] == "ok", res
    html = (tmp_path / d["card_id"] / "card.html").read_text(encoding="utf-8")
    assert "走勢資料取得失敗" in html


def test_card_id_cannot_escape_output_dir(tmp_path):
    res = social.render_card("../../etc/passwd_20260101_000000", None, tmp_path)
    assert res["status"] == "error" and "格式" in res["error"]


def test_caption_must_cite_news(card):
    d, out = card
    c = social.load_card(d["card_id"], out)
    if not c["news"]:
        pytest.skip("本次查無新聞")
    draft = social.draft_caption(c)
    assert social.cites_news(draft, c), "事實草稿也要寫出新聞出處"
    stripped = draft
    for n in c["news"]:
        stripped = stripped.replace(n["publisher"], "某媒體")
    stripped = stripped.replace("公告", "消息")
    assert any("寫明出處" in p for p in social.verify_caption(stripped, c))


@pytest.mark.parametrize("phrase", ["可逢低布局", "建議持有", "跌破就停損", "現在進場", "明年上看更高"])
def test_trading_advice_is_rejected_but_observation_is_allowed(card, phrase):
    d, out = card
    c = social.load_card(d["card_id"], out)
    draft = social.draft_caption(c)
    assert any("投資建議" in p for p in social.verify_caption(draft + phrase + "。", c))
    assert social.verify_caption(draft + "觀察重點：可留意後續公告與成交量變化。", c) == []
