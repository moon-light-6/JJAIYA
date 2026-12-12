"""유료 API 없이 실제 모델 호출 인터페이스·5명 조직·사람 권한을 검증한다."""
import asyncio
import json
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / 'src'), str(Path(__file__).resolve().parents[2])]

from ai_world.aiworld24.organization_engine import OrganizationEngine, OrganizationPermissionError
from fin_research.llm.agent_scope import CURRENT_AGENT
from sai_research_office.agents import AgentRuntime, OfficeBudget
from sai_research_office.backends import LiveBackend, MockBackend
from sai_research_office.models import Decision, HumanContribution, OfficeRequest, OfficeRun
from sai_research_office.service import OfficeService
from sai_research_office.store import Conflict, RunStore


def request(**changes):
    """실제 기업 자료와 무관한 합성 테스트 입력을 만든다."""
    return OfficeRequest(request='평가 기업을 조사해줘.', targets=[{
        'company': '평가용가상기업', 'corp_code': '99999999', 'fiscal_year': 2025,
        'rcept_no': '20260101000000', 'scope': 'consolidated'}], **changes)


class FakeToolsLive(LiveBackend):
    """조직의 모델 호출은 실제 인터페이스를 쓰고 외부 재무 도구만 합성 대역으로 바꾼다."""
    async def _collect_tools(self, state, selected):
        return await MockBackend._collect_tools(self, state, selected)

    async def _verify_numbers(self, state, *, final):
        return await MockBackend._verify_numbers(self, state, final=final)

    async def _write_tools(self, state):
        return await MockBackend._write_tools(self, state)


@pytest.fixture
def provider(monkeypatch):
    """신원·입력·콜백을 기록하는 LangChain 가짜 모델을 주입한다."""
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage
    from fin_research.llm import router
    records, behavior = [], {}

    def factory(name, **kwargs):
        scope = CURRENT_AGENT.get()
        assert scope is not None and scope.agent_id != 'A'
        context = json.loads(scope.instructions.split('\n', 1)[1])
        aid, phase = scope.agent_id, context['phase']
        record = {'agent_id': aid, 'model_key': name, 'context': context, 'messages': []}
        records.append(record)
        reply = {'speech': f'가짜 모델의 {aid} 발언: 전달받은 자료를 확인했습니다.',
                 'questions': [], 'evidence_ids': []}
        if 'evidence_ids' in behavior:
            reply['evidence_ids'] = behavior['evidence_ids']
        if behavior.get('receipt_as_evidence') and aid == 'D' and phase == 'meeting':
            if not context['material'].get('response_validation_feedback'):
                reply['evidence_ids'] = [context['targets'][0]['rcept_no']]
        if behavior.get('bad_citation'):
            reply['speech'] += ' [S999]'
        if behavior.get('human_question') and phase in ('meeting','meeting_summary') and aid == 'F':
            reply['questions'] = [{'to': 'A', 'text': '분석 범위를 확인해 주세요.'}]
        if phase == 'assign_research':
            tasks = context['material']['tasks']
            reply['assignments'] = [{'task_id': t['task_id'], 'worker': 'HI'[i % 2]} for i, t in enumerate(tasks)]
            if behavior.get('bad_assignment'):
                reply['assignments'] = []
        if phase in ('guard_plan', 'guard_collection', 'guard_report', 'meeting_research_recommendations'):
            reply['issues'] = []
            if phase == 'meeting_research_recommendations' and behavior.get('retry_once'):
                behavior['retry_once'] = False
                key = next(iter(context['material']['plans']))
                reply['issues'] = [{'code': 'meeting_missing_source', 'detail': '수익성 근거를 추가 확인하세요.',
                                   'target_key': key, 'subtopic_ids': ['profitability'], 'retryable': True}]
        if phase == 'meeting_research_recommendations' and behavior.get('out_of_scope_recommendation'):
            reply['issues'] = [{'code': 'x', 'detail': '범위 밖 권고', 'subtopic_ids': ['unknown_topic']}]
        if phase == 'research_report' and behavior.get('wrong_report'):
            fixed = 'correction_request' in context['material']
            reply['speech'] = f"{aid} {'정정된 보고' if fixed else '틀린 기준 표기'}"
        if phase == 'select_scope':
            reply = {'company_mentions': [], 'explicit_years': [], 'recent_n_years': None, 'focus': [],
                     'only_subtopics': behavior.get('only_subtopics', [])}
        if phase == 'build_plan':
            target = context['targets'][0]
            reply = {'objective': '합성 기업의 재무 분석', 'subtopics': [
                {'id': topic, 'questions': [f"{target['company']}의 2025년 {topic} 원인은?",
                                           f"{target['company']}의 2025년 {topic} 근거는?"], 'metrics': []}
                for topic in ('profitability', 'stability', 'cashflow', 'risk')]}
        if phase == 'allocate_token_budget':
            reply = context['material']['budget_proposal']
        class Capture(FakeMessagesListChatModel):
            def _generate(self, messages, stop=None, run_manager=None, **options):
                record['messages'].append([(m.type, m.content) for m in messages])
                if behavior.get('network_failure'):
                    raise RuntimeError('합성 공급자 장애')
                return super()._generate(messages, stop=stop, run_manager=run_manager, **options)
        replies = [reply]
        if phase == 'build_plan' and behavior.get('plan_format_retries'):
            # 실제 실패처럼 첫 두 초안에는 지원하지 않는 비율 증감 계산이 섞인다.
            replies = [json.loads(json.dumps(reply)), json.loads(json.dumps(reply)), reply]
            replies[0]['subtopics'][0]['changes'] = [{'metric':'영업이익률','operation':'difference'}]
            replies[1]['subtopics'][0]['changes'] = [{'metric':'operating_margin','operation':'difference'}]
        usage = ({'input_tokens':5000,'output_tokens':800,'total_tokens':5800}
                 if behavior.get('realistic_usage') else {'input_tokens':10,'output_tokens':5,'total_tokens':15})
        return Capture(responses=[AIMessage(json.dumps(item, ensure_ascii=False),
            usage_metadata=usage) for item in replies],
            callbacks=kwargs.get('callbacks'))
    monkeypatch.setattr(router, 'get_chat_model', factory)
    return records, behavior


