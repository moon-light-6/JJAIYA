"""외부 API 없이 사람 승인·부서 전달·재조사·저장·출력 경계를 검사한다."""
import asyncio
import json
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from sai_research_office.api import create_app
from sai_research_office.backends import MockBackend
from sai_research_office.models import Decision, Issue, OfficeRequest, Verification
from sai_research_office.service import OfficeService, audit_links
from sai_research_office.store import Conflict, RunStore


def request(**overrides):
    """기업 수치를 포함하지 않는 합성 실행 조건을 만든다."""
    return OfficeRequest(request='평가 기업의 재무 상태를 분석해줘.', targets=[{
        'company': '평가용가상기업', 'corp_code': '99999999', 'fiscal_year': 2025,
        'rcept_no': '20260101000000', 'scope': 'consolidated'}], **overrides)


def decision(approve=True, **kwargs):
    """테스트용 사람 결정도 실제와 같은 계약을 거친다."""
    return Decision(actor='테스트 운영자', approve=approve, **kwargs)


def run(coroutine):
    """비동기 플러그인 없이 동일한 서비스 함수를 실행한다."""
    return asyncio.run(coroutine)


def ready(service, req=None):
    """계획을 생성하고 명시적으로 승인한다."""
    state = run(service.create(req or request()))
    service.decide(state.run_id, 'plan', decision())
    return state.run_id


@pytest.fixture
def service(tmp_path):
    """외부 DB 대신 매 테스트별 독립 SQLite를 사용한다."""
    return OfficeService(RunStore(tmp_path / 'office'))


def test_plan_does_not_start_research(service):
    state = run(service.create(request()))
    assert state.status == 'awaiting_plan_approval'
    assert state.organization['human_manager'] == 'A'
    assert state.organization['ai_agent_count'] == 5
    assert state.organization['execution'] == 'event_driven'
    assert state.findings == {}
    with pytest.raises(Conflict):
        run(service.advance(state.run_id))
    assert not any(e['kind'] == 'task_started' and e['department'] == 'research'
                   for e in service.store.events(state.run_id))


def test_complete_flow_waits_for_final_approval(service):
    rid = ready(service)
    state = run(service.advance(rid))
    assert state.status == 'awaiting_final_approval'
    assert state.usage['calls'] == 0
    assert state.verification_history[0]['stage'] == 'plan'
    assert state.verification_history[1]['stage'] == 'collection'
    assert state.verification_history[-1]['stage'] == 'report'
    assert (service.store.root / rid / 'draft.md').exists()
    assert not (service.store.root / rid / 'report.md').exists()
    result = service.decide(rid, 'final', decision())
    assert result.status == 'completed'
    assert '실제 기업 분석' in (service.store.root / rid / 'report.md').read_text(encoding='utf-8')
    assert {e['department'] for e in service.store.events(rid) if e['kind'] == 'task_completed'} == {
        'planning', 'research', 'verification', 'writing'}


def test_restart_preserves_approval_and_events(service):
    state = run(service.create(request()))
    restored = OfficeService(RunStore(service.store.root))
    assert restored.store.get(state.run_id).status == 'awaiting_plan_approval'
    restored.decide(state.run_id, 'plan', decision())
    state = run(restored.advance(state.run_id))
    assert state.status == 'awaiting_final_approval'
    assert len(restored.store.events(state.run_id)) > 10


def test_rejection_requires_comment_and_replans(service):
    state = run(service.create(request()))
    with pytest.raises(Conflict):
        service.decide(state.run_id, 'plan', decision(False))
    state = service.decide(state.run_id, 'plan', decision(False, comment='현금 흐름도 확인해줘.'))
    assert state.status == 'planning' and state.revision == 2
    state = run(service.advance(state.run_id))
    assert state.status == 'awaiting_plan_approval'
    assert not state.findings


def test_final_rejection_returns_to_work_and_keeps_old_draft(service):
    rid = ready(service)
    run(service.advance(rid))
    service.decide(rid, 'final', decision(False, comment='리스크 근거를 보완해줘.'))
    state = run(service.advance(rid))
    assert state.status == 'awaiting_final_approval'
    assert state.revision == 2
    assert (service.store.root / rid / 'draft_r1.md').exists()
    assert (service.store.root / rid / 'draft_r2.md').exists()
    assert not (service.store.root / rid / 'report.md').exists()


