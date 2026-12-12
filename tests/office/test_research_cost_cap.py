
"""실제 실행 전 비용 상한: 마지막 라운드 질문 수, 계획의 주제당 질문 수, Office 설정 전달을 API 없이 검증한다."""
import asyncio
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from fin_research.research.multi_tool_adapter import make_tool_researcher
from fin_research.research.nodes.researcher import make_loop_researcher
from sai_research_office.backends import LiveBackend, MockBackend, researcher_options
from sai_research_office.guard import plan_checks
from sai_research_office.models import MAX_QUESTIONS_PER_TOPIC, Decision, OfficeRequest, OfficeRun
from sai_research_office.service import OfficeService
from sai_research_office.store import RunStore
from tests.test_research_merge_schedule import QUESTIONS, Search, fake_loop, run_node

TARGET = dict(company='평가용가상기업', corp_code='99999999', fiscal_year=2025, rcept_no='20260101000000')


def request(**options):
    return OfficeRequest(request='합성 기업 재무 조사', targets=[TARGET], **options)


# ---------------- 조사기 기본 상한 ----------------

def test_default_final_round_cap_is_regular_limit_plus_one():
    calls = []
    node = make_tool_researcher(search_tools=Search(), loop_fn=fake_loop(calls, lambda q: 'partial'), questions_per_subtopic=1)
    run_node(node, QUESTIONS, 1, max_rounds=1)
    assert calls == ['질문 1', '질문 2']  # 평소 1개 + 1
    calls.clear()
    node = make_tool_researcher(search_tools=Search(), loop_fn=fake_loop(calls, lambda q: 'partial'), questions_per_subtopic=2)
    run_node(node, QUESTIONS + ['질문 4'], 1, max_rounds=1)
    assert calls == ['질문 1', '질문 2', '질문 3']  # 평소 2개 + 1, 질문이 4개여도 3개까지만


def test_regular_round_is_not_affected_by_final_cap():
    calls = []
    node = make_tool_researcher(search_tools=Search(), loop_fn=fake_loop(calls, lambda q: 'partial'), questions_per_subtopic=1)
    run_node(node, QUESTIONS, 1, max_rounds=2)
    assert calls == ['질문 1']


@pytest.mark.parametrize('bad', [0, -1, '3', 1.5])
def test_invalid_final_round_limit_is_rejected(bad):
    with pytest.raises(ValueError):
        make_tool_researcher(search_tools=Search(), loop_fn=fake_loop([], lambda q: 'partial'), final_round_limit=bad)


def test_loop_researcher_forwards_final_round_limit():
    calls = []
    node = make_loop_researcher(search_tools=Search(), tool_loop_fn=fake_loop(calls, lambda q: 'partial'),
                                questions_per_subtopic=1, final_round_limit=3)
    run_node(node, QUESTIONS, 1, max_rounds=1)
    assert calls == QUESTIONS


# ---------------- Office 요청 설정 ----------------

def test_office_request_default_final_round_limit_and_validation():
    assert MAX_QUESTIONS_PER_TOPIC == 4
    assert request().final_round_limit == 3
    assert request(questions_per_topic=1).final_round_limit == 2
    assert request(questions_per_topic=2, final_round_questions_per_topic=4).final_round_limit == 4
    for options in (dict(questions_per_topic=3, final_round_questions_per_topic=2),  # 평소보다 작음
                    dict(final_round_questions_per_topic=0), dict(final_round_questions_per_topic=5),
                    dict(questions_per_topic=5)):
        with pytest.raises(ValidationError):
            request(**options)


def test_office_settings_match_researcher_settings_and_budget_limits_are_unchanged():
    run = OfficeRun(request=request(mode='live', questions_per_topic=2, loop_rounds=2, max_research_rounds=3,
                                    final_round_questions_per_topic=4))
    assert researcher_options(run) == {'questions_per_subtopic': 2, 'loop_rounds': 2, 'final_round_limit': 4}
    backend = LiveBackend()
    assert backend.config(run, run.request.targets[0])['configurable']['max_rounds'] == 3
    # 예산·실행 시간 한도는 기존 기본값과 대상 수 비례 규칙을 그대로 쓴다.
    defaults = request()
    assert (defaults.max_llm_calls, defaults.max_total_tokens, defaults.max_execution_seconds,
            defaults.max_department_actions) == (200, 800000, 1800, 80)  # 통합 브랜치의 80만 토큰·30분 기본값
    assert OfficeRun(request=defaults).limit('max_llm_calls') == 200


