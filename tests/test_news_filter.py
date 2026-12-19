"""非新聞過濾（離線）。案例皆為 2026-12-19 實測出現的標題（當時來源為 Google News RSS，已停用；過濾規則仍套用於 Yahoo 新聞）。"""

import pytest

from src.core.news import classify_non_news


@pytest.mark.parametrize(
    "title, kind",
    [
        ("TWA00 加權指數- 今日大盤籌碼- 股市爆料同學會 - CMoney", "論壇貼文"),
        ("2330 台積電 - 〈台股盤後〉漲逾千點後收斂終場僅漲170點失守3萬9 營建、工業電腦族群走強- 股市爆料同學會 - CMoney", "論壇貼文"),
        ("台積電(2330) 個股概覽 | 個股 - 股市 - CMoney", "資料頁"),
        ("群益臺灣加權正2(00685L)成分股、持股明細總覽 - 口袋證券", "資料頁"),
    ],
)
def test_non_news_is_flagged(title, kind):
    assert classify_non_news(title) == kind


@pytest.mark.parametrize(
    "title",
    [
        "台積電（2330）宣布德州設 2 奈米廠，購地最多 3,300 英畝 - 口袋證券",
        "【即時新聞】台積電(2330)強勢翻紅收2020元，成交值逾722億穩居台股冠軍！ - CMoney投資網誌",
        "盤中速報 - 集中市場加權指數上漲783.94點至36886點，漲幅2.17%｜新聞快訊｜豐雲學堂 - 永豐金證券",
        "焦點股》台積電：跌破2000元大關 半個月市值蒸發8.3兆元 - 自由財經",
    ],
)
def test_real_news_is_kept(title):
    assert classify_non_news(title) is None


def test_forum_domain_is_flagged():
    assert classify_non_news("某標題", "https://www.ptt.cc") == "論壇貼文"
