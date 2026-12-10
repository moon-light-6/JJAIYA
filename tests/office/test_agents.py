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
        if phase == 'select_scope':
            reply = {'company_mentions': [], 'explicit_years': [], 'recent_n_years': None, 'focus': [],
                     'only_subtopics': behavior.get('only_subtopics', [])}
        if phase == 'build_plan':
            target = context['targets'][0]
            reply = {'objective': '합성 기업의 재무 분석', 'subtopics': [
                {'id': topic, 'questions': [f"{target['company']}의 2025년 {topic} 원인은?",
                                           f"{target['company']}의 2025년 {topic} 근거는?"], 'metrics': []}
                for topic in ('profitability', 'stability', 'cashflow', 'risk')]}
        class Capture(FakeMessagesListChatModel):
            def _generate(self, messages, stop=None, run_manager=None, **options):
                record['messages'].append([(m.type, m.content) for m in messages])
                if behavior.get('network_failure'):
                    raise RuntimeError('합성 공급자 장애')
                return super()._generate(messages, stop=stop, run_manager=run_manager, **options)
        return Capture(responses=[AIMessage(json.dumps(reply, ensure_ascii=False),
            usage_metadata={'input_tokens': 10, 'output_tokens': 5, 'total_tokens': 15})],
            callbacks=kwargs.get('callbacks'))
    monkeypatch.setattr(router, 'get_chat_model', factory)
    return records, behavior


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


def test_meeting_output_changes_next_research_tasks(tmp_path, provider):
    _, behavior = provider
    behavior['retry_once'] = True
    service = OfficeService(RunStore(tmp_path), lambda mode: FakeToolsLive(), allow_live=True)
    async def check():
        state = await service.create(request(mode='live'))
        service.decide(state.run_id, 'plan', Decision(actor='사람', approve=True))
        state = await service.advance(state.run_id)
        assert state.status == 'awaiting_final_approval', state.error
        assert state.research_round == 2
        repeated = [e for e in service.store.events(state.run_id) if e['kind'] == 'research_requested']
        assert repeated[0]['targets'] == {state.request.targets[0].key: ['profitability']}
        reports = [r for r in state.department_reports if r['agent_id'] == 'C']
        assert all(r['worker_reports'] for r in reports)
    asyncio.run(check())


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
            assert kwargs == expected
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
    assert state.status == 'guard_failed'
    assert not state.meetings
    assert not any(e['kind'] == 'agent_message' for e in service.store.events(state.run_id))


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