def test_realistic_plan_retries_reach_allocation_and_human_approval(tmp_path, provider):
    """작은 가짜 사용량에 가려졌던 'B 정식 배분 전 한도 차단'을 재현해 방지한다."""
    records, behavior = provider
    behavior.update(plan_format_retries=True, realistic_usage=True)
    service = OfficeService(RunStore(tmp_path), lambda mode: FakeToolsLive(), allow_live=True)
    state = asyncio.run(service.create(request(mode='live')))
    assert state.status == 'awaiting_plan_approval', state.error
    assert state.token_budget.proposed_by == 'B'
    assert state.usage['total_tokens'] > 40000
    assert state.usage['total_tokens'] < state.request.max_total_tokens
    assert state.usage['final_verification_reserved_remaining'] == 160000
    assert state.usage['final_review_reserved_remaining'] == 80000
    assert not state.findings and not state.decisions  # 사람 승인 전 조사를 시작하지 않는다.
    plan_call = next(r for r in records if r['context']['phase'] == 'build_plan')
    assert len(plan_call['messages']) == 3
    assert len(plan_call['messages'][1]) == len(plan_call['messages'][2])
    assert any(r['context']['phase'] == 'allocate_token_budget' for r in records)
    service.decide(state.run_id, 'plan', Decision(actor='사람', approve=True))
    researched = asyncio.run(service.advance(state.run_id))
    assert researched.status == 'awaiting_final_approval', researched.error
    assert researched.findings and researched.drafts
    assert researched.usage['total_tokens'] <= researched.request.max_total_tokens


