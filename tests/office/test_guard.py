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


class StaleError(MockBackend):
    """첫 수집 검증만 추출 오류를 내고, 재시도에서는 오류 없이 끝나는 Python 검사."""
    def __init__(self):
        super().__init__()
        self.numeric_checks = 0

    async def _verify_numbers(self, run, *, final):
        if final:
            return Verification()
        self.numeric_checks += 1
        if self.numeric_checks == 1:
            return Verification(issues=[Issue(code='verification_error',severity='blocking',
                                              detail='주장 추출·검증 중 오류가 남아 있습니다.')])
        return Verification()


def stale_copying_review(seen):
    """E가 이전 회차 기록에 있던 오류를 이번 결과처럼 그대로 옮겨 적는 모의 검토."""
    async def review(self, aid, phase, material):
        seen.append((phase, material))
        issues = []
        if phase == 'guard_collection':
            issues = [{'code':'verification_error','detail':'주장 추출·검증 중 오류가 남아 있습니다.','severity':'blocking'}]
        return {'speech':'합성 의미 검토','issues':issues,'questions':[],'evidence_ids':[]}
    return review


def test_llm_copy_of_python_issue_does_not_block_after_python_recovers(tmp_path, monkeypatch):
    from sai_research_office.agents import AgentRuntime
    seen = []
    monkeypatch.setattr(AgentRuntime,'review',stale_copying_review(seen))
    service = OfficeService(RunStore(tmp_path), lambda mode: StaleError())
    async def check():
        state = await service.create(request())
        service.decide(state.run_id,'plan',Decision(actor='사람',approve=True))
        return await service.advance(state.run_id)
    state = asyncio.run(check())
    collection = [g for g in state.guard_history if g['stage'] == 'collection']
    # 1차: Python이 실제 오류로 막는다. 2차: Python은 통과하고 E의 복사본은 막지 않는다.
    assert [g['python']['passed'] for g in collection] == [False, True]
    assert collection[1]['passed'] and collection[1]['llm']['passed']
    copied = collection[1]['llm']['review']['issues']
    assert [(i['code'], i['severity']) for i in copied] == [('verification_error', 'warning')]
    assert state.status == 'awaiting_final_approval', state.error
    # E가 받은 재시도 입력은 이전 회차 결과를 이름으로 구분한다
    retry = [m for phase, m in seen if phase == 'guard_collection'][1]
    assert retry['verification'] is None
    assert retry['previous_round_verification']['issues'][0]['code'] == 'verification_error'
    assert retry['numeric_verification']['issues'] == [] or all(
        i['code'] != 'verification_error' for i in retry['numeric_verification']['issues'])


def test_llm_semantic_error_still_blocks_collection(tmp_path, monkeypatch):
    from sai_research_office.agents import AgentRuntime
    async def review(self, aid, phase, material):
        issues = [{'code':'cause_unsupported','detail':'원인 설명이 근거와 다릅니다.','severity':'blocking'}] \
            if phase == 'guard_collection' else []
        return {'speech':'합성 의미 검토','issues':issues,'questions':[],'evidence_ids':[]}
    monkeypatch.setattr(AgentRuntime,'review',review)
    service = OfficeService(RunStore(tmp_path))
    async def check():
        state = await service.create(request())
        service.decide(state.run_id,'plan',Decision(actor='사람',approve=True))
        return await service.advance(state.run_id)
    state = asyncio.run(check())
    collection = [g for g in state.guard_history if g['stage'] == 'collection']
    assert len(collection) == 2 and all(g['python']['passed'] and g['llm']['passed'] is False for g in collection)
    assert state.status == 'guard_failed'


@pytest.mark.parametrize('stage,fields,blocks', [
    ('collection', {'artifact': 'input'}, False),
    ('collection', {'location': 'department_reports[C].speech'}, False),
    ('collection', {'location': 'department_reports[C, round 1].worker_reports.speech'}, False),
    ('collection', {'location': 'source_cards.S142'}, False),
    ('collection', {'location': 'cashflow 제한사항'}, True),
    ('collection', {'location': 'findings.risk'}, True),
    ('collection', {'artifact': 'findings', 'location': 'department_reports[C].speech'}, True),
    ('report', {'artifact': 'draft'}, True),
    ('report', {'artifact': 'findings'}, False),
    ('report', {'location': '수익성 / 확인하지 못한 내용'}, True),
    ('plan', {'artifact': 'plan'}, True),
    ('plan', {'artifact': 'draft'}, False),
])
def test_only_issues_on_this_stage_artifact_are_fixable(stage, fields, blocks):
    from sai_research_office.guard import fixable
    assert fixable(Issue(code='x', detail='합성', severity='blocking', **fields), stage) is blocks


def test_llm_issue_on_previous_round_report_does_not_block(tmp_path, monkeypatch):
    from sai_research_office.agents import AgentRuntime
    seen = []
    async def review(self, aid, phase, material):
        seen.append((phase, material))
        issues = []
        if phase == 'guard_collection':
            # 지난 회차 부서 발언의 옛 문구와, 이번 조사 결과의 실제 오류를 함께 낸다.
            issues = [{'code':'old_speech','detail':'C의 1차 보고 문구가 원문과 다릅니다.','severity':'blocking',
                       'location':'department_reports[C, round 1].worker_reports.speech'},
                      {'code':'speech_only','detail':'발언 문구 문제','severity':'blocking','artifact':'input'}]
        return {'speech':'합성 의미 검토','issues':issues,'questions':[],'evidence_ids':[]}
    monkeypatch.setattr(AgentRuntime,'review',review)
    # 첫 Python 검사를 실패시켜 2회차 재시도를 만든다.
    service = OfficeService(RunStore(tmp_path), lambda mode: StaleError())
    async def check():
        state = await service.create(request())
        service.decide(state.run_id,'plan',Decision(actor='사람',approve=True))
        return await service.advance(state.run_id)
    state = asyncio.run(check())
    collection = [g for g in state.guard_history if g['stage'] == 'collection']
    assert collection[1]['passed'] and collection[1]['llm']['passed']
    assert {i['severity'] for i in collection[1]['llm']['review']['issues']} == {'warning'}
    assert state.status == 'awaiting_final_approval', state.error
    # 재시도 입력에서 지난 회차 부서 보고는 따로 넘어간다.
    retry = [m for phase, m in seen if phase == 'guard_collection'][1]
    assert retry['department_reports'] and all(
        (r['revision'], r['round']) == (state.revision, collection[1]['round']) for r in retry['department_reports'])
    assert retry['previous_round_reports'] and all(
        r['round'] != collection[1]['round'] for r in retry['previous_round_reports'])
    assert 'artifact' in retry['review_rule']


def test_llm_issue_on_findings_still_blocks(tmp_path, monkeypatch):
    from sai_research_office.agents import AgentRuntime
    async def review(self, aid, phase, material):
        issues = [{'code':'cause_unsupported','detail':'원인 설명이 근거와 다릅니다.','severity':'blocking',
                   'artifact':'findings','location':'findings.cashflow'}] if phase == 'guard_collection' else []
        return {'speech':'합성 의미 검토','issues':issues,'questions':[],'evidence_ids':[]}
    monkeypatch.setattr(AgentRuntime,'review',review)
    service = OfficeService(RunStore(tmp_path))
    async def check():
        state = await service.create(request())
        service.decide(state.run_id,'plan',Decision(actor='사람',approve=True))
        return await service.advance(state.run_id)
    assert asyncio.run(check()).status == 'guard_failed'
