"""실행 기록을 실행마다 JSON 파일 하나로 내보내고 다시 들여온다.

SQLite DB(office.sqlite3)는 바이너리라 Git이 합치지 못한다. 여러 사람이 각자 DB를 올리면
한 사람의 기록만 남는다. 실행 ID마다 파일을 나누면 파일이 겹치지 않아 그대로 합쳐진다.

- 실행 상태는 DB에 저장된 JSON 원문 그대로 옮긴다. 다시 읽어 고치지 않으므로 코드 버전이
  달라 지금 열 수 없는 실행도 내보내고 들여올 수 있다.
- 같은 실행을 다시 내보내면 같은 파일이 나온다(키 정렬·고정 들여쓰기, 내보낸 시각 없음).
"""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
from contextlib import contextmanager
from pathlib import Path

FORMAT_VERSION = 1
_RUN_ID = re.compile(r'^[0-9a-f]{32}$')
# API 키·토큰처럼 보이는 글자. 있으면 그 실행은 내보내지 않는다.
_SECRET = re.compile(r'sk-[A-Za-z0-9_-]{20,}|sk-ant-[A-Za-z0-9_-]{10,}|AIza[0-9A-Za-z_-]{30,}'
                     r'|(?i:bearer\s+[A-Za-z0-9._-]{20,})|ghp_[A-Za-z0-9]{30,}')


class ExportProblem(ValueError):
    """내보내기·들여오기를 할 수 없는 기록."""


@contextmanager
def _connect(db_path: Path):
    """커밋·롤백 후 연결을 닫는다."""
    if not db_path.exists():
        raise ExportProblem(f'실행 기록 DB가 없습니다: {db_path}')
    conn = sqlite3.connect(db_path, timeout=15)
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def run_document(conn: sqlite3.Connection, run_id: str) -> dict:
    """한 실행의 상태 원문과 사건 전체."""
    row = conn.execute('SELECT state FROM runs WHERE id=?', (run_id,)).fetchone()
    if row is None:
        raise ExportProblem(f'실행을 찾을 수 없습니다: {run_id}')
    events = [{'seq': seq, 'created_at': stamp, 'kind': kind, 'payload': json.loads(payload)}
              for seq, stamp, kind, payload in conn.execute(
                  'SELECT seq, created_at, kind, payload FROM events WHERE run_id=? ORDER BY seq', (run_id,))]
    # owner는 실행 중 잠금 토큰이라 옮기지 않는다. 들여온 쪽에서 잠긴 실행이 되면 안 된다.
    return {'format_version': FORMAT_VERSION, 'run_id': run_id, 'state': json.loads(row[0]), 'events': events}


def dumps(document: dict) -> str:
    return json.dumps(document, ensure_ascii=False, sort_keys=True, indent=1) + '\n'


def export_runs(db_path: str | Path, out_dir: str | Path, *, run_ids: list[str] | None = None,
                live_only: bool = False) -> dict:
    """실행마다 out_dir/<실행 ID>.json을 쓴다. 결과: written(새로 씀)·unchanged·skipped(이유)."""
    db_path, out_dir = Path(db_path), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    result = {'written': [], 'unchanged': [], 'skipped': []}
    with _connect(db_path) as conn:
        ids = run_ids or [r for (r,) in conn.execute('SELECT id FROM runs ORDER BY rowid')]
        for run_id in ids:
            if not _RUN_ID.match(run_id):
                result['skipped'].append((run_id, '실행 ID 형식이 아닙니다.'))
                continue
            document = run_document(conn, run_id)
            if live_only and document['state'].get('request', {}).get('mode') != 'live':
                continue
            text = dumps(document)
            if _SECRET.search(text):
                result['skipped'].append((run_id, '키·토큰처럼 보이는 글자가 있어 내보내지 않았습니다.'))
                continue
            path = out_dir / f'{run_id}.json'
            if path.exists() and path.read_text(encoding='utf-8') == text:
                result['unchanged'].append(run_id)
                continue
            temporary = path.with_suffix('.tmp')
            temporary.write_text(text, encoding='utf-8')
            temporary.replace(path)
            result['written'].append(run_id)
    return result


def _read(path: Path) -> dict:
    try:
        document = json.loads(path.read_text(encoding='utf-8'))
    except json.JSONDecodeError as exc:
        raise ExportProblem(f'JSON을 읽지 못했습니다: {exc}') from exc
    if document.get('format_version') != FORMAT_VERSION:
        raise ExportProblem(f"형식 버전이 다릅니다: {document.get('format_version')}")
    run_id = document.get('run_id', '')
    if not _RUN_ID.match(run_id) or path.stem != run_id or document.get('state', {}).get('run_id') != run_id:
        raise ExportProblem('파일 이름·실행 ID·상태의 실행 ID가 맞지 않습니다.')
    return document


def import_runs(db_path: str | Path, in_dir: str | Path, *, backup: bool = True) -> dict:
    """in_dir/*.json 중 DB에 없는 실행만 넣는다. 결과: added·existing(이미 있음)·skipped(이유)."""
    db_path, in_dir = Path(db_path), Path(in_dir)
    files = sorted(in_dir.glob('*.json'))
    result = {'added': [], 'existing': [], 'skipped': []}
    if not files:
        return result
    if not db_path.exists():
        # 빈 DB를 같은 표 구조로 만든다
        from .store import RunStore
        RunStore(db_path.parent)
    elif backup:
        shutil.copy2(db_path, db_path.with_name(db_path.name + '.bak'))
    with _connect(db_path) as conn:
        for path in files:
            try:
                document = _read(path)
            except ExportProblem as problem:
                result['skipped'].append((path.name, str(problem)))
                continue
            run_id = document['run_id']
            if conn.execute('SELECT 1 FROM runs WHERE id=?', (run_id,)).fetchone():
                result['existing'].append(run_id)   # 내 기록을 덮어쓰지 않는다
                continue
            conn.execute('INSERT INTO runs(id, state) VALUES (?, ?)',
                         (run_id, json.dumps(document['state'], ensure_ascii=False, separators=(',', ':'))))
            # 사건 순번은 이 DB에서 새로 매긴다. 순서는 원래 순번대로 유지한다
            conn.executemany('INSERT INTO events(run_id, created_at, kind, payload) VALUES (?, ?, ?, ?)',
                             [(run_id, e['created_at'], e['kind'], json.dumps(e['payload'], ensure_ascii=False))
                              for e in sorted(document['events'], key=lambda e: e['seq'])])
            result['added'].append(run_id)
    return result
