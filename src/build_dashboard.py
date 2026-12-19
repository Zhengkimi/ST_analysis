"""產生 docs/data.json（GitHub Actions 每日執行）。

用法：uv run python -m src.build_dashboard [--config config/dashboard.json] [--out docs/data.json]

全部來源皆失敗時以 exit code 1 結束且「不覆寫」既有 data.json
（舊檔自帶 fetched_at，前端會如實顯示其時間，不會被誤認為最新資料）。
部分失敗時照常寫入，失敗項目以 error envelope 保留並列印於 log。
"""

from __future__ import annotations

import argparse
import sys

from src.core.dashboard import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_OUTPUT_PATH,
    build_snapshot,
    load_config,
    summarize_errors,
    write_snapshot,
)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="產生 Dashboard data.json")
    ap.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    ap.add_argument("--out", default=str(DEFAULT_OUTPUT_PATH))
    args = ap.parse_args(argv)

    snapshot = build_snapshot(load_config(args.config))
    errors = summarize_errors(snapshot)
    for e in errors:
        print(f"[error] {e['where']}: {e['error']} ({e['source_url']})")

    if snapshot["status"] != "ok":
        print(f"全部來源失敗，未覆寫 {args.out}", file=sys.stderr)
        return 1

    path = write_snapshot(snapshot, args.out)
    m = snapshot["meta"]
    print(f"已寫入 {path}｜成功 {m['ok_count']} 項、失敗 {m['error_count']} 項｜fetched_at={snapshot['fetched_at']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
