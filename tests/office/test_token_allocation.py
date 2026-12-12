"""예산 배분·동시 호출·최종 검증 보호·자료 최소화를 실제 API 없이 검사한다."""
import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from pydantic import ValidationError

from sai_research_office.models import OfficeRequest, OfficeRun, TokenBudgetPlan, Decision
from sai_research_office.token_budget import OfficeBudget, workload_plan, AgentBudgetExceeded, BudgetPlanError
from sai_research_office.context_material import for_agent
from sai_research_office.backends import MockBackend
from sai_research_office.service import OfficeService
from sai_research_office.store import RunStore, Conflict
from fin_research.llm.budget import BudgetCallbackHandler, BudgetExceeded


def request(**options):
    """실제 공시와 관계없는 새 요청을 만든다."""
    return OfficeRequest(request='합성 기업 조사', targets=[dict(company='합성기업',corp_code='99999999',
        fiscal_year=2025,rcept_no='20260101000000')], **options)


def managed(total=100000):
    """담당자 배분과 최종 보호분을 적용한 시험 예산이다."""
    return OfficeBudget(plan=workload_plan(total), max_llm_calls=100, max_seconds=30,auto_replenish=False)


def test_new_requests_default_to_800k_and_older_records_remain_readable(tmp_path):
    assert request().max_total_tokens == 800000
    assert OfficeRun(request=request(max_total_tokens=8000000)).request.max_total_tokens == 8000000
    with pytest.raises(Conflict):
        OfficeService(RunStore(tmp_path)).register_request(request(max_total_tokens=800001))


def test_workload_changes_allocation_without_changing_total_or_final_protection():
    numeric = workload_plan(500000, {'k':{'subtopics':[{'id':'x','db_items':['x']*60}]}})
    documents = workload_plan(500000, {'k':{'subtopics':[{'id':'x','questions':['q']*24}]}})
    assert numeric.allocations['C'].tokens > documents.allocations['C'].tokens
    assert documents.allocations['D'].tokens > numeric.allocations['D'].tokens
    for plan in (numeric,documents):
        assert sum(a.tokens for a in plan.allocations.values())+plan.contingency_tokens == 500000
        assert plan.final_verification_tokens >= 100000
        assert plan.allocations['E'].tokens >= plan.final_verification_tokens


def test_invalid_total_agents_and_final_reserve_are_rejected():
    raw=workload_plan(500000).model_dump()
    with pytest.raises(ValidationError):
        TokenBudgetPlan.model_validate({**raw,'contingency_tokens':raw['contingency_tokens']+1})
    with pytest.raises(ValidationError):
        TokenBudgetPlan.model_validate({**raw,'final_verification_tokens':0})
    with pytest.raises(ValidationError):
        TokenBudgetPlan.model_validate({**raw,'allocations':{**raw['allocations'],'A':{'tokens':0,'reason':'금지'}}})


def test_e_final_funds_are_not_available_to_earlier_review_or_other_agents():
    budget=managed()
    for agent in 'BCDF':
        budget.record(agent+'.office_agent', budget.plan.allocations[agent].tokens)
    front=budget.plan.allocations['E'].tokens-budget.plan.final_verification_tokens
    budget.record('E.office_agent',front)
    with pytest.raises(AgentBudgetExceeded):
        budget.reserve_request('front','E.office_agent',[[HumanMessage('수집 검토')]],100,'guard_collection')
    with pytest.raises(AgentBudgetExceeded):
        budget.reserve_request('other','D.loop_findings',[[HumanMessage('문서 조사')]],100,'document_research')
    budget.reserve_request('final','E.office_agent',[[HumanMessage('최종 검증')]],100,'guard_report')
    budget.finish_request('final',{'input_tokens':100,'output_tokens':50})
    assert budget.summary()['final_verification_reserved_remaining'] == budget.plan.final_verification_tokens-150


def test_parallel_requests_wait_for_settlement_instead_of_overbooking():
    budget=managed()
    started=threading.Event()
    budget.reserve_request('first','F.writer',[[HumanMessage('작성')]],8000,'write_report')

    def second():
        """동일 담당자의 동시 요청은 첫 요청 정산 후에만 시작할 수 있다."""
        started.set()
        budget.reserve_request('second','F.writer',[[HumanMessage('다음 절')]],8000,'write_report')
        return True

    with ThreadPoolExecutor(max_workers=1) as executor:
        future=executor.submit(second)
        assert started.wait(2)
        assert not future.done()
        budget.finish_request('first',{'input_tokens':200,'output_tokens':100})
        assert future.result(timeout=3)
    assert budget.calls == 2
    assert budget.summary()['by_agent']['F']['reserved'] <= budget.plan.allocations['F'].tokens-300
    budget.finish_request('second',{'input_tokens':200,'output_tokens':100})
    assert budget.total_tokens == 600


