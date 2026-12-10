"""이 PC의 개인 OAuth 토큰을 최초 한 번 발급한다."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from aiworld24.sheets_export import AuthenticationRequired, ExportError, login_desktop_oauth  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description="이 PC에서 Google Sheets 개인 OAuth 인증을 설정합니다.")
    parser.add_argument("--config", type=Path, default=None, help="개인 설정 파일 (기본값: 프로젝트 루트/google_sheets.export.json)")
    args = parser.parse_args()
    config_path = (args.config if args.config is not None else PROJECT_ROOT / "google_sheets.export.json").expanduser().resolve()
    try:
        token_path = login_desktop_oauth(config_path)
        print(f"[인증] OAuth 로그인을 완료했습니다. 토큰은 이 PC에 저장했습니다: {token_path}")
    except (AuthenticationRequired, ExportError, OSError) as exc:
        parser.exit(2, f"[인증 실패] {exc}\n")


if __name__ == "__main__":
    main()
