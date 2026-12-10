"""SQLite 체크포인트·재시도·서버 재시작 복구를 모의로 검증한다."""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from sai_research_office.backends import MockBackend
from sai_research_office.models import OfficeRequest, OfficeRun
from sai_research_office.service import OfficeService
from sai_research_office.store import RunStore


def request():
    return OfficeRequest(request='합성 실행 복구 테스트', targets=[{
        'company': '평가용가상기업', 'corp_code': '99999999', 'fiscal_year': 2025,
        'rcept_no': '20260101000000', 'scope': 'consolidated'}])


def test_checkpoint_writes_state_and_event_atomically(tmp_path):
    store = RunStore(tmp_path / 'office')
    run = OfficeRun(request=request())
    store.create(run)
    run.current_stage = 'researching'
    store.checkpoint(run, 'checkpoint_saved', task_id='topic-1')
    assert store.get(run.run_id).current_stage == 'researching'
    assert store.events(run.run_id)[0]['kind'] == 'checkpoint_saved'


def test_server_restart_recovers_dead_owner_and_keeps_saved_results(tmp_path):
    store = RunStore(tmp_path / 'office')
    run = OfficeRun(request=request(), status='researching', current_stage='researching',
                    findings={'target': [{'subtopic_id': 'topic-1', 'status': 'draft'}]},
                    usage={'department_actions': 3, 'calls': 4, 'input_tokens': 8,
                           'output_tokens': 9, 'total_tokens': 17, 'execution_seconds': 12.5})
    store.create(run)
    with store.connect() as conn:
        conn.execute('UPDATE runs SET owner=? WHERE id=?', ('2147483647:dead', run.run_id))
    assert store.recover_stale_runs() == [run.run_id]
    recovered = store.get(run.run_id)
    assert recovered.status == 'interrupted'
    assert recovered.resume_status == 'researching'
    assert recovered.findings == run.findings
    assert recovered.usage == run.usage
    assert store.events(run.run_id)[0]['kind'] == 'execution_recovered'


def test_live_owner_is_not_stolen(tmp_path):
    store = RunStore(tmp_path / 'office')
    run = OfficeRun(request=request(), status='researching')
    store.create(run)
    with store.operation(run.run_id):
        assert store.recover_stale_runs() == []
        assert store.get(run.run_id).status == 'researching'


def test_server_restart_recovers_ready_run_when_dead_owner_had_claimed_it(tmp_path):
    store = RunStore(tmp_path / 'office')
    run = OfficeRun(request=request(), status='ready', current_stage='researching', plans={'saved': {'subtopics': []}})
    store.create(run)
    with store.connect() as conn:
        conn.execute('UPDATE runs SET owner=? WHERE id=?', ('2147483647:dead', run.run_id))
    assert store.recover_stale_runs() == [run.run_id]
    recovered = store.get(run.run_id)
    assert recovered.status == 'interrupted'
    assert recovered.resume_status == 'researching'
    assert recovered.plans == run.plans


def test_timeout_retries_twice_then_succeeds_without_live_api(tmp_path, monkeypatch):
    calls = {'count': 0}

    class FlakyBackend(MockBackend):
        async def plan(self, run):
            calls['count'] += 1
            if calls['count'] < 3:
                raise TimeoutError('simulated timeout')
            return await super().plan(run)

    async def no_wait(_seconds):
        return None

    monkeypatch.setattr('sai_research_office.service.asyncio.sleep', no_wait)
    store = RunStore(tmp_path / 'office')
    service = OfficeService(store, backend_factory=lambda _mode: FlakyBackend())
    run = asyncio.run(service.create(request()))
    assert calls['count'] == 3
    assert run.status == 'awaiting_plan_approval'
    assert [e['kind'] for e in store.events(run.run_id)].count('retry_scheduled') == 2
    assert any(e['kind'] == 'retry_succeeded' for e in store.events(run.run_id))


def test_retry_exhaustion_is_resumable_and_masks_secrets(tmp_path, monkeypatch):
    class AlwaysTimeout(MockBackend):
        async def plan(self, run):
            raise TimeoutError('authorization: sk-abcdefghijk12345')

    async def no_wait(_seconds):
        return None

    monkeypatch.setattr('sai_research_office.service.asyncio.sleep', no_wait)
    store = RunStore(tmp_path / 'office')
    service = OfficeService(store, backend_factory=lambda _mode: AlwaysTimeout())
    run = asyncio.run(service.create(request()))
    assert run.status == 'interrupted'
    assert run.error['category'] == 'transient'
    assert '[REDACTED]' in run.error['message']
    assert 'sk-abcdefghijk12345' not in json.dumps(run.model_dump())
    assert any(e['kind'] == 'retry_exhausted' for e in store.events(run.run_id))
