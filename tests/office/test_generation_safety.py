"""외부 API 없이 공급자별 추론 제어·예산 예약·빈 응답 복구를 검증한다."""
import asyncio
from types import SimpleNamespace
import pytest
from pydantic import BaseModel
from langchain_core.messages import AIMessage,HumanMessage
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from fin_research.llm.generation_policy import configure,response_diagnostics,GenerationConfigurationError
from fin_research.llm.output_parser import GenerationOutputError,ainvoke_structured,invoke_structured,require_complete
from fin_research.llm.agent_scope import AgentScope,ScopedModel,agent_scope
from sai_research_office.token_budget import OfficeBudget,workload_plan,AgentBudgetExceeded


class Answer(BaseModel):
    """도구 호출과 일반 JSON 응답에 공통으로 사용할 최소 계약."""
    value: int


@pytest.mark.parametrize('provider,model,phase,field,expected', [
    ('anthropic','claude-haiku-5-5','research_report','thinking',{'type':'disabled'}),
    ('anthropic','claude-haiku-5-5','guard_report','thinking',{'type':'adaptive'}),
    ('anthropic','claude-sonnet-5-5','research_report','thinking',{'type':'between_tools'}),
    ('anthropic','claude-opus-5-5','research_report','thinking',{'type':'adaptive'}),
    ('anthropic','claude-haiku-4-5','research_report','thinking',{'type':'disabled'}),
    ('google','gemini-3.5-flash-lite','research_report','reasoning_effort','minimal'),
    ('google','gemini-3.5-flash-lite','guard_report','reasoning_effort','low'),
    ('google','gemini-3-pro-preview','research_report','reasoning_effort','low'),
    ('google','gemini-2.5-pro','research_report','thinking_budget',1024),
    ('google','gemini-2.5-flash','research_report','thinking_budget',0),
    ('openai','gpt-6-luna','research_report','reasoning_effort','low'),
])
def test_controls_follow_effective_model_capability(provider,model,phase,field,expected):
    options,policy=configure({'provider':provider,'model':model},{},1536,phase)
    assert options[field]==expected
    assert options['max_tokens']==policy['request_max_tokens']
    assert 1536 <= options['max_tokens'] <= 8192


def test_environment_override_does_not_send_unsupported_disabled(monkeypatch):
    monkeypatch.setenv('ANTHROPIC_MODEL','claude-mythos-5-2')
    options,policy=configure({'provider':'anthropic','model':'claude-haiku-5-5','model_env':'ANTHROPIC_MODEL'}, {},1536)
    assert options['thinking']=={'type':'adaptive'} and policy['model']=='claude-mythos-5-2'
    unknown,policy=configure({'provider':'anthropic','model':'unrecognized-model'}, {},1536)
    assert 'thinking' not in unknown and 'reasoning_effort' not in unknown
    assert unknown['max_tokens']>1536


def test_deepseek_and_local_compatibility_keep_native_controls():
    original={'extra_body':{'custom':'kept'}}
    options,policy=configure({'provider':'deepseek','model':'deepseek-flash'},original,1536)
    assert options['extra_body']=={'custom':'kept','thinking':{'type':'disabled'},'max_tokens':1536}
    assert original=={'extra_body':{'custom':'kept'}}
    legacy,_=configure({'provider':'deepseek','model':'deepseek-reasoner'}, {},1536)
    assert 'thinking' not in legacy['extra_body'] and legacy['max_tokens']>1536
    local,_=configure({'model':'Qwen/Qwen3.5-4B','base_url':'http://localhost:8000/v1'}, {},1536)
    assert local['max_tokens']==1536 and 'reasoning_effort' not in local


def test_manual_thinking_cannot_eat_response_space_before_request():
    with pytest.raises(GenerationConfigurationError):
        configure({'provider':'anthropic','model':'custom','thinking':{'type':'enabled','budget_tokens':8000}}, {},1536)


@pytest.mark.parametrize('metadata', [
    {'stop_reason':'max_tokens'},{'finish_reason':'length'},{'finish_reason':'MAX_TOKENS'},
    {'status':'incomplete','incomplete_details':{'reason':'max_output_tokens'}}])
def test_truncated_valid_json_never_passes_e_review(metadata):
    with pytest.raises(GenerationOutputError) as caught:
        require_complete(AIMessage('{"value":7}',response_metadata=metadata))
    assert caught.value.diagnostics['reason']=='output_limit'


def exhausted():
    """최신 Claude 실패와 같은 1536토큰 전부 추론·본문 없음 응답을 재현한다."""
    return AIMessage('',response_metadata={'stop_reason':'max_tokens'},usage_metadata={
        'input_tokens':100,'output_tokens':1536,'total_tokens':1636,'output_token_details':{'reasoning':1536}})


