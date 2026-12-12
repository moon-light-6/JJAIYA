"""SQLite 트랜잭션으로 실행 상태·이벤트·중복 실행 잠금을 보관한다."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from .models import OfficeRequest, OfficeRun, now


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

    @staticmethod
    def _deserialize_run(value: str) -> OfficeRun:
        """기존 저장 JSON의 미지 필드는 모델 검증에서 분리해 원문 형태로 보존한다."""
        payload = json.loads(value)
        if not isinstance(payload, dict):
            raise ValueError("저장된 실행 상태는 JSON 객체여야 합니다.")

        request_payload = payload.get("request")
        request_extras: dict[str, object] = {}
        if isinstance(request_payload, dict):
            request_fields = set(OfficeRequest.model_fields)
            request_extras = {key: item for key, item in request_payload.items()
                              if key not in request_fields}
            payload["request"] = {key: item for key, item in request_payload.items()
                                   if key in request_fields}

        run_fields = set(OfficeRun.model_fields)
        extras = {key: item for key, item in payload.items() if key not in run_fields}
        run = OfficeRun.model_validate({key: item for key, item in payload.items()
                                        if key in run_fields})
        run._persisted_extras = extras
        run.request._persisted_extras = request_extras
        return run

    @staticmethod
    def _serialize_run(run: OfficeRun) -> str:
        """모델 필드는 정규화하고, 모델이 모르는 저장 필드는 원래 위치에 합쳐 쓴다."""
        payload = run.model_dump(mode="json")
        payload.update({key: item for key, item in run._persisted_extras.items()
                        if key not in payload})
        request = payload.get("request")
        if isinstance(request, dict):
            request.update({key: item for key, item in run.request._persisted_extras.items()
                            if key not in request})
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    def create(self, run: OfficeRun) -> None:
        """실행 ID가 같은 기록은 덮어쓰지 않는다."""
        with self.connect() as conn:
            conn.execute("INSERT INTO runs(id,state) VALUES (?,?)", (run.run_id, self._serialize_run(run)))

    def get(self, run_id: str) -> OfficeRun:
        """유효한 ID로 저장된 상태만 읽어 경로 조작을 방지한다."""
        with self.connect() as conn:
            row = conn.execute("SELECT state FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise KeyError("실행을 찾을 수 없습니다.")
        return self._deserialize_run(row[0])

    def list_runs(self) -> list[dict]:
        """로컬 관찰 화면에서 최근 실행을 다시 열 수 있게 목록을 제공한다."""
        with self.connect() as conn:
            rows = conn.execute("SELECT state FROM runs ORDER BY rowid DESC LIMIT 100").fetchall()
        return [{"run_id": r.run_id, "status": r.status, "mode": r.request.mode,
                 "request": r.request.request, "updated_at": r.updated_at}
                for r in (self._deserialize_run(row[0]) for row in rows)]

    @contextmanager
    def operation(self, run_id: str):
        """긴 작업 중 DB 연결은 유지하지 않고 소유자 토큰으로 동시 실행을 차단한다."""
        owner = uuid4().hex
        with self.connect() as conn:
            changed = conn.execute("UPDATE runs SET owner=? WHERE id=? AND owner IS NULL", (owner, run_id)).rowcount
            if not changed:
                if conn.execute("SELECT 1 FROM runs WHERE id=?", (run_id,)).fetchone() is None:
                    raise KeyError("실행을 찾을 수 없습니다.")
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
            conn.execute("UPDATE runs SET state=? WHERE id=?", (self._serialize_run(run), run.run_id))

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
