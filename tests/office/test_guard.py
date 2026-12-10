"""실제 API 없이 세 Guard의 보완 성공·재실패·승인 차단과 판정 분리를 검증한다."""
import asyncio
from copy import deepcopy

import pytest
from sai_research_office.backends import MockBackend
from sai_research_office.models import Decision, Issue, OfficeRequest, Verification
from sai_research_office.service import OfficeService
from sai_research_office.store import RunStore, Conflict


def request(**options):
    """재무 정보가 없는 합성 요청을 만든다."""
    return OfficeRequest(request='합성 기업 재무 조사', targets=[dict(company='평가용가상기업',corp_code='99999999',
                         fiscal_year=2025,rcept_no='20260101000000')], **options)


class Faults(MockBackend):
    """지정 검증 지점만 실패시키고 각 실제 업무 호출 수를 기록한다."""
    def __init__(self, stage, failures):
        super().__init__()
        self.stage, self.failures = stage, failures
        self.plans = self.collections = self.writes = self.checks = 0

    async def _plan_tools(self, state):
        self.plans += 1
        result = await super()._plan_tools(state)
        if self.stage == 'plan' and self.plans <= self.failures:
            next(iter(result.values()))['years'] = [2024]
        return result

    async def collect(self, state, selected):
        self.collections += 1
        await super().collect(state, selected)

    async def write(self, state):
        self.writes += 1
        return await super().write(state)

    async def verify(self, state, *, final):
        if ('report' if final else 'collection') == self.stage:
            self.checks += 1
            if self.checks <= self.failures:
                return Verification(issues=[Issue(code='synthetic_mismatch',severity='blocking',detail='합성 수치 불일치')])
        return Verification()


@pytest.mark.parametrize('stage', ['plan','collection','report'])
@pytest.mark.parametrize('failures', [1, 2])
def test_guard_returns_only_to_previous_work_once(tmp_path, stage, failures):
    backend = Faults(stage, failures)
    service = OfficeService(RunStore(tmp_path), lambda mode: backend)
    async def check():
        state = await service.create(request())
        if state.status == 'awaiting_plan_approval':
            service.decide(state.run_id,'plan',Decision(actor='사람',approve=True))
            state = await service.advance(state.run_id)
        entries = [g for g in state.guard_history if g['stage'] == stage]
        assert len(entries) == 2
        assert entries[0]['passed'] is False
        assert entries[1]['passed'] is (failures == 1)
        assert state.guard_retries[f'r1:{stage}'] == 1
        assert entries[0]['artifact'] is not entries[1]['artifact']
        counts = {'plan':backend.plans, 'collection':backend.collections, 'report':backend.writes}
        assert counts[stage] == 2
        if failures == 1:
            assert state.status == 'awaiting_final_approval', state.error
        else:
            assert state.status == 'guard_failed'
            assert not (service.store.root/state.run_id/'report.md').exists()
            with pytest.raises(Conflict):
                service.decide(state.run_id,'final',Decision(actor='사람',approve=True,acknowledge_partial=True))
            with pytest.raises(Conflict):
                await service.advance(state.run_id)
            if stage == 'plan': assert backend.collections == 0
            if stage == 'collection': assert backend.writes == 0
        restored = RunStore(tmp_path).get(state.run_id)
        assert restored.guard_retries == state.guard_retries
        assert restored.guard_history == state.guard_history
    asyncio.run(check())


def test_llm_failure_is_logged_separately_from_python(tmp_path, monkeypatch):
    from sai_research_office.agents import AgentRuntime
    calls = []
    async def review(self, aid, phase, material):
        calls.append(phase)
        return {'speech':'합성 의미 검토','issues':[{'code':'intent_missing','detail':'요구사항 누락',
                'severity':'blocking'}] if phase=='guard_plan' else [],'questions':[],'evidence_ids':[]}
    monkeypatch.setattr(AgentRuntime,'review',review)
    service=OfficeService(RunStore(tmp_path))
    state=asyncio.run(service.create(request()))
    assert state.status=='guard_failed'
    assert all(g['python']['passed'] for g in state.guard_history)
    assert all(g['llm']['passed'] is False for g in state.guard_history)
    assert calls==['guard_plan','guard_plan']


def test_disabling_extra_guard_keeps_mandatory_python_checks(tmp_path, monkeypatch):
    from sai_research_office.agents import AgentRuntime
    async def forbidden(*args, **kwargs):
        raise AssertionError('추가 LLM Guard가 꺼져 있습니다.')
    monkeypatch.setattr(AgentRuntime,'review',forbidden)
    service=OfficeService(RunStore(tmp_path),lambda mode:Faults('plan',2))
    state=asyncio.run(service.create(request(agent_guard_enabled=False)))
    assert state.status=='guard_failed'
    assert all(not g['python']['passed'] and not g['llm']['executed'] for g in state.guard_history)


def test_five_ai_only_and_human_still_controls_approval(tmp_path):
    service=OfficeService(RunStore(tmp_path))
    state=asyncio.run(service.create(request()))
    assert set(state.agent_states)==set('BCDEF')
    assert {m['agent_id'] for m in state.meetings[0]['transcript']}==set('BCDEF')
    assert state.organization['human_manager']=='A'
    assert state.status=='awaiting_plan_approval' and not state.findings
    assert not state.decisions


def test_legacy_runs_remain_readable_but_cannot_be_reinterpreted(tmp_path):
    service=OfficeService(RunStore(tmp_path))
    state=asyncio.run(service.create(request()))
    state.organization.pop('version')
    service.store.save(state)
    assert service.store.get(state.run_id).status=='awaiting_plan_approval'
    with pytest.raises(Conflict,match='조회만'):
        service.decide(state.run_id,'plan',Decision(actor='사람',approve=True))
