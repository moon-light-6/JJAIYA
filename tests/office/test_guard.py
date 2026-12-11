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


def test_llm_objection_is_recorded_as_warning_and_does_not_block(tmp_path, monkeypatch):
    """AI 검토가 차단이라고 해도 경고로 남기고 사람 승인으로 넘긴다."""
    from sai_research_office.agents import AgentRuntime
    calls = []
    async def review(self, aid, phase, material):
        calls.append(phase)
        return {'speech':'합성 의미 검토','issues':[{'code':'intent_missing','detail':'요구사항 누락',
                'severity':'blocking'}] if phase=='guard_plan' else [],'questions':[],'evidence_ids':[]}
    monkeypatch.setattr(AgentRuntime,'review',review)
    service=OfficeService(RunStore(tmp_path))
    state=asyncio.run(service.create(request()))
    assert state.status=='awaiting_plan_approval'
    assert all(g['python']['passed'] and g['llm']['passed'] for g in state.guard_history)
    assert [(i['code'],i['severity']) for i in state.guard_history[0]['llm']['review']['issues']]==[('intent_missing','warning')]
    assert calls==['guard_plan']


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


def test_report_revision_gets_a_fresh_budget(tmp_path):
    """첫 작업이 한도를 거의 다 써도 사람이 요청한 보고서 보완은 새 한도로 진행한다."""
    async def finish(service, **extra):
        run = await service.create(request(**extra))
        service.decide(run.run_id, 'plan', Decision(actor='사람', approve=True))
        run = await service.advance(run.run_id)
        assert run.status == 'awaiting_final_approval', run.error
        return run

    async def check():
        used = (await finish(OfficeService(RunStore(tmp_path / 'probe')))).usage['department_actions']
        service = OfficeService(RunStore(tmp_path / 'tight'))
        run = await finish(service, max_department_actions=used)
        run = service.decide(run.run_id, 'final', Decision(actor='사람', approve=False, comment='근거를 보완해 주세요.'))
        assert run.limit('max_department_actions') == used * 2
        run = await service.advance(run.run_id)
        assert run.status == 'awaiting_final_approval', run.error
    asyncio.run(check())


def test_report_check_skips_tables_built_from_db_values():
    """검사 개수 상한이 코드가 만든 DB 표에 소모되지 않고 AI가 쓴 문장에 쓰이게 한다."""
    from sai_research_office.backends import narrative_only
    report = '\n'.join(['# 보고서', '## 분석 범위', '범위 설명', '## 재무제표 원문', '### 손익계산서',
                        '| 매출액 | 100 |', '## 검증된 수치 장부', '| F1 | 매출액 | 100원 |', '## 수익성',
                        '매출채권 합계는 82억원입니다 [S1].'])
    assert narrative_only(report) == '\n'.join(['# 보고서', '## 분석 범위', '범위 설명', '## 수익성',
                                                '매출채권 합계는 82억원입니다 [S1].'])


def test_limits_grow_with_the_number_of_companies():
    """한도는 기업 하나 기준이라 비교 분석이 중간에 한도 초과로 멈추지 않게 한다."""
    from sai_research_office.models import OfficeRun
    single = request(max_total_tokens=100, max_llm_calls=10, max_execution_seconds=60).model_dump()
    one = single['targets'][0]
    two = [one, {**one, 'company': '다른 회사', 'corp_code': '00000001', 'rcept_no': '20260101000002'}]
    run = OfficeRun(request=OfficeRequest(**{**single, 'targets': two}))
    assert (run.limit('max_total_tokens'), run.limit('max_llm_calls'), run.limit('max_execution_seconds')) == (200, 20, 120)


def test_mismatch_in_copied_research_memo_does_not_block():
    """코드가 그대로 붙인 조사 메모는 다시 써도 안 바뀌므로, 여기의 숫자 불일치는 경고로 남긴다."""
    from sai_research_office.backends import only_in_research_memo
    from sai_research_office.models import Issue, OfficeRun
    from sai_research_office.verification_policy import classify_issue
    report = '\n'.join(['## 수익성', '매출액은 100억원입니다.', '', '확인하지 못한 내용:', '- 매출원가 90억원의 원인',
                        '- 영업이익 5억원의 원인', '## 결론', '영업이익 7억원입니다.'])
    assert only_in_research_memo('매출원가 90억원의 원인', report)
    assert only_in_research_memo('영업이익 5억원의 원인', report)
    assert not only_in_research_memo('매출액은 100억원입니다.', report)
    assert not only_in_research_memo('영업이익 7억원입니다.', report)  # 다음 절은 메모가 아니다
    assert not only_in_research_memo('', report)
    issue = Issue(code='memo_mismatch', detail='불일치', category='review_required', severity='warning', retryable=False)
    checked = classify_issue(OfficeRun(request=request()), issue, 'report')
    assert (checked.severity, checked.retryable) == ('warning', False)


@pytest.mark.parametrize('phase,error', [
    ('guard_plan', 'format'),
    ('guard_collection', 'scope'),
    ('guard_collection', 'format'),
    ('research_report', 'format'),
    ('writing_report', 'format'),
    ('guard_report', 'scope'),
])
def test_unusable_ai_reply_is_skipped_and_run_continues(tmp_path, monkeypatch, phase, error):
    """AI의 발언·검토가 깨지거나 범위를 벗어나도 실행은 이어지고, 검토를 못 한 사실은 경고로 남는다."""
    from ai_world.aiworld24.organization_engine import OrganizationPermissionError
    from fin_research.llm.output_parser import OutputParseError
    from sai_research_office.agents import AgentRuntime
    original = AgentRuntime.ask

    async def ask(self, aid, current, material, *args, **kwargs):
        if current == phase:
            raise (OutputParseError('형식 오류', '') if error == 'format'
                   else OrganizationPermissionError('검토 결과의 주제가 승인 범위 밖입니다.'))
        return await original(self, aid, current, material, *args, **kwargs)

    monkeypatch.setattr(AgentRuntime, 'ask', ask)
    service = OfficeService(RunStore(tmp_path))
    async def check():
        run = await service.create(request())
        assert run.status == 'awaiting_plan_approval', run.error
        service.decide(run.run_id, 'plan', Decision(actor='사람', approve=True))
        run = await service.advance(run.run_id)
        assert run.status == 'awaiting_final_approval', run.error
        assert any(e['kind'] == 'agent_reply_skipped' and e['phase'] == phase
                   for e in service.store.events(run.run_id))
        if phase.startswith('guard_'):
            recorded = [i for g in run.guard_history for i in g['python']['issues'] if i['code'] == 'review_unavailable']
            assert recorded and all(i['severity'] == 'warning' for i in recorded)
    asyncio.run(check())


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
