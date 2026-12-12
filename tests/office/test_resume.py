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
from sai_research_office.models import Decision, Verification


@pytest.fixture
def no_retry_delay(monkeypatch):
    """재시도 횟수는 검사하되 모의 테스트의 대기 시간은 없앤다."""
    async def no_wait(_seconds):
        return None
    monkeypatch.setattr('sai_research_office.service.asyncio.sleep', no_wait)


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


def test_resume_keeps_completed_c_work_and_waits_for_final_human_approval(tmp_path, no_retry_delay):
    """C 완료 후 D가 중단되어도 같은 실행에서 C 결과를 유지하고 D부터 이어간다."""
    from fin_research.llm.agent_scope import CURRENT_AGENT

    class FlakyDocuments(MockBackend):
        """실제 모델 호출 없이 문서 부서의 네트워크 중단만 합성한다."""
        def __init__(self):
            super().__init__()
            self.fail_documents = True
            self.c_calls = 0
            self.d_calls = 0

        async def _collect_tools(self, run, selected):
            actor = CURRENT_AGENT.get().agent_id
            if actor == 'C':
                self.c_calls += 1
            elif actor == 'D':
                self.d_calls += 1
                if self.fail_documents:
                    raise TimeoutError('합성 문서 검색 타임아웃')
            return await super()._collect_tools(run, selected)

    backend = FlakyDocuments()
    store = RunStore(tmp_path / 'office')
    service = OfficeService(store, backend_factory=lambda _mode: backend)

    async def execute():
        run = await service.create(request())
        service.decide(run.run_id, 'plan', Decision(actor='사람', approve=True))
        stopped = await service.advance(run.run_id)
        assert stopped.status == 'interrupted'
        assert stopped.error['task']['actor'] == 'D'
        assert backend.c_calls == 1 and backend.d_calls == 3
        assert stopped.findings and stopped.evidences
        before = dict(stopped.usage)
        backend.fail_documents = False
        resumed = await service.advance(run.run_id)
        assert resumed.run_id == stopped.run_id
        assert resumed.status == 'awaiting_final_approval', resumed.error
        assert backend.c_calls == 1 and backend.d_calls == 4
        assert resumed.research_round == 1
        assert resumed.usage['department_actions'] >= before['department_actions']
        assert resumed.usage['execution_seconds'] >= before['execution_seconds']
        assert not any(d['stage'] == 'final' for d in resumed.decisions.values())
    asyncio.run(execute())


def test_resume_endpoint_reuses_saved_plan_but_does_not_approve_it(tmp_path, no_retry_delay):
    """계획 Guard 중단 후 기존 계획을 재사용하되 사람 승인 전 조사는 시작하지 않는다."""
    from fastapi.testclient import TestClient
    from sai_research_office.api import create_app

    class FlakyPlanGuard(MockBackend):
        """계획 생성은 성공하고 Guard 실행만 잠시 중단시킨다."""
        def __init__(self):
            super().__init__()
            self.plans_called = 0

        async def _plan_tools(self, run):
            self.plans_called += 1
            return await super()._plan_tools(run)

    backend = FlakyPlanGuard()
    store = RunStore(tmp_path / 'office')
    service = OfficeService(store, backend_factory=lambda _mode: backend)
    run = asyncio.run(service.create(request()))
    assert backend.plans_called == 1
    # 서버가 계획 검증 중 종료된 저장 지점을 재현한다.
    run.status, run.resume_status, run.current_stage = 'interrupted', 'planning', 'planning'
    store.save(run)
    client = TestClient(create_app(service=service))
    response = client.post(f'/api/office/runs/{run.run_id}/resume')
    assert response.status_code == 202
    resumed = store.get(run.run_id)
    assert resumed.status == 'awaiting_plan_approval'
    assert backend.plans_called == 1 and not resumed.findings and not resumed.decisions
    assert client.post(f'/api/office/runs/{run.run_id}/resume').status_code == 409


@pytest.mark.parametrize('status', ['guard_failed', 'budget_exhausted', 'failed', 'awaiting_final_approval'])
def test_resume_endpoint_does_not_bypass_guard_budget_or_approval(tmp_path, status):
    """이어하기로 Guard 보완 횟수·누적 예산·승인 경계를 우회할 수 없다."""
    from fastapi.testclient import TestClient
    from sai_research_office.api import create_app
    store = RunStore(tmp_path / 'office')
    service = OfficeService(store)
    run = OfficeRun(request=request(), status=status)
    store.create(run)
    client = TestClient(create_app(service=service))
    assert client.post(f'/api/office/runs/{run.run_id}/resume').status_code == 409
    assert store.get(run.run_id).status == status


def test_old_collection_guard_pass_does_not_skip_unfinished_new_round(tmp_path):
    """1차 통과 후 2차 조사에서 중단됐으면 1차 기록으로 2차 검증을 생략하지 않는다."""
    class RecordingBackend(MockBackend):
        """재개 후 수집 검증이 실제 호출됐는지 기록한다."""
        def __init__(self):
            super().__init__()
            self.collection_checks = 0

        async def _verify_numbers(self, run, *, final):
            if not final:
                self.collection_checks += 1
            return await super()._verify_numbers(run, final=final)

    backend = RecordingBackend()
    store = RunStore(tmp_path / 'office')
    service = OfficeService(store, backend_factory=lambda _mode: backend)

    async def execute():
        run = await service.create(request())
        service.decide(run.run_id, 'plan', Decision(actor='사람', approve=True))
        run = store.get(run.run_id)
        run.status, run.resume_status, run.current_stage = 'interrupted', 'researching', 'researching'
        run.research_round = 2
        run.guard_history.append(dict(stage='collection', revision=1, round=1, passed=True))
        run.verification = Verification()
        store.save(run)
        resumed = await service.advance(run.run_id)
        assert resumed.status == 'awaiting_final_approval', resumed.error
        assert backend.collection_checks == 1
        assert any(h.get('stage') == 'collection' and h.get('round') == 2 for h in resumed.guard_history)
    asyncio.run(execute())


