"""SQLite 트랜잭션으로 실행 상태·이벤트·중복 실행 잠금을 보관한다."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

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
        try:
            return OfficeRun.model_validate_json(row[0])
        except ValidationError as exc:
            # 모르는 필드를 버리고 열면 다음 저장 때 원본 기록이 손실되므로 열지 않는다.
            raise Conflict("다른 버전의 코드에서 저장된 실행이라 현재 버전에서 열 수 없습니다.") from exc

    def list_runs(self) -> list[dict]:
        """로컬 관찰 화면에서 최근 실행을 다시 열 수 있게 목록을 제공한다."""
        with self.connect() as conn:
            rows = conn.execute("SELECT state FROM runs ORDER BY rowid DESC LIMIT 100").fetchall()
        summaries = []
        for (raw,) in rows:
            # 다른 버전이 저장한 기록 하나 때문에 전체 목록 조회가 실패하지 않게 한다.
            try:
                OfficeRun.model_validate_json(raw)
                compatible = True
            except ValidationError:
                compatible = False
            state = json.loads(raw)
            summaries.append({"run_id": state["run_id"], "status": state["status"],
                              "mode": state["request"]["mode"], "request": state["request"]["request"],
                              "updated_at": state["updated_at"], "compatible": compatible})
        return summaries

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
            conn.execute("UPDATE runs SET state=? WHERE id=?", (run.model_dump_json(), run.run_id))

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