@pytest.mark.parametrize('asynchronous',[False,True])
def test_recovery_rebuilds_callback_and_counts_both_calls(monkeypatch,asynchronous):
    from fin_research.llm import router
    monkeypatch.setenv('ANTHROPIC_MODEL','claude-haiku-5-5')
    responses=[exhausted(),AIMessage('{"value":7}',usage_metadata={'input_tokens':110,'output_tokens':20,'total_tokens':130})]
    options,observations=[],[]
    def factory(name,**kw):
        index=len(options);options.append(kw)
        return FakeMessagesListChatModel(responses=[responses[index]],callbacks=kw['callbacks'])
    monkeypatch.setattr(router,'get_chat_model',factory)
    budget=OfficeBudget(plan=workload_plan(600000))
    with agent_scope(AgentScope('C','claude','역할',lambda *a:observations.append(a[-1]),phase='research_report')):
        model=router.get_llm_for_role('office_agent',budget=budget)
        result=(asyncio.run(ainvoke_structured(model,[HumanMessage('보고')],Answer,max_retries=1)) if asynchronous else
                invoke_structured(model,[HumanMessage('보고')],Answer,max_retries=1))
    assert result.value==7 and [o['max_tokens'] for o in options]==[1536,4096]
    assert [o['callbacks'][0].output_limit for o in options]==[1536,4096]
    assert budget.calls==2 and budget.total_tokens==1766 and not budget.inflight
    assert observations[-1].response_metadata['generation_policy']['recovery'] is True


def test_repeated_exhaustion_is_bounded_not_an_empty_result(monkeypatch):
    from fin_research.llm import router
    monkeypatch.setenv('ANTHROPIC_MODEL','claude-haiku-5-5')
    calls=[]
    def factory(name,**kw):
        calls.append(kw)
        return FakeMessagesListChatModel(responses=[exhausted()],callbacks=kw['callbacks'])
    monkeypatch.setattr(router,'get_chat_model',factory)
    budget=OfficeBudget(plan=workload_plan(600000))
    with agent_scope(AgentScope('C','claude','역할',lambda *a:None,phase='research_report')):
        with pytest.raises(GenerationOutputError):
            asyncio.run(ainvoke_structured(router.get_llm_for_role('office_agent',budget=budget),[HumanMessage('보고')],Answer,max_retries=1))
    assert len(calls)==2 and budget.calls==2 and budget.total_tokens==3272


def test_insufficient_role_budget_prevents_recovery_api_call(monkeypatch):
    from fin_research.llm import router
    monkeypatch.setenv('ANTHROPIC_MODEL','claude-haiku-5-5')
    generated=[]
    class Counting(FakeMessagesListChatModel):
        """콜백에서 차단된 요청은 실제 모델 생성 횟수에 포함하지 않는다."""
        def _generate(self,*a,**kw):
            generated.append(1)
            return super()._generate(*a,**kw)
    monkeypatch.setattr(router,'get_chat_model',lambda name,**kw:Counting(responses=[exhausted()],callbacks=kw['callbacks']))
    budget=OfficeBudget(plan=workload_plan(600000),auto_replenish=False)
    budget.record('C.office_agent',budget.plan.allocations['C'].tokens-3000)
    with agent_scope(AgentScope('C','claude','역할',lambda *a:None,phase='research_report')):
        with pytest.raises(AgentBudgetExceeded):
            router.get_llm_for_role('office_agent',budget=budget).invoke([HumanMessage('보고')])
    assert len(generated)==1 and budget.summary()['contingency_tokens']==30000


def test_native_tool_output_with_reasoning_is_not_a_false_empty_response():
    from langchain_core.runnables import RunnableLambda
    seen=[]
    class Native:
        """공급자의 도구 응답에 본문 대신 파싱된 결과가 들어오는 경로를 재현한다."""
        def with_structured_output(self,schema,**kwargs):
            assert kwargs['include_raw'] is True
            def run(messages):
                seen.append(messages)
                return {'raw':AIMessage('',response_metadata={'stop_reason':'tool_use'},usage_metadata={
                    'input_tokens':10,'output_tokens':30,'total_tokens':40,'output_token_details':{'reasoning':20}}),
                    'parsed':Answer(value=7),'parsing_error':None}
            return RunnableLambda(run)
    model=ScopedModel(Native(),AgentScope('E','claude','검토',lambda *a:None),'loop_evaluator')
    assert asyncio.run(model.with_structured_output(Answer).ainvoke([HumanMessage('검토')])).value==7
    assert len([m for m in seen[0] if m.type=='system'])==1