def test_five_models_speak_and_only_human_approves(tmp_path, provider):
    records, _ = provider
    service = OfficeService(RunStore(tmp_path), lambda mode: FakeToolsLive(), allow_live=True)
    async def check():
        state = await service.create(request(mode='live', agent_models={'D': 'claude'}))
        assert state.status == 'awaiting_plan_approval'
        first = state.meetings[0]
        assert {m['agent_id'] for m in first['transcript']} == set('BCDEF')
        assert len(first['transcript']) == 5
        assert not state.findings
        assert all(m['origin'] == 'live' for m in state.meetings)
        with pytest.raises(Conflict):
            await service.advance(state.run_id)
        service.decide(state.run_id, 'plan', Decision(actor='사람', approve=True))
        state = await service.advance(state.run_id)
        assert state.status == 'awaiting_final_approval', state.error
        assert len(state.meetings) >= 2
        assert all(s['completed_tasks'] > 0 for s in state.agent_states.values())
        assert set(state.agent_states) == set('BCDEF')
        assert state.usage['calls'] >= 15
        assert state.usage['total_tokens'] > 0
        assert CURRENT_AGENT.get() is None
        assert service.decide(state.run_id, 'final', Decision(actor='사람', approve=True)).status == 'completed'
    asyncio.run(check())
    assert {r['agent_id'] for r in records} == set('BCDEF')
    assert all(r['model_key'] == 'claude' for r in records if r['agent_id'] == 'D')
    assert all(r['messages'] and r['messages'][0][0][0] == 'system' for r in records)


def test_meeting_request_does_not_repeat_already_completed_questions(tmp_path, provider):
    _, behavior = provider
    behavior['retry_once'] = True
    service = OfficeService(RunStore(tmp_path), lambda mode: FakeToolsLive(), allow_live=True)
    async def check():
        state = await service.create(request(mode='live'))
        service.decide(state.run_id, 'plan', Decision(actor='사람', approve=True))
        state = await service.advance(state.run_id)
        assert state.status == 'awaiting_final_approval', state.error
        assert state.research_round == 1
        repeated = [e for e in service.store.events(state.run_id) if e['kind'] == 'research_requested']
        assert repeated == []
        assert any(i.code == 'meeting_missing_source' and not i.retryable for i in state.verification.issues)
        reports = [r for r in state.department_reports if r['agent_id'] == 'C']
        assert all(r['worker_reports'] for r in reports)
    asyncio.run(check())


def test_rejected_report_is_rewritten_even_without_new_research(tmp_path, provider):
    """다시 조회할 숫자가 없어도 C가 보고를 정정해야 Guard 재검증을 통과할 수 있다."""
    _, behavior = provider
    behavior['wrong_report'] = True
    from sai_research_office.models import Issue

    class RejectOnce(FakeToolsLive):
        """첫 수집 검증에서만 코드 검사 오류를 낸다."""
        async def _verify_numbers(self, state, *, final):
            result = await super()._verify_numbers(state, final=final)
            if not final and not state.guard_retries:
                result.issues.append(Issue(code='fact_source_missing', detail='보고의 출처를 확인하지 못했습니다.',
                    severity='blocking', target_key=state.request.targets[0].key,
                    subtopic_ids=['profitability'], retryable=True))
            return result

    service = OfficeService(RunStore(tmp_path), lambda mode: RejectOnce(), allow_live=True)
    async def check():
        state = await service.create(request(mode='live'))
        service.decide(state.run_id, 'plan', Decision(actor='사람', approve=True))
        state = await service.advance(state.run_id)
        assert state.status == 'awaiting_final_approval', state.error
        events = service.store.events(state.run_id)
        assert [e['passed'] for e in events if e['kind'] == 'guard_checked' and e['stage'] == 'collection'][:2] == [False, True]
        assert any(e['kind'] == 'research_skipped' and e['agent_id'] == 'C' for e in events)
        corrected = [w for r in state.department_reports for w in r.get('worker_reports', []) if w.get('correction')]
        assert any(w['agent_id'] == 'C' and '정정된 보고' in w['speech'] for w in corrected)
    asyncio.run(check())


def test_unusable_meeting_reply_does_not_stop_the_run(tmp_path, provider):
    """중간 회의는 권고 단계라 답변을 처리하지 못해도 보고서까지 진행하고 사실을 남긴다."""
    _, behavior = provider
    behavior['out_of_scope_recommendation'] = True
    service = OfficeService(RunStore(tmp_path), lambda mode: FakeToolsLive(), allow_live=True)
    async def check():
        state = await service.create(request(mode='live'))
        service.decide(state.run_id, 'plan', Decision(actor='사람', approve=True))
        state = await service.advance(state.run_id)
        assert state.status == 'awaiting_final_approval', state.error
        assert any(e['kind'] == 'meeting_failed' for e in service.store.events(state.run_id))
        assert any(i.code == 'meeting_unavailable' and i.severity == 'warning' for i in state.verification.issues)
    asyncio.run(check())