def test_live_collection_passes_request_settings_to_the_researcher(monkeypatch):
    """실제 수집 경로가 요청 설정을 조사기에 그대로 넘기는지 데이터 준비·조사기를 가짜로 바꿔 확인한다."""
    import fin_research.research.nodes.researcher as researcher_module
    from fin_research.research.nodes.brief import build_brief, load_template
    from sai_research_office.backends import clarified
    seen = {}

    def fake_make(**kwargs):
        seen.update(kwargs)
        async def node(inp, config):
            seen['max_rounds'] = config['configurable']['max_rounds']
            return {'findings': []}
        return node

    monkeypatch.setattr(researcher_module, 'make_loop_researcher', fake_make)
    run = OfficeRun(request=request(mode='live', questions_per_topic=1, final_round_questions_per_topic=3,
                                    max_research_rounds=3, loop_rounds=2))
    target = run.request.targets[0]
    run.plans[target.key] = build_brief(None, clarified(target, run.request.request), load_template()).model_dump(mode='json')
    backend = LiveBackend()
    backend.emit = lambda *args, **kwargs: None

    async def prepare(_target):
        return SimpleNamespace(search_tools=None, account_tool=None, xml_version=1)
    backend.prepare = prepare
    asyncio.run(backend._collect_tools(run, {target.key: ['profitability']}))
    assert (seen['questions_per_subtopic'], seen['loop_rounds'], seen['final_round_limit'], seen['max_rounds']) == (1, 2, 3, 3)


# ---------------- 경계 조건: 조사 라운드 수 · 계획 질문 4개 ----------------

Q4 = QUESTIONS + ['질문 4']
SKIP_NOTE = '마지막 라운드 질문 수 상한'


def run_rounds(rounds, **options):
    """Office 요청 설정 그대로 조사기를 만들고 rounds번 상위 라운드를 돈다."""
    req = request(max_research_rounds=rounds, **options)
    calls = []
    node = make_tool_researcher(search_tools=Search(), loop_fn=fake_loop(calls, lambda q: 'partial'),
                                questions_per_subtopic=req.questions_per_topic, final_round_limit=req.final_round_limit)
    finding = None
    for round_ in range(1, rounds + 1):
        finding = run_node(node, Q4, round_, previous=finding, max_rounds=rounds)
    return calls, finding


def test_final_round_limit_never_exceeds_plan_question_cap():
    for per_topic in range(1, MAX_QUESTIONS_PER_TOPIC + 1):
        limit = request(questions_per_topic=per_topic).final_round_limit
        assert per_topic <= limit <= MAX_QUESTIONS_PER_TOPIC
    assert request(questions_per_topic=4).final_round_limit == 4


def test_single_round_default_cap_runs_three_of_four_and_marks_the_skipped_question():
    calls, finding = run_rounds(1)
    assert calls == ['질문 1', '질문 2', '질문 3']
    skipped = finding.question_results[3]
    assert not skipped.attempts and skipped.status == 'insufficient_evidence'
    assert any(SKIP_NOTE in note and '3개' in note for note in skipped.limitations)
    assert any(SKIP_NOTE in note for note in finding.limitations)
    assert finding.status == 'partial'


def test_single_round_explicit_cap_four_runs_every_question():
    calls, finding = run_rounds(1, final_round_questions_per_topic=4)
    assert calls == Q4
    assert not any(SKIP_NOTE in note for note in finding.limitations)


def test_default_two_rounds_reach_every_question_without_skip_note():
    calls, finding = run_rounds(2)
    assert calls[:2] == ['질문 1', '질문 2'] and set(calls[2:]) == {'질문 3', '질문 4', '질문 1'}
    assert all(r.attempts for r in finding.question_results)
    assert not any(SKIP_NOTE in note for note in finding.limitations)


def test_skip_note_is_not_added_in_a_regular_round():
    calls = []
    node = make_tool_researcher(search_tools=Search(), loop_fn=fake_loop(calls, lambda q: 'partial'), questions_per_subtopic=2)
    finding = run_node(node, Q4, 1, max_rounds=2)
    assert calls == ['질문 1', '질문 2']
    assert not any(SKIP_NOTE in note for note in finding.limitations)


