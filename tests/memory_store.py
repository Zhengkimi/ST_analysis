"""測試用的帳本儲存：行為與 SheetStore 相同（回傳 envelope、值以字串讀回、列號從 2 起算）。

只用來保存測試中「使用者輸入的記帳紀錄」，不含任何行情資料；行情一律真實抓取。
"""

from src.core.schema import ok, now_iso
from src.core.sheets import SHEETS_NAME, WORKSHEETS


class MemoryStore:
    url = "https://docs.google.com/spreadsheets/d/test-memory-store"

    def __init__(self):
        self.sheets = {name: [list(header)] for name, header in WORKSHEETS.items()}

    def append(self, sheet, row):
        self.sheets[sheet].append(["" if v is None else str(v) for v in row])
        return ok({"sheet": sheet, "row": row}, SHEETS_NAME, self.url, now_iso())

    def records(self, sheet):
        header = WORKSHEETS[sheet]
        rows = [{"_row": i, **dict(zip(header, v))} for i, v in enumerate(self.sheets[sheet][1:], start=2)]
        return ok({"sheet": sheet, "rows": rows}, SHEETS_NAME, self.url, now_iso(), row_count=len(rows))

    def delete_row(self, sheet, row_number):
        del self.sheets[sheet][row_number - 1]
        return ok({"sheet": sheet, "deleted_row": row_number}, SHEETS_NAME, self.url, now_iso())
