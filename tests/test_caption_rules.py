"""文案檢查的新聞數字換算（離線）。輸入為新聞標題字串，不含任何行情資料。"""

import pytest

from src.social_renderer import _TITLE_MULT, _TITLE_NUM


def _values(title):
    out = []
    for num, *units in _TITLE_NUM.findall(title):
        unit = next((u for u in units if u), "")
        out.append(float(num.replace(",", "")) * _TITLE_MULT.get(unit.lower(), 1))
    return out


@pytest.mark.parametrize("title,expected", [
    ("Taiwan Semiconductor Manufacturing (TSM) Plans $23 Billion Texas Chip Campus", [23e9]),
    ("TSMC Is Footing $288 Billion", [288e9]),
    ("$1.2B deal and 500 million users", [1.2e9, 500e6]),
    ("Shares Rise 40-50%", [40, 50]),
    ("外資買超207億，期貨增加5000萬", [207e8, 5000e4]),
])
def test_title_numbers_are_converted_with_units(title, expected):
    assert _values(title) == pytest.approx(expected)
