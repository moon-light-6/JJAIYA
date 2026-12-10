"""sheet_inbox 바로 아래의 완료된 실행 로그를 감시해 내보낸다."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from aiworld24.sheet_inbox import InboxWatcher  # noqa: E402
from aiworld24.sheets_export import ExportError, load_config  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _configured_path(value: str, config_path: Path) -> Path:
    path = Path(os.path.expandvars(value)).expanduser()
    return path if path.is_absolute() else config_path.parent / path


def _local_state_path(config: dict, config_path: Path, watch: dict) -> Path:
    """대상 스프레드시트별 전송 상태를 이 PC에 따로 저장한다."""
    state = watch.get("state_file")
    if isinstance(state, str) and state:
        return _configured_path(state, config_path)
    local_app_data = os.getenv("LOCALAPPDATA")
    root = Path(local_app_data) if local_app_data else config_path.parent / ".sheets_state"
    spreadsheet_id = str(config["spreadsheet_id"])
    return root / "SAI_World" / "sheet_inbox_state" / f"{spreadsheet_id}.json"


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description="완료된 로컬 로그 폴더를 감시해 Google Sheets로 전송합니다.")
    parser.add_argument("--config", type=Path, default=None, help="개인 설정 파일 (기본값: 프로젝트 루트/google_sheets.export.json)")
    parser.add_argument("--inbox", type=Path, default=None, help="감시할 실행 로그 폴더 (기본값: 설정 watch.inbox_dir 또는 sheet_inbox)")
    parser.add_argument("--poll-seconds", type=float, default=None, help="폴더 검사 간격 (기본값: 설정값 또는 5초)")
    parser.add_argument("--stable-seconds", type=float, default=None, help="파일 변경이 없다고 판단할 대기 시간 (기본값: 설정값 또는 10초)")
    parser.add_argument("--once", action="store_true", help="한 번 검사한 뒤 종료합니다.")
    args = parser.parse_args()
    try:
        config_path = (args.config if args.config is not None else PROJECT_ROOT / "google_sheets.export.json").expanduser().resolve()
        config, config_path = load_config(config_path)
        watch = config.get("watch", {})
        if not isinstance(watch, dict):
            raise ExportError("watch must be an object when configured")
        inbox_value = str(args.inbox) if args.inbox is not None else str(watch.get("inbox_dir", "sheet_inbox"))
        inbox = _configured_path(inbox_value, config_path)
        state_path = _local_state_path(config, config_path, watch)
        watcher = InboxWatcher(
            inbox=inbox,
            config_path=config_path,
            poll_seconds=args.poll_seconds if args.poll_seconds is not None else float(watch.get("poll_seconds", 5)),
            stability_seconds=args.stable_seconds if args.stable_seconds is not None else float(watch.get("stability_seconds", 10)),
            state_path=state_path,
            state_scope=str(config["spreadsheet_id"]),
        )
        if args.once:
            watcher.scan_once()
        else:
            watcher.run_forever()
    except (ExportError, OSError, ValueError) as exc:
        parser.exit(2, f"[FAILED] {exc}\n")


if __name__ == "__main__":
    main()