def test_windows_owner_check_does_not_send_process_signals(monkeypatch):
    """Windows 잠금 확인이 실행 중인 서버에 os.kill을 호출하지 않게 검사한다."""
    import os
    if os.name != 'nt':
        pytest.skip('Windows 전용 프로세스 조회 검사')

    def forbidden(*args):
        raise AssertionError('프로세스에 신호를 보내면 안 됩니다.')

    monkeypatch.setattr(os, 'kill', forbidden)
    assert RunStore._owner_is_alive(f'{os.getpid()}:current')


def test_resume_reuses_saved_draft_after_report_verification_timeout(tmp_path, no_retry_delay):
    """초안 저장 후 검증만 실패했으면 작성 API를 다시 호출하지 않고 검증을 재개한다."""
    class FlakyFinalCheck(MockBackend):
        """작성과 최종 검증의 완료 경계를 분리해 기록한다."""
        def __init__(self):
            super().__init__()
            self.fail_final = True
            self.writes = 0

        async def _write_tools(self, run):
            self.writes += 1
            return await super()._write_tools(run)

        async def _verify_numbers(self, run, *, final):
            if final and self.fail_final:
                raise TimeoutError('합성 최종 검증 타임아웃')
            return await super()._verify_numbers(run, final=final)

    backend = FlakyFinalCheck()
    store = RunStore(tmp_path / 'office')
    service = OfficeService(store, backend_factory=lambda _mode: backend)

    async def execute():
        run = await service.create(request())
        service.decide(run.run_id, 'plan', Decision(actor='사람', approve=True))
        stopped = await service.advance(run.run_id)
        assert stopped.status == 'interrupted' and stopped.drafts
        assert backend.writes == 1
        backend.fail_final = False
        resumed = await service.advance(run.run_id)
        assert resumed.status == 'awaiting_final_approval', resumed.error
        assert backend.writes == 1 and resumed.drafts == stopped.drafts
    asyncio.run(execute())


def test_checkpoint_also_preserves_elapsed_time_before_process_exit(tmp_path, monkeypatch):
    """강제 종료 직전 마지막 체크포인트에도 이번 실행에서 사용한 시간이 포함된다."""
    store = RunStore(tmp_path / 'office')
    service = OfficeService(store)
    run = OfficeRun(request=request())
    store.create(run)
    service._execution_clocks[run.run_id] = (100.0, 12.0)
    monkeypatch.setattr('sai_research_office.service.time.monotonic', lambda: 108.0)
    service.emit(run, 'checkpoint_saved')
    assert store.get(run.run_id).usage['execution_seconds'] == 20.0


def test_error_message_masks_database_credentials_and_quoted_keys():
    """이어하기 화면의 상세 오류에 연결 비밀번호·따옴표로 감싼 키가 노출되지 않는다."""
    message = OfficeService.safe_error('postgresql://user:secret-pass@localhost/db {"api_key": "secret-key"}')
    assert 'secret-pass' not in message and 'secret-key' not in message


@pytest.mark.parametrize('waiting', ['awaiting_plan_approval', 'awaiting_final_approval'])
def test_resume_failed_human_question_restores_approval_waiting(tmp_path, waiting):
    """승인 대기의 질의 응답 중단을 이어하기로 바꿔도 승인을 대신하지 않는다."""
    store = RunStore(tmp_path / 'office')
    service = OfficeService(store)

    async def execute():
        run = await service.create(request())
        run.status, run.resume_status = 'interrupted', waiting
        store.save(run)
        resumed = await service.advance(run.run_id)
        assert resumed.status == waiting
        assert not resumed.findings and not resumed.decisions
    asyncio.run(execute())


def test_resume_request_event_does_not_overwrite_newer_state(tmp_path, monkeypatch):
    """중복 요청 사이에 최신 상태가 바뀌어도 요청 로그가 이전 스냅샷을 되살리지 않는다."""
    from fastapi.testclient import TestClient
    from sai_research_office.api import create_app
    store = RunStore(tmp_path / 'office')
    service = OfficeService(store)
    run = asyncio.run(service.create(request()))
    run.status, run.resume_status = 'interrupted', 'planning'
    store.save(run)
    app = create_app(service=service)
    original_get = store.get
    intercepted = False

    def racing_get(run_id):
        nonlocal intercepted
        snapshot = original_get(run_id)
        if not intercepted:
            intercepted = True
            latest = snapshot.model_copy(deep=True)
            latest.status = 'completed'
            store.save(latest)
        return snapshot

    monkeypatch.setattr(store, 'get', racing_get)
    response = TestClient(app).post(f'/api/office/runs/{run.run_id}/resume')
    assert response.status_code == 202
    assert original_get(run.run_id).status == 'completed'
