"""代號解析（離線）。"""

import pytest

from src.core.symbols import resolve


@pytest.mark.parametrize(
    "raw, market, yahoo, mis",
    [
        ("2330", "TW", ("2330.TW", "2330.TWO"), ("tse_2330.tw", "otc_2330.tw")),
        ("2330.TW", "TW", ("2330.TW",), ("tse_2330.tw",)),
        ("6488.TWO", "TW", ("6488.TWO",), ("otc_6488.tw",)),
        ("00632R", "TW", ("00632R.TW", "00632R.TWO"), ("tse_00632R.tw", "otc_00632R.tw")),
        ("TAIEX", "TW", ("^TWII",), ("tse_t00.tw",)),
        ("^TWII", "TW", ("^TWII",), ("tse_t00.tw",)),
        ("TPEX", "TW", (), ("otc_o00.tw",)),
        ("aapl", "US", ("AAPL",), ()),
        ("BRK.B", "US", ("BRK-B",), ()),
        ("^GSPC", "US", ("^GSPC",), ()),
    ],
)
def test_resolve(raw, market, yahoo, mis):
    s = resolve(raw)
    assert s.market == market
    assert s.yahoo == yahoo
    assert s.mis_channels == mis


@pytest.mark.parametrize("bad", ["", "   ", "台積電", "12", "AAPL!!"])
def test_resolve_rejects_garbage(bad):
    with pytest.raises(ValueError):
        resolve(bad)


def test_resolve_rejects_unknown_market():
    with pytest.raises(ValueError):
        resolve("AAPL", market="JP")