def test_material_sent_to_models_drops_duplicated_data():
    """검색 이력·중복 인용·일치한 주장은 AI 호출에 반복해서 싣지 않는다."""
    from sai_research_office.departments import material, overview
    from sai_research_office.models import Verification
    state = OfficeRun(request=request(mode='live'))
    key = state.request.targets[0].key
    state.findings = {key: [{'subtopic_id': 'profitability', 'status': 'draft', 'summary': '요약 [S1]',
        'evidence_ids': ['S1'], 'limitations': [], 'sources': [{'quote': 'DUPLICATE'}], 'question_results': [
            {'question': '질문', 'status': 'draft', 'search_memory': {'queries': ['HISTORY']},
             'numbers': [{'metric': 'revenue', 'value': '1', 'unit': '원', 'source_ids': ['S1'], 'context': {}}]}]}]}
    state.evidences = {key: [{'evidence_id': 'S1', 'source_file': 'f', 'chunk_id': 'c', 'text': 'ORIGINAL'}]}
    state.verification = Verification(details={key: {'claims': [{'id': 'C1', 'text': 'MATCHED'}, {'id': 'C2', 'text': 'WRONG'}],
        'verdicts': [{'claim_id': 'C1', 'label': 'match'}, {'claim_id': 'C2', 'label': 'mismatch'}]}})
    state.findings[key][0]['limitations'] = ['S2의 표제를 추가 확인']
    state.evidences[key].append({'evidence_id': 'S2', 'source_file': 'f', 'chunk_id': 'd', 'text': 'ONLY-IN-LIMITATION'})
    sent = json.dumps(material(state), ensure_ascii=False)
    assert 'ONLY-IN-LIMITATION' in sent
    assert 'ORIGINAL' in sent and 'WRONG' in sent and 'revenue' in sent
    assert not any(word in sent for word in ('DUPLICATE', 'HISTORY', 'MATCHED'))
    assert 'ORIGINAL' not in json.dumps(overview(state), ensure_ascii=False)


def test_report_body_does_not_copy_verification_records():
    """지적문은 내부 기록이라 본문에는 안내만 넣고, 전문은 보고서 끝 목록에 둔다."""
    from sai_research_office.backends import REPORT_NOTE_POINTER, report_notes
    from sai_research_office.models import Issue
    issues = [Issue(code='research_incomplete', detail='profitability: partial', subtopic_ids=['profitability']),
              Issue(code='b', detail='DB 100원, 주장 200원', subtopic_ids=['profitability'])]
    assert report_notes(issues, 'profitability') == [REPORT_NOTE_POINTER]
    assert report_notes(issues, 'stability') == []


def test_mistake_only_in_agent_speech_is_a_warning():
    """발언 속 실수는 기록만 하고, 조사 결과의 실수와 코드가 판정한 불일치는 계속 차단한다."""
    from sai_research_office.backends import report_notes
    from sai_research_office.models import Issue
    from sai_research_office.retry_policy import normalize_issue
    state = OfficeRun(request=request(mode='live'))
    def judged(code='REPORT_CONTRADICTS_SOURCE', **changes):
        return normalize_issue(state, Issue(code=code, detail='발언 오류', severity='blocking',
                                            category='actual_error', retryable=True, **changes), 'report')
    speech = judged(found_in='agent_statement')
    assert (speech.severity, speech.retryable) == ('warning', False)
    assert report_notes([speech], 'profitability') == []
    assert judged().severity == 'blocking'
    assert judged(code='verdict_mismatch', found_in='agent_statement').severity == 'blocking'


