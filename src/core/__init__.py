"""共用核心：所有資料抓取、回測、Google Sheets 讀寫（sheets.py、ledger.py）都集中在這裡。

所有公開函式皆回傳 schema.Envelope 格式的 dict（status / data / source_name / source_url / fetched_at）。
"""

from .backtest import run_backtest
from .history import get_history
from .news import get_stock_news, search_news
from .quotes import get_quote
from .schema import Envelope, fail, ok

__all__ = [
    "Envelope",
    "fail",
    "get_history",
    "get_quote",
    "get_stock_news",
    "ok",
    "run_backtest",
    "search_news",
]