def test_request_larger_than_entire_agent_allocation_never_starts():
    budget=managed()
    with pytest.raises(AgentBudgetExceeded):
        budget.reserve_request('oversized','C.office_agent',[[HumanMessage('x'*50000)]],1000)
    assert budget.calls == 0 and not budget.inflight


def test_session_close_wakes_queued_requests_and_does_not_publish_late_state():
    """취소된 호출 대기가 남거나 늦은 콜백이 새 실행 상태를 덮어쓰지 않게 검사한다."""
    budget=managed()
    published=[]
    budget.on_change=published.append
    budget.reserve_request('one','F.writer',[[HumanMessage('작성')]],8000,'write_report')
    started=threading.Event()

    def queued():
        started.set()
        budget.reserve_request('two','F.writer',[[HumanMessage('작성')]],8000,'write_report')

    with ThreadPoolExecutor(max_workers=1) as executor:
        future=executor.submit(queued)
        assert started.wait(2)
        budget.close()
        with pytest.raises(BudgetExceeded):
            future.result(timeout=3)
    before=len(published)
    budget.finish_request('one',{'input_tokens':10,'output_tokens':5})
    assert len(published)==before and budget.calls==1


def test_b_cannot_remove_spent_tokens_when_reallocating():
    budget=managed()
    budget.record('B.brief',7000)
    raw=budget.plan.model_dump()
    difference=raw['allocations']['B']['tokens']-1000
    raw['allocations']['B']['tokens']=1000
    raw['allocations']['D']['tokens']+=difference
    with pytest.raises(BudgetPlanError):
        budget.apply_plan(TokenBudgetPlan.model_validate(raw))


def test_resume_preserves_pending_call_uncertainty_and_used_tokens():
    budget=managed()
    budget.reserve_request('pending','E.claim_extractor',[[HumanMessage('검증')]],1000,'verify_report')
    snapshot=budget.summary()
    restored=managed()
    restored.restore(snapshot)
    state=restored.summary()
    assert restored.calls == 1 and not restored.inflight
    assert state['budget_state']['unconfirmed_by_agent']['E'] > 1000
    assert restored.final_used == state['budget_state']['unconfirmed_by_agent']['E']


def test_callback_settles_real_usage_once_by_call_id_and_attributes_child_roles():
    budget=managed()
    callback=BudgetCallbackHandler(budget,'E.claim_extractor',1000,'verify_report')
    callback.on_chat_model_start({},[[HumanMessage('추출')]],run_id='one')
    response=LLMResult(generations=[[ChatGeneration(message=AIMessage('완료',usage_metadata={
        'input_tokens':10,'output_tokens':5,'total_tokens':15}))]])
    callback.on_llm_end(response,run_id='one')
    callback.on_llm_end(response,run_id='one')
    assert budget.calls == 1 and budget.total_tokens == 15
    assert budget.summary()['by_agent']['E']['used'] == 15
    assert budget.final_used == 15


def test_runtime_output_override_cannot_exceed_the_reserved_cap():
    """invoke 옵션으로 생성자 출력 제한을 늘려도 전송 전에 차단한다."""
    budget=managed()
    callback=BudgetCallbackHandler(budget,'F.writer',1000,'write_report')
    with pytest.raises(BudgetExceeded):
        callback.on_chat_model_start({},[[HumanMessage('작성')]],run_id='too-much',
                                     invocation_params={'max_completion_tokens':20000})
    assert budget.calls==0 and not budget.inflight


def test_missing_usage_does_not_become_free_money():
    budget=managed()
    budget.reserve_request('failed','D.loop_evaluator',[[HumanMessage('검색')]],1000)
    budget.finish_request('failed')
    assert budget.total_tokens == 0
    assert budget.summary()['by_agent']['D']['used'] > 1000


def test_claim_extraction_cannot_spend_the_last_semantic_guard_reserve():
    """E 안에서도 숫자 추출이 마지막 의미 검토 Guard의 보호분을 사용할 수 없다."""
    budget=managed()
    reserve=budget.plan.final_review_tokens
    budget.record('E.office_agent',budget.plan.allocations['E'].tokens-reserve-100)
    with pytest.raises(AgentBudgetExceeded):
        budget.reserve_request('extract','E.claim_extractor',[[HumanMessage('추출')]],1000,'verify_report')
    budget.reserve_request('review','E.office_agent',[[HumanMessage('마지막 검토')]],1000,'guard_report')
    budget.finish_request('review',{'input_tokens':100,'output_tokens':100})
    assert budget.final_review_used==200