def test_safety_refusal_does_not_trigger_generation_recovery():
    attempts=[]
    model=ScopedModel(FakeMessagesListChatModel(responses=[AIMessage('',response_metadata={'finish_reason':'SAFETY'})]),
        AgentScope('E','gemini','검토',lambda *a:None),'office_agent',recovery_factory=lambda:attempts.append(1))
    with pytest.raises(GenerationOutputError) as caught:model.invoke([HumanMessage('검토')])
    assert caught.value.diagnostics['reason']=='blocked' and not attempts


def test_recovery_cannot_switch_agent_or_provider_when_invoked_outside_original_scope(monkeypatch):
    from fin_research.llm import router
    monkeypatch.setenv('ANTHROPIC_MODEL','claude-haiku-5-5')
    created=[]
    def factory(name,**kw):
        created.append((name,kw))
        return FakeMessagesListChatModel(responses=[exhausted() if len(created)==1 else AIMessage('{"value":7}')],
                                        callbacks=kw['callbacks'])
    monkeypatch.setattr(router,'get_chat_model',factory)
    budget=OfficeBudget(plan=workload_plan(600000))
    with agent_scope(AgentScope('C','claude','C 역할',lambda *a:None,phase='research_report')):
        model=router.get_llm_for_role('office_agent',budget=budget)
    with agent_scope(AgentScope('B','deepseek','다른 역할',lambda *a:None,phase='meeting')):
        assert invoke_structured(model,[HumanMessage('보고')],Answer).value==7
    assert [name for name,_ in created]==['claude','claude']
    assert all(options['callbacks'][0].role=='C.office_agent' for _,options in created)


def test_optional_report_failure_is_a_system_notice_not_a_false_ai_verification(monkeypatch):
    from sai_research_office.models import OfficeRequest,OfficeRun
    from sai_research_office.agents import AgentRuntime
    run=OfficeRun(request=OfficeRequest(request='합성 조사',targets=[dict(company='합성회사',
        corp_code='99999999',fiscal_year=2025,rcept_no='20260101000000')]))
    events=[]
    runtime=AgentRuntime(run,lambda kind,**data:events.append((kind,data)))
    async def fail(*a,**k):raise GenerationOutputError(response_diagnostics(exhausted()))
    monkeypatch.setattr(runtime,'_ask',fail)
    notice=asyncio.run(runtime.ask('C','research_report',{}))
    assert notice['speech'].startswith('[시스템·출력 안내]') and not notice['evidence_ids']
    assert any(kind=='agent_generation_notice' and data['origin']=='generation_notice' for kind,data in events)
    with pytest.raises(GenerationOutputError):asyncio.run(runtime.ask('E','guard_report',{}))


def test_claude_actual_payload_disables_thinking_and_uses_low_effort():
    from langchain_anthropic import ChatAnthropic
    options,_=configure({'provider':'anthropic','model':'claude-haiku-5-5'}, {},1536,'research_report')
    model=ChatAnthropic(model='claude-haiku-5-5',api_key='test',**options)
    payload=model._get_request_payload([HumanMessage('상태 보고')],stop=None)
    assert payload['thinking']=={'type':'disabled'} and payload['output_config']['effort']=='low'
    assert payload['max_tokens']==1536


def test_e_generation_failure_stays_action_required_before_human_final_approval(tmp_path):
    from sai_research_office.backends import MockBackend
    from sai_research_office.models import OfficeRequest,Decision
    from sai_research_office.service import OfficeService
    from sai_research_office.store import RunStore
    class Backend(MockBackend):
        """수집 검사는 정상이고 최종 E 검사만 생성 실패하는 상태를 재현한다."""
        async def _verify_numbers(self,run,*,final):
            if final:raise GenerationOutputError(response_diagnostics(exhausted()))
            return await super()._verify_numbers(run,final=final)
    service=OfficeService(RunStore(tmp_path),lambda mode:Backend())
    async def check():
        run=await service.create(OfficeRequest(request='합성 조사',targets=[dict(company='합성회사',
            corp_code='99999999',fiscal_year=2025,rcept_no='20260101000000')]))
        service.decide(run.run_id,'plan',Decision(actor='사람',approve=True))
        result=await service.advance(run.run_id)
        assert result.status=='action_required' and result.error['code']=='GenerationOutputError'
        assert result.drafts and not result.report
        assert not any(h['stage']=='report' and not h.get('issues') for h in result.verification_history)
    asyncio.run(check())