def test_idempotent_decisions_and_conflicting_payload(service):
    state = run(service.create(request()))
    d = decision(decision_id='one')
    service.decide(state.run_id, 'plan', d)
    service.decide(state.run_id, 'plan', d)
    assert len([e for e in service.store.events(state.run_id) if e['kind'] == 'human_decision']) == 1
    with pytest.raises(Conflict):
        service.decide(state.run_id, 'plan', decision(False, decision_id='one', comment='다른 결정'))


@pytest.mark.parametrize('stage', ['final', 'wrong'])
def test_cannot_skip_approval_stages(service, stage):
    state = run(service.create(request()))
    with pytest.raises(Conflict):
        service.decide(state.run_id, stage, decision())


class ProblemBackend(MockBackend):
    """검증 결과에 따라 재조사·승인 경계가 달라지는지 확인한다."""
    def __init__(self, severity='blocking', repeat=True):
        super().__init__()
        self.collections = []
        self.severity, self.repeat = severity, repeat

    async def collect(self, state, selected):
        self.collections.append(selected)
        await super().collect(state, selected)

    async def verify(self, state, *, final):
        if not self.repeat and len(self.collections) > 1:
            return Verification()
        target = state.request.targets[0]
        return Verification(issues=[Issue(code='test_issue', detail='합성 검증 오류', severity=self.severity,
                            target_key=target.key, subtopic_ids=['profitability'], retryable=self.severity == 'blocking')])


def test_verification_routes_only_missing_work_back(service):
    backend = ProblemBackend(repeat=False)
    service.backend_factory = lambda mode: backend
    rid = ready(service)
    state = run(service.advance(rid))
    assert state.research_round == 2
    assert backend.collections[1] == {state.request.targets[0].key: ['profitability']}
    assert len(state.findings[state.request.targets[0].key]) == 4
    assert state.verification.issues == []


def test_blocking_issue_cannot_be_overridden_by_partial_ack(service):
    service.backend_factory = lambda mode: ProblemBackend()
    rid = ready(service)
    state = run(service.advance(rid))
    assert state.research_round == 2
    with pytest.raises(Conflict):
        service.decide(rid, 'final', decision(acknowledge_partial=True))
    assert not (service.store.root / rid / 'report.md').exists()


def test_warning_requires_explicit_acknowledgment(service):
    service.backend_factory = lambda mode: ProblemBackend(severity='warning')
    rid = ready(service)
    run(service.advance(rid))
    with pytest.raises(Conflict):
        service.decide(rid, 'final', decision())
    assert service.decide(rid, 'final', decision(acknowledge_partial=True)).status == 'completed'


def test_department_action_limit_stops_without_final_report(service):
    rid = ready(service, request(max_department_actions=2))
    state = run(service.advance(rid))
    assert state.status == 'budget_exhausted'
    assert state.usage['department_actions'] == 2
    assert not state.report


def test_backend_failure_keeps_partial_data_and_sanitizes_error(service):
    class Broken(MockBackend):
        async def verify(self, state, *, final):
            raise RuntimeError('sk-private-do-not-log')
    service.backend_factory = lambda mode: Broken()
    rid = ready(service)
    state = run(service.advance(rid))
    assert state.status == 'failed'
    assert state.findings
    assert 'sk-private' not in json.dumps(service.store.events(rid))
    assert 'sk-private' not in state.model_dump_json()


def test_two_targets_have_distinct_global_citations(service):
    req = request()
    second = req.targets[0].model_copy(update={'company': '두번째평가기업', 'corp_code': '88888888'})
    req = req.model_copy(update={'targets': [req.targets[0], second]})
    rid = ready(service, req)
    state = run(service.advance(rid))
    for target in req.targets:
        assert f'[{target.key}.S1]' in state.report
    assert len(state.findings) == 2


