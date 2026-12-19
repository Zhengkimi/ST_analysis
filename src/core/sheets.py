"""Google Sheets 讀寫（gspread）。每個操作都回傳統一 envelope，失敗時如實回報，不以本機暫存頂替。

認證採 Google Application Default Credentials：
- Cloud Run：服務帳戶直接掛在服務上，不需要金鑰檔
- 本機：環境變數 GOOGLE_APPLICATION_CREDENTIALS 指向服務帳戶 JSON 金鑰
試算表需「共用」給該服務帳戶的 email（編輯者）。試算表 ID 由環境變數 SHEET_ID 提供。

工作表與欄位（不存在時自動建立並寫入標題列；已存在但標題不符時回報錯誤，不覆寫使用者資料）：
- 收支：時間、使用者、類型、類別、金額、備註
- 交易：時間、使用者、動作、代號、市場、股數、價格、備註
- 訂閱：使用者、加入時間
"""

from __future__ import annotations

import os
import threading
from typing import Any, Protocol

from .schema import fail, now_iso, ok

SHEETS_NAME = "Google Sheets"
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

WORKSHEETS: dict[str, list[str]] = {
    "收支": ["時間", "使用者", "類型", "類別", "金額", "備註"],
    "交易": ["時間", "使用者", "動作", "代號", "市場", "股數", "價格", "備註"],
    "訂閱": ["使用者", "加入時間"],
}


class Store(Protocol):
    """帳本儲存介面：Google Sheets 為正式實作。"""

    url: str

    def append(self, sheet: str, row: list[Any]) -> dict[str, Any]: ...
    def records(self, sheet: str) -> dict[str, Any]: ...
    def delete_row(self, sheet: str, row_number: int) -> dict[str, Any]: ...


def _describe(exc: Exception) -> str:
    name = type(exc).__name__
    msg = str(exc).strip().splitlines()[0] if str(exc).strip() else ""
    return f"{name}: {msg}"[:300] if msg else name


class SheetStore:
    """以 gspread 讀寫單一試算表。連線在第一次使用時才建立。"""

    def __init__(self, spreadsheet_id: str | None = None, credentials: Any = None):
        self.spreadsheet_id = spreadsheet_id or os.getenv("SHEET_ID", "")
        self.url = (f"https://docs.google.com/spreadsheets/d/{self.spreadsheet_id}"
                    if self.spreadsheet_id else "https://docs.google.com/spreadsheets/")
        self._credentials = credentials
        self._book = None
        self._ws: dict[str, Any] = {}
        self._lock = threading.Lock()

    # ---------- 連線 ----------
    def _open(self):
        if self._book is not None:
            return self._book
        if not self.spreadsheet_id:
            raise RuntimeError("未設定 SHEET_ID（試算表 ID）")
        import google.auth
        import gspread

        creds = self._credentials
        if creds is None:
            creds, _ = google.auth.default(scopes=SCOPES)
        self._book = gspread.authorize(creds).open_by_key(self.spreadsheet_id)
        return self._book

    def _worksheet(self, sheet: str):
        if sheet not in WORKSHEETS:
            raise ValueError(f"未知的工作表：{sheet}")
        if sheet in self._ws:
            return self._ws[sheet]
        import gspread

        book = self._open()
        header = WORKSHEETS[sheet]
        try:
            ws = book.worksheet(sheet)
            first = ws.row_values(1)
            if not first:
                ws.update([header], "A1")
            elif first[: len(header)] != header:
                raise RuntimeError(f"工作表「{sheet}」的標題列為 {first}，與預期 {header} 不符；為避免覆寫資料，請手動調整")
        except gspread.exceptions.WorksheetNotFound:
            ws = book.add_worksheet(title=sheet, rows=1000, cols=len(header))
            ws.update([header], "A1")
        self._ws[sheet] = ws
        return ws

    def _fail(self, sheet: str, action: str, exc: Exception) -> dict[str, Any]:
        return fail(f"Google Sheets {action}失敗（工作表「{sheet}」）：{_describe(exc)}", SHEETS_NAME, self.url, sheet=sheet)

    # ---------- 操作 ----------
    def append(self, sheet: str, row: list[Any]) -> dict[str, Any]:
        """新增一列。以 RAW 寫入，使用者輸入的文字不會被當成公式執行。"""
        try:
            with self._lock:
                ws = self._worksheet(sheet)
                ws.append_row(row, value_input_option="RAW", insert_data_option="INSERT_ROWS")
        except Exception as exc:  # noqa: BLE001 — gspread / google-auth / 網路錯誤都要如實回報
            return self._fail(sheet, "寫入", exc)
        return ok({"sheet": sheet, "row": row}, SHEETS_NAME, self.url, now_iso())

    def records(self, sheet: str) -> dict[str, Any]:
        """讀取整張工作表。rows 為 dict 清單，_row 為試算表中的列號（標題列為第 1 列）。"""
        try:
            with self._lock:
                values = self._worksheet(sheet).get_all_values()
        except Exception as exc:  # noqa: BLE001
            return self._fail(sheet, "讀取", exc)
        header = WORKSHEETS[sheet]
        rows = []
        for i, v in enumerate(values[1:], start=2):
            if not any(c.strip() for c in v):
                continue
            rows.append({"_row": i, **{h: (v[j] if j < len(v) else "") for j, h in enumerate(header)}})
        return ok({"sheet": sheet, "rows": rows}, SHEETS_NAME, self.url, now_iso(), row_count=len(rows))

    def delete_row(self, sheet: str, row_number: int) -> dict[str, Any]:
        if row_number < 2:
            return fail("不可刪除標題列", SHEETS_NAME, self.url, sheet=sheet)
        try:
            with self._lock:
                self._worksheet(sheet).delete_rows(row_number)
        except Exception as exc:  # noqa: BLE001
            return self._fail(sheet, "刪除", exc)
        return ok({"sheet": sheet, "deleted_row": row_number}, SHEETS_NAME, self.url, now_iso())