def test_personal_memory_is_not_automatically_shared(provider):
    records, _ = provider
    state = OfficeRun(request=request(mode='live'))
    state.agent_states['F'] = {'status': 'standby', 'completed_tasks': 0,
                              'memory': [{'kind': 'private', 'text': 'PRIVATE-F-ONLY'}]}
    runtime = AgentRuntime(state, lambda *a, **k: None, OfficeBudget(max_llm_calls=30))
    asyncio.run(runtime.meeting('privacy', {}))
    assert 'PRIVATE-F-ONLY' in json.dumps(next(r['context'] for r in records if r['agent_id'] == 'F'))
    assert all('PRIVATE-F-ONLY' not in json.dumps(r['context']) for r in records if r['agent_id'] != 'F')
    assert any(r['context']['material'].get('transcript') for r in records if r['agent_id'] == 'B')


def test_human_questions_are_never_answered_by_an_ai_manager(tmp_path, provider):
    records, behavior = provider
    behavior['human_question'] = True
    service = OfficeService(RunStore(tmp_path), lambda mode: FakeToolsLive(), allow_live=True)
    async def check():
        state = await service.create(request(mode='live'))
        assert any(e['kind'] == 'human_question' and e['to'] == 'A' for e in service.store.events(state.run_id))
        message = HumanContribution(actor='사람 총괄', recipient='F', text='2025년 연결 기준으로 진행하세요.')
        state = await service.human_message(state.run_id, message)
        assert state.status == 'awaiting_plan_approval'
        assert state.human_messages[message.message_id]['actor'] == '사람 총괄'
        assert all(r['agent_id'] != 'A' for r in records)
        restored = OfficeService(RunStore(tmp_path), lambda mode: FakeToolsLive(), allow_live=True)
        assert restored.store.get(state.run_id).agent_states['F']['memory']
    asyncio.run(check())


def test_legacy_agent_configuration_cannot_start_new_work(tmp_path):
    service = OfficeService(RunStore(tmp_path))
    with pytest.raises(Conflict, match='B~F'):
        asyncio.run(service.create(request(agent_models={'G': 'small'})))


@pytest.mark.parametrize('failure', [False, True])
def test_failed_and_successful_calls_both_consume_budget(tmp_path, provider, failure):
    _, behavior = provider
    behavior['network_failure'] = failure
    service = OfficeService(RunStore(tmp_path), lambda mode: FakeToolsLive(), allow_live=True)
    state = asyncio.run(service.create(request(mode='live', max_llm_calls=1)))
    assert state.usage['calls'] == 1
    assert state.status == ('failed' if failure else 'budget_exhausted')
    assert not state.findings


def test_no_ai_configuration_for_human():
    with pytest.raises(ValidationError):
        request(agent_models={'A': 'large'})
    runtime = AgentRuntime(OfficeRun(request=request()), lambda *a, **k: None)
    with pytest.raises(OrganizationPermissionError):
        runtime.model_key('A')


def test_cross_department_and_duplicate_assignments_are_rejected():
    runtime = AgentRuntime(OfficeRun(request=request()), lambda *a, **k: None)
    with pytest.raises(OrganizationPermissionError):
        runtime.engine.validate_assignments('research', [{'task_id': 'x', 'worker': 'J'}], ['x'])
    with pytest.raises(OrganizationPermissionError):
        runtime.engine.validate_assignments('research', [{'task_id': 'x', 'worker': 'H'}] * 2, ['x'])


def test_followup_limit_and_routing_to_actual_recipient():
    state, events = {}, []
    engine = OrganizationEngine({'one': 'B'}, {'F': 'one', 'G': 'one', 'B': 'one'}, 'A', state,
                                lambda kind, **data: events.append((kind, data)))
    asked = []
    async def ask(aid, phase, data):
        asked.append((aid, phase))
        return {'speech': aid, 'evidence_ids': [], 'questions':
                [{'to': 'G', 'text': '근거는?'}, {'to': 'A', 'text': '승인할까요?'}] if aid == 'F' else []}
    transcript = asyncio.run(engine.meeting('routing', ask, {}, max_followups=1))
    assert asked[-1] == ('G', 'meeting_reply')
    assert transcript[-1]['reply_to'] == 'F'
    assert all(aid != 'A' for aid, _ in asked)
    assert any(kind == 'human_question' for kind, _ in events)


