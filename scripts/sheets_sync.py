"""완료된 로컬 실행 로그를 팀 공용 스프레드시트와 동기화한다."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from aiworld24.sheets_export import (  # noqa: E402
    AwaitingRegistration,
    ExportError,
    aggregate_team_run,
    load_config,
    upload_team_run,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _run_dirs(logs_dir: Path, run_id: str | None = None) -> list[Path]:
    if run_id:
        directory = logs_dir / run_id
        if not directory.is_dir():
            raise ExportError(f"실행 로그 폴더를 찾을 수 없습니다: {directory}")
        return [directory]
    if not logs_dir.is_dir():
        return []
    return sorted((path for path in logs_dir.iterdir() if path.is_dir()), key=lambda path: path.name)


def _validate_run(directory: Path) -> str:
    result = aggregate_team_run(directory)
    if directory.name != result.run_id:
        raise ExportError(f"실행 ID가 폴더명과 다릅니다: 폴더 '{directory.name}', 로그 '{result.run_id}'")
    return result.run_id


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description="로컬 SAI_World 실행 로그를 팀 공용 Google 스프레드시트와 동기화합니다.")
    parser.add_argument("action", choices=("reconcile", "push"))
    parser.add_argument("run_id", nargs="?", help="push에 필요한 실행 ID. 폴더명과 meta.json의 ID가 일치해야 합니다.")
    parser.add_argument("--logs-dir", type=Path, default=None, help="로컬 로그 폴더 (기본값: 프로젝트 루트/logs)")
    parser.add_argument("--config", type=Path, default=None, help="개인 설정 파일 (기본값: 프로젝트 루트/google_sheets.export.json)")
    parser.add_argument("--dry-run", action="store_true", help="시트를 읽어 변경 예정 내용을 보여주고 쓰기는 하지 않습니다.")
    parser.add_argument("--yes", action="store_true", help="쓰기 전 확인을 생략합니다.")
    args = parser.parse_args(argv)
    args.logs_dir = (args.logs_dir if args.logs_dir is not None else PROJECT_ROOT / "logs").expanduser().resolve()
    args.config = (args.config if args.config is not None else PROJECT_ROOT / "google_sheets.export.json").expanduser().resolve()
    if args.action == "push" and not args.run_id:
        parser.error("push에는 run_id가 필요합니다.")
    if args.action == "reconcile" and args.run_id:
        parser.error("reconcile에는 run_id를 지정할 수 없습니다.")

    try:
        directories = _run_dirs(args.logs_dir, args.run_id)
        if args.action == "push" and not directories:
            raise ExportError(f"'{args.run_id}'의 로컬 실행 로그 폴더가 없습니다.")
        valid: list[Path] = []
        for directory in directories:
            try:
                _validate_run(directory)
                valid.append(directory)
            except (ExportError, OSError) as exc:
                print(f"[건너뜀] {directory.name}: {exc}")
        if args.action == "push" and not valid:
            raise ExportError(f"'{args.run_id}' 실행 로그가 불완전하거나 실행 ID 검증에 실패했습니다.")
        if args.dry_run:
            config, _ = load_config(args.config)
            if config.get("schema") != "team_v1":
                raise ExportError("sheets_sync에는 schema가 team_v1인 설정 파일이 필요합니다.")
            counts = {"ADD": 0, "UPDATE": 0, "UNCHANGED": 0, "UNREGISTERED": 0, "FAILED": 0}
            for directory in valid:
                print(f"[검사] {directory.name}")
                try:
                    result = upload_team_run(directory, args.config, dry_run=True)
                    counts[result["status"]] += 1
                    action = "UNCHANGED" if result["status"] == "UNCHANGED" else result["status"]
                    print(f"[{action}] {directory.name}: 변경 예정 셀 {len(result['written_cells'])}개 (미기록)")
                    if "attack_rows_added" in result:
                        print(f"[08 공격 로그] 추가 {result['attack_rows_added']}건  갱신 {result['attack_rows_updated']}건  정리 {result['attack_rows_removed']}건")
                    for message in result.get("skipped", []):
                        print(f"[건너뜀] {message}")
                except AwaitingRegistration as exc:
                    counts["UNREGISTERED"] += 1
                    print(f"[미등록] {exc}")
                except Exception as exc:
                    counts["FAILED"] += 1
                    print(f"[실패] {directory.name}: {exc}", file=sys.stderr)
            print("--------------------------------")
            print(f"미리보기: {len(valid)}건  추가: {counts['ADD']}  갱신: {counts['UPDATE']}  변경 없음: {counts['UNCHANGED']}  미등록: {counts['UNREGISTERED']}  실패: {counts['FAILED']}")
            print("Google 스프레드시트에는 기록하지 않았습니다.")
            return 1 if counts["FAILED"] else 0
        if not valid:
            print("동기화할 수 있는 완전한 로컬 로그가 없습니다.")
            return 0
        config, _ = load_config(args.config)
        if config.get("schema") != "team_v1":
            raise ExportError("sheets_sync에는 schema가 team_v1인 설정 파일이 필요합니다.")
        if not args.yes:
            print(f"실행 {len(valid)}건을 설정된 Google 스프레드시트와 동기화할 준비가 되었습니다.")
            answer = input("계속할까요? [y/N] ").strip().lower()
            if answer not in ("y", "yes"):
                print("취소했습니다. Google 스프레드시트는 변경하지 않았습니다.")
                return 0
        counts = {"ADD": 0, "UPDATE": 0, "UNCHANGED": 0, "UNREGISTERED": 0, "FAILED": 0}
        for directory in valid:
            print(f"[검사] {directory.name}")
            try:
                result = upload_team_run(directory, args.config)
                status = result["status"]
                counts[status] += 1
                print(f"[{status}] {directory.name}: 변경한 셀 {len(result['written_cells'])}개")
                if "attack_rows_added" in result:
                    print(f"[08 공격 로그] 추가 {result['attack_rows_added']}건  갱신 {result['attack_rows_updated']}건  정리 {result['attack_rows_removed']}건")
                for message in result.get("skipped", []):
                    print(f"[건너뜀] {message}")
            except AwaitingRegistration as exc:
                counts["UNREGISTERED"] += 1
                print(f"[미등록] {exc}")
            except Exception as exc:
                counts["FAILED"] += 1
                print(f"[실패] {directory.name}: {exc}", file=sys.stderr)
        print("--------------------------------")
        print(f"검사: {len(valid)}건  추가: {counts['ADD']}  갱신: {counts['UPDATE']}  변경 없음: {counts['UNCHANGED']}  미등록: {counts['UNREGISTERED']}  실패: {counts['FAILED']}")
        print("--------------------------------")
        return 1 if counts["FAILED"] else 0
    except (ExportError, OSError) as exc:
        parser.exit(2, f"오류: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
