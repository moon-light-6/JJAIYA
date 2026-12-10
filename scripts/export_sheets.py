"""완료된 로컬 실행 로그 하나를 미리 보거나 Google Sheets로 보낸다."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from aiworld24.sheets_export import ExportError, aggregate_run, load_config, preview, team_preview, upload_run  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    # 저장된 소감이 Windows 콘솔 코드 페이지에서 표현되지 않아도 미리보기가 중단되지 않게 한다.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description="Export one completed AI World log directory to configured Google Sheets cells.")
    parser.add_argument("run_dir", type=Path, help="Actual completed run directory containing meta.json and truth.jsonl")
    parser.add_argument("--config", type=Path, default=None, help="개인 설정 파일 (기본값: 프로젝트 루트/google_sheets.export.json)")
    parser.add_argument("--dry-run", action="store_true", help="Read local logs only; do not authenticate or call Google")
    args = parser.parse_args()
    config_path = (args.config if args.config is not None else PROJECT_ROOT / "google_sheets.export.json").expanduser().resolve()
    try:
        aggregate = aggregate_run(args.run_dir)
        if args.dry_run:
            config = load_config(config_path)[0] if args.config is not None or config_path.is_file() else None
            output = team_preview(args.run_dir, config) if config and config.get("schema") == "team_v1" else preview(aggregate, config)
            print(json.dumps(output, ensure_ascii=False, indent=2))
            return
        print(json.dumps(upload_run(args.run_dir, config_path), ensure_ascii=False, indent=2))
    except (ExportError, OSError) as exc:
        parser.exit(2, f"error: {exc}\n")


if __name__ == "__main__":
    main()