@pytest.mark.parametrize('class_name,expected', [
    ('ChatAnthropic', {'method': 'function_calling'}),
    ('ChatGoogleGenerativeAI', {'method': 'json_schema'}),
    ('OtherModel', {'method': 'json_schema', 'strict': True}),
])
def test_structured_tools_keep_agent_prompt_and_provider_method(class_name, expected):
    from langchain_core.prompts import ChatPromptTemplate
    from langchain_core.runnables import RunnableLambda
    from fin_research.llm.agent_scope import AgentScope, ScopedModel
    from fin_research.llm.client import structured
    received, observed = [], []
    class Underlying:
        def with_structured_output(self, schema, **kwargs):
            assert kwargs == {**expected,'include_raw':True}  # 종료 상태를 검사해도 공급자별 구조화 방식은 유지한다.
            def apply(messages):
                received.extend(messages)
                return {'answer': '합성 결과'}
            return RunnableLambda(apply)
    base = type(class_name, (Underlying,), {})()
    scope = AgentScope('H', 'small', 'H 전용 시스템 지시', lambda *args: observed.append(args))
    model = ScopedModel(base, scope, 'loop_planner')
    chain = ChatPromptTemplate.from_messages([('human', '{question}')]) | structured(model, dict)
    assert chain.invoke({'question': '자료를 찾아줘'}) == {'answer': '합성 결과'}
    assert received[0].content == 'H 전용 시스템 지시'
    assert observed[0][:2] == ('H', 'loop_planner')


def test_human_dialogue_api_does_not_change_approval_authority(tmp_path):
    from fastapi.testclient import TestClient
    from sai_research_office.api import create_app
    service = OfficeService(RunStore(tmp_path))
    client = TestClient(create_app(service=service))
    state = client.post('/api/office/runs', json=request().model_dump()).json()
    message = HumanContribution(actor='실제 사람 입력', recipient='B', text='조사 범위를 설명해줘.')
    root = '/api/office/runs/' + state['run_id']
    response = client.post(root + '/messages', json=message.model_dump())
    assert response.status_code == 200
    assert response.json()['status'] == 'awaiting_plan_approval'
    assert not response.json()['decisions']
    first_calls = response.json()['usage']['mock_agent_calls']
    assert client.post(root + '/messages', json=message.model_dump()).json()['usage']['mock_agent_calls'] == first_calls
    assert client.post(root + '/advance', json={}).status_code == 409


def test_unknown_citation_in_speech_is_not_published(tmp_path, provider):
    _, behavior = provider
    behavior['bad_citation'] = True
    service = OfficeService(RunStore(tmp_path), lambda mode: FakeToolsLive(), allow_live=True)
    state = asyncio.run(service.create(request(mode='live')))
    # 없는 출처를 인용한 발언은 전달하지 않는다. 실행은 이어지고 AI 검토를 못 한 사실을 경고로 남긴다.
    assert state.status == 'awaiting_plan_approval', state.error
    assert not state.meetings
    assert not any(e['kind'] == 'agent_message' for e in service.store.events(state.run_id))
    assert [i.code for i in state.verification.issues] == ['review_unavailable']


def test_first_meeting_is_observable_before_plan_completes(tmp_path):
    async def check():
        entered, release = asyncio.Event(), asyncio.Event()
        class SlowPlan(MockBackend):
            async def _plan_tools(self, state):
                entered.set()
                await release.wait()
                return await super()._plan_tools(state)
        service = OfficeService(RunStore(tmp_path), lambda mode: SlowPlan())
        state = service.register_request(request())
        assert state.status == 'planning' and not state.agent_states
        task = asyncio.create_task(service.prepare_plan(state.run_id))
        await entered.wait()
        snapshot = service.store.get(state.run_id)
        assert snapshot.status == 'planning'
        assert len(snapshot.meetings[0]['transcript']) == 5
        assert snapshot.agent_states['B']['status'] == 'working'
        assert not snapshot.findings
        release.set()
        assert (await task).status == 'awaiting_plan_approval'
    asyncio.run(check())