# ---------------- 계획 검증 ----------------

def plan_run(question_count):
    run = OfficeRun(request=request())
    target = run.request.targets[0]
    run.plans[target.key] = dict(company=target.company, corp_code=target.corp_code, years=[2025], scope=target.scope,
        objective='질문 수 검사', subtopics=[dict(id='profitability', title='수익성',
        questions=[f'{target.company} 2025년 질문 {n}' for n in range(question_count)])])
    return run


def test_plan_allows_up_to_four_questions_per_topic():
    assert not plan_checks(plan_run(MAX_QUESTIONS_PER_TOPIC)).issues
    issues = plan_checks(plan_run(MAX_QUESTIONS_PER_TOPIC + 1)).issues
    assert [(i.code, i.severity) for i in issues] == [('invalid_plan', 'blocking')]


class TooManyQuestions(MockBackend):
    """첫 계획만 주제당 질문을 5개 만들고, Guard가 되돌리면 정상 계획을 다시 만든다."""
    def __init__(self, failures):
        super().__init__()
        self.failures, self.plans = failures, 0

    async def _plan_tools(self, run):
        self.plans += 1
        result = await super()._plan_tools(run)
        if self.plans <= self.failures:
            topic = next(iter(result.values()))['subtopics'][0]
            topic['questions'] = [f'질문 {n}' for n in range(MAX_QUESTIONS_PER_TOPIC + 1)]
        return result


@pytest.mark.parametrize('failures,status', [(1, 'awaiting_plan_approval'), (2, 'guard_failed')])
def test_plan_guard_rejects_too_many_questions_before_human_approval(tmp_path, failures, status):
    backend = TooManyQuestions(failures)
    service = OfficeService(RunStore(tmp_path), lambda mode: backend)
    state = asyncio.run(service.create(request()))
    assert state.status == status
    plan_entries = [g for g in state.guard_history if g['stage'] == 'plan']
    assert plan_entries[0]['passed'] is False
    assert plan_entries[0]['python']['issues'][0]['code'] == 'invalid_plan'
    assert backend.plans == 2  # 한 번만 되돌리고 재실패는 중단한다
    if status == 'awaiting_plan_approval':
        # 템플릿이 코드로 고정해 넣는 점검 질문(sweep_questions)은 상한 계산에서 제외한다.
        from fin_research.research.state import Brief
        from sai_research_office.guard import planned_questions
        briefs = [Brief.model_validate(plan) for plan in state.plans.values()]
        assert all(len(planned_questions(t, brief)) <= MAX_QUESTIONS_PER_TOPIC
                   for brief in briefs for t in brief.subtopics)
        service.decide(state.run_id, 'plan', Decision(actor='사람', approve=True))


def test_template_sweep_questions_are_not_counted_toward_the_plan_cap():
    """통합 브랜치의 템플릿은 주제마다 점검 질문을 고정해 넣는다. 그 때문에 계획 Guard가 막히면 안 된다."""
    from fin_research.research.nodes.brief import build_brief, load_template
    from fin_research.research.state import Brief
    from sai_research_office.backends import clarified
    from sai_research_office.guard import planned_questions
    run = OfficeRun(request=request())
    target = run.request.targets[0]
    run.plans[target.key] = build_brief(None, clarified(target, run.request.request), load_template()).model_dump(mode='json')
    brief = Brief.model_validate(run.plans[target.key])
    assert any(len(t.questions) > MAX_QUESTIONS_PER_TOPIC for t in brief.subtopics)  # 점검 질문 포함 5개인 주제가 있다
    assert all(len(planned_questions(t, brief)) <= MAX_QUESTIONS_PER_TOPIC for t in brief.subtopics)
    assert not plan_checks(run).issues
    # B가 직접 쓴 질문이 상한을 넘으면 점검 질문과 별개로 막는다.
    brief.subtopics[0].questions += [f'{target.company} 추가 질문 {n}' for n in range(MAX_QUESTIONS_PER_TOPIC)]
    run.plans[target.key] = brief.model_dump(mode='json')
    assert [i.code for i in plan_checks(run).issues] == ['invalid_plan']
