"""產生 Dashboard 資料：docs/data.json 與 docs/data/series/*.json（GitHub Actions 每日執行）。

用法：uv run python -m src.build_dashboard [--config config/dashboard.json] [--out-dir docs]

全部來源皆失敗時以 exit code 1 結束且「不覆寫」既有資料（舊檔自帶 fetched_at，前端如實顯示其時間）。
部分失敗時照常寫入，失敗項目以 error envelope 保留並列印於 log。
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

from src.core.dashboard import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_OUTPUT_DIR,
    build_snapshot,
    load_config,
    summarize_errors,
    write_snapshot,
)


# yfinance 會為上櫃股先試 .TW 失敗的情況印出 ERROR，實際失敗已由 envelope 回報，這裡關閉以免誤導
logging.getLogger("yfinance").setLevel(logging.CRITICAL)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="產生 Dashboard 資料")
    ap.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    ap.add_argument("--out-dir", default=str(DEFAULT_OUTPUT_DIR))
    args = ap.parse_args(argv)

    t0 = time.time()
    snapshot, files = build_snapshot(load_config(args.config))
    for e in summarize_errors(snapshot):
        print(f"[error] {e['where']}: {e['error']} {('(' + e['source_url'] + ')') if e['source_url'] else ''}")

    if snapshot["status"] != "ok":
        print(f"全部來源失敗，未覆寫 {args.out_dir}", file=sys.stderr)
        return 1

    path = write_snapshot(snapshot, files, args.out_dir)
    m = snapshot["meta"]
    print(f"已寫入 {path} 與 {len(files)} 個標的資料檔｜成功 {m['ok_count']} 項、失敗 {m['error_count']} 項｜"
          f"fetched_at={snapshot['fetched_at']}｜耗時 {time.time() - t0:.0f} 秒")
    return 0


if __name__ == "__main__":
    sys.exit(main())