def test_unknown_evidence_and_cross_company_numbers_are_detected(service):
    rid = ready(service)
    state = run(service.advance(rid))
    key = state.request.targets[0].key
    state.findings[key][0]['evidence_ids'] = ['S999']
    state.findings[key][0]['context'] = {'corp_code': '00000000', 'year': 2025,
                                       'scope': 'consolidated', 'rcept_no': '20260101000000'}
    assert {'unknown_evidence', 'context_mismatch'} <= {i.code for i in audit_links(state)}


def test_duplicate_advance_is_not_executed_twice(service):
    class Slow(MockBackend):
        async def collect(self, state, selected):
            await asyncio.sleep(0.03)
            await super().collect(state, selected)
    service.backend_factory = lambda mode: Slow()
    rid = ready(service)
    async def concurrent():
        return await asyncio.gather(service.advance(rid), service.advance(rid), return_exceptions=True)
    results = run(concurrent())
    assert sum(isinstance(r, Conflict) for r in results) == 1
    assert service.store.get(rid).research_round == 1


def test_store_operation_unlocks_after_failure(service):
    state = run(service.create(request()))
    with pytest.raises(RuntimeError):
        with service.store.operation(state.run_id):
            raise RuntimeError('test')
    with service.store.operation(state.run_id):
        pass


def test_live_requires_explicit_enablement(service):
    with pytest.raises(Conflict):
        run(service.create(request(mode='live')))


def test_unknown_fields_and_duplicate_targets_are_rejected():
    original = request().model_dump()
    with pytest.raises(ValidationError):
        OfficeRequest.model_validate({**original, 'turns': 30})
    with pytest.raises(ValidationError):
        OfficeRequest.model_validate({**original, 'targets': original['targets'] * 2})


def test_observation_api_approval_and_report_boundaries(service):
    from fastapi.testclient import TestClient
    client = TestClient(create_app(service=service))
    assert client.get('/').status_code == 200
    assert client.get('/office.js').status_code == 200
    assert client.get('/api/office/health').json()['allow_live'] is False
    response = client.post('/api/office/runs', json=request().model_dump(mode='json'))
    assert response.status_code == 201
    rid = response.json()['run_id']
    root = '/api/office/runs/' + rid
    assert client.get(root + '/report?final=true').status_code == 409
    assert client.post(root + '/advance', json={}).status_code == 409
    assert client.post(root + '/decisions/plan', json=decision().model_dump()).status_code == 200
    assert client.post(root + '/advance', json={}).status_code == 202
    assert client.get(root).json()['status'] == 'awaiting_final_approval'
    assert client.get(root + '/report').status_code == 200
    assert client.get(root + '/report?final=true').status_code == 409
    assert client.post(root + '/decisions/final', json=decision().model_dump()).status_code == 200
    assert client.get(root + '/report?final=true').status_code == 200
    assert len(client.get(root + '/events').json()) > 10
    assert client.get('/api/office/runs/missing').status_code == 404


def test_cards_mode_runs_end_to_end_with_mock(service):
    """number_mode='cards': D 카드 등록 → Guard ② → F 카드 초안 → Guard ③ → 렌더링 보고서까지 모의로 끝까지 간다."""
    run_id = ready(service, request(number_mode='cards'))
    state = run(service.advance(run_id))
    assert state.status == 'awaiting_final_approval', state.error
    key = state.request.targets[0].key
    assert state.facts[key] and all(f['origin'] == 'source' for f in state.facts[key])
    assert state.statements[key][0]['location'].endswith('.q1#1')
    assert '{F1}' in state.statements[key][0]['text'] and state.quote_issues[key] == []
    assert '{F' in state.drafts[key]                     # Guard ③은 카드 번호 그대로의 초안을 본다
    for heading in ('### 1. 분석 범위', '### 3. 분석 및 해석', '### 5. 출처 및 계산 근거'):
        assert heading in state.report
    assert '{F' not in state.report and '10억 원' in state.report   # 1,000 백만원 → 10억 원
    assert all(g['python']['passed'] for g in state.guard_history[1:])


def test_approval_comment_is_not_feedback(service):
    state = run(service.create(request()))
    service.decide(state.run_id, 'plan', decision(comment='계획 승인, 진행'))
    assert service.store.get(state.run_id).feedback == []
