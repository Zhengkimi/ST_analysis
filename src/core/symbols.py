"""台美股代號解析：把使用者輸入轉成各資料源需要的查詢代號。

- 台股：2330、2330.TW、6488.TWO、00878、00632R；指數 TAIEX/^TWII/加權指數、TPEX/櫃買指數
- 美股：AAPL、BRK.B（轉為 Yahoo 的 BRK-B）、^GSPC、^IXIC 等
- 未指定 market 時：台股指數別名、.TW/.TWO 結尾或 4~6 碼數字開頭 → TW，其餘 → US
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

Market = Literal["TW", "US"]

_TW_CODE = re.compile(r"^\d{4,6}[A-Z]?$")

# alias -> (MIS 代碼, 交易所, Yahoo 代號或 None, 顯示名稱)
_TW_INDEX: dict[str, tuple[str, str, str | None, str]] = {}
for _aliases, _spec in (
    (("TAIEX", "^TWII", "TWII", "加權指數", "T00"), ("t00", "tse", "^TWII", "加權指數")),
    # Yahoo Finance 沒有櫃買指數歷史資料（^TWOII 查無資料），只能取 MIS 即時報價
    (("TPEX", "^TWOII", "TWOII", "櫃買指數", "O00"), ("o00", "otc", None, "櫃買指數")),
):
    for _a in _aliases:
        _TW_INDEX[_a] = _spec


@dataclass(frozen=True)
class Symbol:
    raw: str
    market: Market
    code: str                    # TW: 2330 / t00；US: AAPL
    is_index: bool
    yahoo: tuple[str, ...]       # Yahoo Finance 候選代號（依序嘗試）
    mis_channels: tuple[str, ...]  # TWSE MIS ex_ch 候選（美股為空）
    display: str


def resolve(symbol: str, market: str | None = None) -> Symbol:
    if not symbol or not symbol.strip():
        raise ValueError("代號不可為空")
    raw = symbol.strip()
    key = raw.upper()
    mkt = market.upper() if market else None
    if mkt not in (None, "TW", "US"):
        raise ValueError(f"market 只接受 TW 或 US，收到：{market!r}")

    if mkt is None:
        if key in _TW_INDEX or raw in _TW_INDEX:
            mkt = "TW"
        elif key.endswith((".TW", ".TWO")) or _TW_CODE.match(key):
            mkt = "TW"
        else:
            mkt = "US"

    if mkt == "TW":
        spec = _TW_INDEX.get(key) or _TW_INDEX.get(raw)
        if spec:
            code, ex, yahoo, name = spec
            return Symbol(
                raw=raw, market="TW", code=code, is_index=True,
                yahoo=(yahoo,) if yahoo else (),
                mis_channels=(f"{ex}_{code}.tw",), display=name,
            )
        if key.endswith(".TWO"):
            code, exs = key[:-4], ("otc",)
        elif key.endswith(".TW"):
            code, exs = key[:-3], ("tse",)
        else:
            code, exs = key, ("tse", "otc")
        if not _TW_CODE.match(code):
            raise ValueError(f"無法辨識的台股代號：{raw!r}")
        suffix = {"tse": ".TW", "otc": ".TWO"}
        return Symbol(
            raw=raw, market="TW", code=code, is_index=False,
            yahoo=tuple(f"{code}{suffix[e]}" for e in exs),
            mis_channels=tuple(f"{e}_{code}.tw" for e in exs),
            display=code,
        )

    # US
    if not re.match(r"^\^?[A-Z0-9.\-=]{1,12}$", key) or not re.search(r"[A-Z]", key):
        raise ValueError(f"無法辨識的美股代號：{raw!r}")
    is_index = key.startswith("^")
    yahoo = key if is_index else key.replace(".", "-")
    return Symbol(
        raw=raw, market="US", code=key, is_index=is_index,
        yahoo=(yahoo,), mis_channels=(), display=key,
    )
