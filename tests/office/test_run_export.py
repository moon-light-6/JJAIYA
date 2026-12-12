"""실행 기록 JSON 내보내기·들여오기. 임시 DB만 쓰고 모델·API를 부르지 않는다."""
import json
import sqlite3

import pytest

from sai_research_office.run_export import export_runs, import_runs
from sai_research_office.store import RunStore

A, B = 'a' * 32, 'b' * 32


def _db(folder, runs):
    """runs: {실행 ID: (상태 dict, [사건 종류...])}. 상태는 코드 버전과 무관한 원문으로 넣는다."""
    store = RunStore(folder)
    with store.connect() as conn:
        for run_id, (state, kinds) in runs.items():
            conn.execute('INSERT INTO runs(id, state) VALUES (?, ?)', (run_id, json.dumps(state, ensure_ascii=False)))
            for n, kind in enumerate(kinds):
                conn.execute('INSERT INTO events(run_id, created_at, kind, payload) VALUES (?, ?, ?, ?)',
                             (run_id, f'2026-12-12T00:00:0{n}', kind, json.dumps({'n': n, 'detail': '막음'})))
    return store.path


def _state(run_id, mode='live', **extra):
    return {'run_id': run_id, 'status': 'guard_failed', 'request': {'mode': mode, 'request': '이마트 분석'},
            'error': {'code': 'GuardRejected'}, **extra}


def _rows(db):
    conn = sqlite3.connect(db)
    try:
        runs = dict(conn.execute('SELECT id, state FROM runs'))
        events = conn.execute('SELECT run_id, created_at, kind, payload FROM events ORDER BY seq').fetchall()
    finally:
        conn.close()
    return {k: json.loads(v) for k, v in runs.items()}, [(r, c, k, json.loads(p)) for r, c, k, p in events]


def test_export_then_import_keeps_state_and_events(tmp_path):
    """다른 사람 DB로 들여오면 상태·사건(오류 기록 포함)이 같다. 사건 순서도 유지된다."""
    source = _db(tmp_path / 'mine', {A: (_state(A, unknown_new_field=[1]), ['guard_checked', 'execution_stopped'])})
    out = tmp_path / 'export'
    assert export_runs(source, out)['written'] == [A]
    target = _db(tmp_path / 'theirs', {B: (_state(B), ['guard_checked'])})
    result = import_runs(target, out)
    assert result['added'] == [A] and not result['skipped']
    runs, events = _rows(target)
    assert runs[A] == _state(A, unknown_new_field=[1])          # 모르는 칸도 원문 그대로
    assert [(e[2], e[3]['n']) for e in events if e[0] == A] == [('guard_checked', 0), ('execution_stopped', 1)]
    assert (target.parent / 'office.sqlite3.bak').exists()


def test_reexport_is_byte_identical(tmp_path):
    """바뀌지 않은 실행은 다시 내보내도 파일이 같아 Git 변경으로 잡히지 않는다."""
    db, out = _db(tmp_path / 'mine', {A: (_state(A), ['guard_checked'])}), tmp_path / 'export'
    export_runs(db, out)
    first = (out / f'{A}.json').read_bytes()
    assert export_runs(db, out) == {'written': [], 'unchanged': [A], 'skipped': []}
    assert (out / f'{A}.json').read_bytes() == first
    # 들여온 뒤 그 DB에서 다시 내보내도 같은 파일이다
    other = tmp_path / 'theirs'
    import_runs(_db(other, {}), out)
    export_runs(other / 'office.sqlite3', tmp_path / 'again')
    assert (tmp_path / 'again' / f'{A}.json').read_bytes() == first


def test_import_does_not_overwrite_existing_run(tmp_path):
    db, out = _db(tmp_path / 'mine', {A: (_state(A), [])}), tmp_path / 'export'
    export_runs(db, out)
    target = _db(tmp_path / 'theirs', {A: (_state(A, status_note='내 기록'), [])})
    assert import_runs(target, out)['existing'] == [A]
    assert _rows(target)[0][A]['status_note'] == '내 기록'


def test_secret_like_text_is_not_exported(tmp_path):
    leaked = _state(A, note='key sk-' + 'x' * 30)
    out = tmp_path / 'export'
    result = export_runs(_db(tmp_path / 'mine', {A: (leaked, [])}), out)
    assert result['written'] == [] and result['skipped'][0][0] == A and not (out / f'{A}.json').exists()


def test_live_only_and_bad_files(tmp_path):
    db = _db(tmp_path / 'mine', {A: (_state(A), []), B: (_state(B, mode='mock'), [])})
    out = tmp_path / 'export'
    assert export_runs(db, out, live_only=True)['written'] == [A]
    (out / f'{B}.json').write_text(json.dumps({'format_version': 1, 'run_id': A, 'state': {'run_id': A}, 'events': []}))
    (out / 'broken.json').write_text('{')
    result = import_runs(_db(tmp_path / 'theirs', {}), out)
    assert result['added'] == [A] and sorted(n for n, _ in result['skipped']) == sorted(['broken.json', f'{B}.json'])


@pytest.mark.parametrize('command', ['export-runs', 'import-runs'])
def test_cli_parses_exchange_commands(command):
    from sai_research_office.cli import parser
    args = parser().parse_args([command])
    assert args.command == command