def test_new_scope_selection_reaches_office_brief_without_changing_target(tmp_path, provider):
    """원격 Clarify의 항목 선택을 Office의 B 계획에 연결하고 사람이 지정한 기업·공시는 유지한다."""
    _, behavior = provider
    behavior['only_subtopics'] = ['stability']
    service = OfficeService(RunStore(tmp_path), lambda mode: FakeToolsLive(), allow_live=True)
    state = asyncio.run(service.create(request(mode='live')))
    assert state.status == 'awaiting_plan_approval', state.error
    target = state.request.targets[0]
    plan = state.plans[target.key]
    assert [s['id'] for s in plan['subtopics']] == ['stability']
    assert plan['corp_code'] == target.corp_code and plan['years'] == [target.fiscal_year]
    assert plan['focus'] == [state.request.request]


def test_plan_guard_receives_plan_only_scope_before_any_collection(tmp_path, provider):
    """실제 모델 호출 인터페이스에 수집 전 계획 검토 계약과 승인 후 수집 경로가 전달되는지 검사한다."""
    records, _ = provider
    service = OfficeService(RunStore(tmp_path), lambda mode: FakeToolsLive(), allow_live=True)
    state = asyncio.run(service.create(request(mode='live')))
    assert state.status == 'awaiting_plan_approval', state.error
    assert not state.findings and not state.evidences
    reviews = [r for r in records if r['agent_id'] == 'E' and r['context']['phase'] == 'guard_plan']
    assert len(reviews) == 1
    context = reviews[0]['context']
    assert context['review_scope']['stage'] == '계획·업무 명령 검증 / 자료 수집 전'
    material = context['material']
    assert material['validation_stage'] == 'plan_before_collection'
    assert material['python_check_result']['issues'] == []
    assert material['collection_plan']['timing'] == '사람의 계획 승인 후 실행'
    assert any('자료 수집 전' in content for kind, content in reviews[0]['messages'][0] if kind == 'system')


@pytest.mark.parametrize('unknown', [False, True])
def test_document_report_accepts_many_real_sources_but_rejects_unknown_ids(provider, unknown):
    """실제 장애처럼 30개 초과 출처를 반환해도 정상 장부 ID는 보존하고 없는 ID는 차단한다."""
    records, behavior = provider
    state = OfficeRun(request=request(mode='live'))
    ids = [f'S{i}' for i in range(1, 36)]
    state.evidences[state.request.targets[0].key] = [{'evidence_id': eid} for eid in ids]
    behavior['evidence_ids'] = ids + ['S1'] + (['S999'] if unknown else [])
    runtime = AgentRuntime(state, lambda *a, **k: None, OfficeBudget(max_llm_calls=5))
    if unknown:
        with pytest.raises(OrganizationPermissionError, match='근거 ID'):
            asyncio.run(runtime.note('D', 'research_report', {}))
    else:
        report = asyncio.run(runtime.note('D', 'research_report', {}))
        assert report['evidence_ids'] == ids
        assert state.agent_states['D']['completed_tasks'] == 1
    assert len(records) == (2 if unknown else 1)  # 정상 출처 개수는 재시도하지 않고 없는 출처만 한 번 교정한다.


def test_receipt_number_is_corrected_locally_before_publishing_planning_speech(tmp_path, provider):
    """실제 장애 응답처럼 접수번호를 근거로 쓰면 D만 교정하고 계획 전체를 다시 실행하지 않는다."""
    records, behavior = provider
    behavior['receipt_as_evidence'] = True
    service = OfficeService(RunStore(tmp_path), lambda mode: FakeToolsLive(), allow_live=True)
    state = asyncio.run(service.create(request(mode='live')))
    assert state.status == 'awaiting_plan_approval', state.error
    assert not state.guard_retries and not state.evidences
    rejected = [e for e in service.store.events(state.run_id) if e['kind'] == 'agent_response_rejected']
    assert len(rejected) == 1 and '공시 접수번호' in rejected[0]['reason']
    d = [r for r in records if r['agent_id'] == 'D' and r['context']['phase'] == 'meeting']
    assert len(d) == 2
    assert '자료 수집 전' in d[0]['context']['workflow_scope']
    assert d[0]['context']['evidence_policy']['has_registered_evidence'] is False
    assert d[1]['context']['material']['response_validation_feedback']
    assert not any(m.get('kind') == 'rejected_model_output' for m in d[1]['context']['own_memory'])
    assert all(not m['evidence_ids'] for m in state.meetings[0]['transcript'])
