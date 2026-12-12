"""SQLite 트랜잭션으로 실행 상태·이벤트·중복 실행 잠금을 보관한다."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from .models import OfficeRun, now


class Conflict(ValueError):
    """승인 상태가 다르거나 같은 실행에 다른 작업이 진행 중이다."""


class RunStore:
    """원본 프로젝트와 분리된 로컬 실행 저장소. 외부 DB에 쓰지 않는다."""

    def __init__(self, root: str | Path):
        """저장소를 생성하며 API 키나 LLM 클라이언트는 초기화하지 않는다."""
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "office.sqlite3"
        with self.connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, state TEXT NOT NULL, owner TEXT);
                CREATE TABLE IF NOT EXISTS events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL,
                    created_at TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL);
            """)

    @staticmethod
    def _owner_is_alive(owner: str | None) -> bool:
        """같은 호스트에서 잠금을 보유한 프로세스가 살아 있는지 확인한다."""
        if not owner:
            return False
        try:
            pid = int(owner.split(':', 1)[0])
        except (ValueError, TypeError):
            # 이전 버전의 UUID 잠금은 생존 여부를 확인할 수 없어 자동으로 빼앗지 않는다.
            return True
        if pid <= 0:
            return True
        if os.name == 'nt':
            # Windows의 os.kill(pid, 0)은 생존 확인 용도로 사용하지 않는다.
            # 조회 권한으로만 열고 종료 상태를 확인하며 프로세스에는 신호를 보내지 않는다.
            import ctypes
            from ctypes import wintypes
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel.OpenProcess.restype = wintypes.HANDLE
            kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            kernel.GetExitCodeProcess.restype = wintypes.BOOL
            kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel.CloseHandle.restype = wintypes.BOOL
            handle = kernel.OpenProcess(0x1000, False, pid)
            if not handle:
                return ctypes.get_last_error() not in (87, 1168)
            try:
                code = wintypes.DWORD()
                return not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == 259
            finally:
                kernel.CloseHandle(handle)
        try:
            os.kill(pid, 0)
            return True
        except PermissionError:
            return True
        except (ValueError, TypeError, OSError):
            return False

    @contextmanager
    def connect(self):
        """연결마다 커밋·롤백·종료를 보장한다."""
        conn = sqlite3.connect(self.path, timeout=15)
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def create(self, run: OfficeRun) -> None:
        """실행 ID가 같은 기록은 덮어쓰지 않는다."""
        with self.connect() as conn:
            conn.execute("INSERT INTO runs(id,state) VALUES (?,?)", (run.run_id, run.model_dump_json()))

    def get(self, run_id: str) -> OfficeRun:
        """유효한 ID로 저장된 상태만 읽어 경로 조작을 방지한다."""
        with self.connect() as conn:
            row = conn.execute("SELECT state FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise KeyError("실행을 찾을 수 없습니다.")
        return OfficeRun.model_validate_json(row[0])

    def list_runs(self) -> list[dict]:
        """로컬 관찰 화면에서 최근 실행을 다시 열 수 있게 목록을 제공한다."""
        with self.connect() as conn:
            rows = conn.execute("SELECT state FROM runs ORDER BY rowid DESC LIMIT 100").fetchall()
        return [{"run_id": r.run_id, "status": r.status, "mode": r.request.mode,
                 "request": r.request.request, "updated_at": r.updated_at}
                for r in (OfficeRun.model_validate_json(row[0]) for row in rows)]

    @contextmanager
    def operation(self, run_id: str):
        """긴 작업 중 DB 연결은 유지하지 않고 소유자 토큰으로 동시 실행을 차단한다."""
        owner = f"{os.getpid()}:{uuid4().hex}"
        with self.connect() as conn:
            row = conn.execute("SELECT owner FROM runs WHERE id=?", (run_id,)).fetchone()
            if row is None:
                raise KeyError("실행을 찾을 수 없습니다.")
            old_owner = row[0]
            if old_owner and self._owner_is_alive(old_owner):
                raise Conflict("이 실행의 다른 작업이 진행 중입니다.")
            changed = conn.execute("UPDATE runs SET owner=? WHERE id=? AND (owner IS NULL OR owner=?)",
                                   (owner, run_id, old_owner)).rowcount
            if not changed:
                raise Conflict("이 실행의 다른 작업이 진행 중입니다.")
        try:
            yield self.get(run_id)
        finally:
            with self.connect() as conn:
                conn.execute("UPDATE runs SET owner=NULL WHERE id=? AND owner=?", (run_id, owner))

    def save(self, run: OfficeRun) -> None:
        """각 단계 완료 직후 스냅샷을 저장한다."""
        run.updated_at = now()
        with self.connect() as conn:
            conn.execute("UPDATE runs SET state=? WHERE id=?", (run.model_dump_json(), run.run_id))

    def checkpoint(self, run: OfficeRun, kind: str, **payload) -> None:
        """현재 상태와 대응 이벤트를 같은 SQLite 트랜잭션으로 저장한다."""
        run.updated_at = now()
        with self.connect() as conn:
            conn.execute("UPDATE runs SET state=? WHERE id=?", (run.model_dump_json(), run.run_id))
            conn.execute("INSERT INTO events(run_id,created_at,kind,payload) VALUES (?,?,?,?)",
                         (run.run_id, run.updated_at, kind, json.dumps(payload, ensure_ascii=False)))

    def event(self, run_id: str, kind: str, **payload) -> None:
        """발화·업무·도구·검증·승인을 같은 실행의 순서 있는 이벤트로 남긴다."""
        with self.connect() as conn:
            conn.execute("INSERT INTO events(run_id,created_at,kind,payload) VALUES (?,?,?,?)",
                         (run_id, now(), kind, json.dumps(payload, ensure_ascii=False)))

    def events(self, run_id: str, after: int = 0) -> list[dict]:
        """폴링 화면이 마지막으로 읽은 순서 이후의 기록을 가져온다."""
        self.get(run_id)
        with self.connect() as conn:
            rows = conn.execute("SELECT seq,created_at,kind,payload FROM events WHERE run_id=? AND seq>? ORDER BY seq",
                                (run_id, after)).fetchall()
        return [{"seq": seq, "created_at": stamp, "kind": kind, **json.loads(payload)}
                for seq, stamp, kind, payload in rows]

    def recover_stale_runs(self) -> list[str]:
        """서버 재시작 시 이전 프로세스의 잠금과 진행 상태를 복구한다."""
        active = {'planning', 'researching', 'verifying', 'writing'}
        recovered = []
        with self.connect() as conn:
            for run_id, raw, owner in conn.execute("SELECT id,state,owner FROM runs").fetchall():
                if owner and self._owner_is_alive(owner):
                    continue
                run = OfficeRun.model_validate_json(raw)
                stale_owned_ready = bool(owner) and run.status in {'ready', 'needs_revision'}
                if run.status not in active and not stale_owned_ready:
                    if owner:
                        conn.execute("UPDATE runs SET owner=NULL WHERE id=?", (run_id,))
                    continue
                run.resume_status = run.status if run.status in active else (
                    run.current_stage if run.current_stage in {'researching', 'verifying', 'writing'} else run.status)
                run.status = 'interrupted'
                run.error = {'code': 'ServerRestart', 'category': 'interrupted',
                             'message': '서버가 작업 중 종료되어 마지막 저장 지점에서 이어하기를 기다립니다.'}
                run.updated_at = now()
                conn.execute("UPDATE runs SET state=?,owner=NULL WHERE id=?", (run.model_dump_json(), run_id))
                conn.execute("INSERT INTO events(run_id,created_at,kind,payload) VALUES (?,?,?,?)",
                             (run_id, run.updated_at, 'execution_recovered',
                              json.dumps({'stage': run.current_stage, 'task': run.current_task}, ensure_ascii=False)))
                recovered.append(run_id)
        return recovered

    def write_report(self, run: OfficeRun, *, final: bool = False) -> Path:
        """초안과 승인 완료 보고서를 서로 다른 파일로 원자 저장한다."""
        folder = self.root / run.run_id
        folder.mkdir(exist_ok=True)
        path = folder / ("report.md" if final else "draft.md")
        temporary = path.with_suffix(".tmp")
        temporary.write_text(run.report, encoding="utf-8")
        temporary.replace(path)
        if not final:
            (folder / f'draft_r{run.revision}.md').write_text(run.report, encoding='utf-8')
        return path