def test_material_projection_excludes_other_work_and_never_cuts_table_rows():
    run=OfficeRun(request=request())
    key=run.request.targets[0].key
    source='(단위: 천원)\n항목 | 당기 | 전기\n재고자산 | 1,234 | 999\n'
    huge=source*1000
    run.evidences[key]=[dict(evidence_id='S1',source_file='note.xml',chunk_id='c1',text=source),
                        dict(evidence_id='S2',source_file='long.xml',chunk_id='c2',text=huge)]
    value={'source_cards':[dict(id=key+'.S1',source_file='note.xml',chunk_id='c1',text=source),
                           dict(id=key+'.S2',source_file='long.xml',chunk_id='c2',text=huge)],
           'secret_irrelevant_full_dump':'UNNECESSARY-DUMP'*1000}
    writer,coverage=for_agent(run,'F','write_report',value)
    assert 'UNNECESSARY-DUMP' not in json.dumps(writer)
    assert 'source_cards' not in writer
    review,coverage=for_agent(run,'E','guard_collection',value)
    assert review['source_cards'][0]['text'] == source
    assert all(c['source_file']!='long.xml' for c in review['source_cards'])
    assert coverage['omitted_source_count'] == 1 and coverage['source_text_truncated']
    assert run.evidences[key][1]['text'] == huge


def test_tool_scope_does_not_repeat_all_findings_on_every_search_call():
    """문서 루프의 각 모델은 해당 질문을 본문에서 받고 공통 C 결과를 재전송하지 않는다."""
    run=OfficeRun(request=request())
    key=run.request.targets[0].key
    run.findings[key]=[{'subtopic_id':'profitability','status':'draft','summary':'UNRELATED-C-NUMBERS'*1000}]
    selected={key:['risk']}
    projected,_=for_agent(run,'D','document_research_round_2',{'selected':selected,'task_kind':'document'})
    assert projected['selected']==selected
    assert 'UNRELATED-C-NUMBERS' not in json.dumps(projected)
    assert 'findings' not in projected


def test_b_proposal_is_visible_before_human_approval_and_persists_on_resume(tmp_path):
    store=RunStore(tmp_path)
    service=OfficeService(store)

    async def execute():
        run=await service.create(request())
        assert run.status == 'awaiting_plan_approval'
        assert run.token_budget.proposed_by == 'B'
        assert not run.decisions
        plan=run.token_budget.model_dump()
        run.status,run.resume_status='interrupted','planning'
        store.save(run)
        resumed=await service.advance(run.run_id)
        assert resumed.token_budget.model_dump() == plan
        assert resumed.status == 'awaiting_plan_approval'
        service.decide(run.run_id,'plan',Decision(actor='사람',approve=True))
        assert any(e['kind']=='token_budget_approved' for e in store.events(run.run_id))
    asyncio.run(execute())


def test_router_caps_provider_output_and_disables_hidden_sdk_retries(monkeypatch):
    """공급자 호출 없이 실제 라우터가 출력 상한과 예산 콜백을 붙이는지 확인한다."""
    from types import SimpleNamespace
    from fin_research.llm import router
    from fin_research.llm.agent_scope import AgentScope, agent_scope
    captured=[]

    def factory(name, **options):
        captured.append(options)
        return SimpleNamespace()

    monkeypatch.setattr(router,'get_chat_model',factory)
    with agent_scope(AgentScope('F','large','역할',lambda *a:None,phase='write_report')):
        router.get_llm_for_role('writer',budget=managed(),max_tokens=20000)
    assert captured[0]['max_tokens'] == 5120  # 답변 목표 3072 + GPT 추론 예약 2048
    assert captured[0]['max_retries'] == 0
    assert captured[0]['callbacks'][0].phase == 'write_report'


def test_essential_guard_is_not_marked_passed_when_its_agent_budget_is_missing():
    """선택 발언의 예산 안내와 달리 필수 E Guard 미실행은 예외로 유지한다."""
    from sai_research_office.agents import AgentRuntime
    run=OfficeRun(request=request())
    team=AgentRuntime(run,lambda *a,**kw:None)

    async def no_budget(*args):
        raise AgentBudgetExceeded('E','배분 부족')

    team._ask=no_budget
    with pytest.raises(AgentBudgetExceeded):
        asyncio.run(team.ask('E','guard_report',{}))


def test_resume_saved_plan_still_requests_missing_b_budget_proposal(tmp_path):
    """계획 저장 뒤 B의 배분 제안에서 중단됐으면 계획을 재생성하지 않고 배분만 이어간다."""
    class Counting(MockBackend):
        def __init__(self):
            super().__init__()
            self.builds=0
            self.allocations=0

        async def _plan_tools(self,run):
            self.builds+=1
            return await super()._plan_tools(run)

        async def _allocate_budget_tools(self,run,plans):
            self.allocations+=1
            return await super()._allocate_budget_tools(run,plans)

    backend=Counting()
    store=RunStore(tmp_path)
    service=OfficeService(store,lambda mode:backend)

    async def execute():
        run=await service.create(request())
        run.token_budget=workload_plan(run.request.max_total_tokens,bootstrap=True)
        run.status,run.resume_status='interrupted','planning'
        store.save(run)
        resumed=await service.advance(run.run_id)
        assert resumed.status=='awaiting_plan_approval'
        assert resumed.token_budget.proposed_by=='B'
        assert backend.builds==1 and backend.allocations==2
    asyncio.run(execute())
