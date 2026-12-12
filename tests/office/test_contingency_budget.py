"""60만 배분과 예비분 자동 보충·반환·병렬 정산·이어하기를 무과금으로 검증한다."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError
import asyncio
import threading

import pytest
from langchain_core.messages import HumanMessage
from pydantic import ValidationError

from sai_research_office.models import OfficeRequest,TokenBudgetPlan
from sai_research_office.token_budget import OfficeBudget,workload_plan,AgentBudgetExceeded
from fin_research.llm.budget import BudgetExceeded


def budget():
    """현재 정책의 실제 예산 집행기이며 외부 모델은 호출하지 않는다."""
    return OfficeBudget(plan=workload_plan(600000),max_llm_calls=100,max_seconds=20)


def assert_balanced(value):
    """보충은 기존 예비분의 이동이며 총 토큰 한도를 늘리지 않는다."""
    info=value.summary()
    assert sum(a['limit'] for a in info['by_agent'].values())+info['contingency_tokens']==value.plan.total_tokens
    assert info['contingency_tokens']>=0


def test_legacy_600k_adds_exactly_100k_to_e_and_preserves_protection():
    raw=dict(request='합성 조사',targets=[dict(company='합성기업',corp_code='99999999',fiscal_year=2025,rcept_no='20260101000000')])
    assert OfficeRequest(**raw).max_total_tokens==800000
    assert OfficeRequest(**raw,max_total_tokens=500000).max_total_tokens==500000
    plan=workload_plan(600000)
    assert {a:n.tokens for a,n in plan.allocations.items()}=={'B':70000,'C':60000,'D':90000,'E':270000,'F':80000}
    assert plan.contingency_tokens==30000 and plan.final_verification_tokens==120000 and plan.final_review_tokens==60000
    invalid=plan.model_dump()
    invalid['allocations']['E']['tokens']-=10000
    invalid['allocations']['D']['tokens']+=10000
    with pytest.raises(ValidationError):TokenBudgetPlan.model_validate(invalid)


def test_800k_adds_only_200k_to_e_and_preserves_other_allocations():
    """최근 60만 배분과 비교해 추가 20만 전부를 E에 배정한다."""
    old, plan = workload_plan(600000), workload_plan(800000)
    assert {a:n.tokens for a,n in plan.allocations.items()} == {
        'B':70000,'C':60000,'D':90000,'E':470000,'F':80000}
    assert plan.allocations['E'].tokens-old.allocations['E'].tokens == 200000
    assert plan.contingency_tokens == 30000
    assert plan.final_verification_tokens == 160000 and plan.final_review_tokens == 80000
    assert sum(n.tokens for n in plan.allocations.values())+plan.contingency_tokens == 800000
    invalid = plan.model_dump()
    invalid['allocations']['C']['tokens'] -= 1000
    invalid['allocations']['D']['tokens'] += 1000
    with pytest.raises(ValidationError):TokenBudgetPlan.model_validate(invalid)


def test_800k_e_can_reserve_latest_failed_23000_token_call(monkeypatch):
    """직전 실패 사용량에서 23,000토큰 최종 검토 예약이 가능한지 모의 검사한다."""
    from sai_research_office import token_estimation
    monkeypatch.setattr(token_estimation,'estimate',lambda *args: (18904,10000,'saved_usage_fixture'))
    value=OfficeBudget(plan=workload_plan(800000),max_llm_calls=100,max_seconds=20)
    value.record('E.office_agent',263015)
    value.reserve_request('next','E.office_agent',[[HumanMessage('독립 검토')]],4096,'guard_report')
    info=value.summary()
    assert info['by_agent']['E']['reserved']==23000
    assert info['by_agent']['E']['from_contingency']==0 and info['contingency_tokens']==30000


def test_saved_600k_run_keeps_its_original_budget_after_default_increase():
    """과거 실행의 한도·배분을 새 기본값으로 소급 변경하지 않는다."""
    from sai_research_office.models import OfficeRun
    run=OfficeRun(request=OfficeRequest(request='기존 실행',max_total_tokens=600000,
        targets=[dict(company='합성기업',corp_code='99999999',fiscal_year=2025,rcept_no='20260101000000')]),
        token_budget=workload_plan(600000))
    saved=OfficeRun.model_validate_json(run.model_dump_json())
    assert saved.request.max_total_tokens==600000
    assert saved.token_budget.allocations['E'].tokens==270000


def test_only_missing_amount_is_borrowed_and_unused_reservation_returns():
    value=budget();events=[];value.on_transfer=events.append
    value.record('C.office_agent',59000)
    value.reserve_request('one','C.office_agent',[[HumanMessage('조회 결과 검토')]],4000,'research_report')
    missing=value.inflight['one']['tokens']-1000
    assert value.summary()['by_agent']['C']['from_contingency']==missing
    assert value.summary()['contingency_tokens']==30000-missing
    assert_balanced(value)
    value.finish_request('one',{'input_tokens':400,'output_tokens':400})
    assert value.summary()['contingency_tokens']==30000
    assert value.summary()['by_agent']['C']['used']==59800
    assert [e['action'] for e in events]==['allocated','returned']
    assert_balanced(value)


def test_used_topup_and_pending_uncertainty_survive_resume():
    value=budget();value.record('C.office_agent',60000)
    value.reserve_request('used','C.office_agent',[[HumanMessage('검토')]],2000,'research_report')
    value.finish_request('used',{'input_tokens':1000,'output_tokens':300})
    assert value.summary()['contingency_tokens']==28700
    value.reserve_request('pending','D.loop_findings',[[HumanMessage('추가 설명')]],2000,'document_research')
    # D는 기본 몫이 남아 있으므로 공통 예비분을 차감하지 않는다.
    saved=value.summary()
    restored=OfficeBudget(plan=value.plan,max_llm_calls=100)
    restored.restore(saved)
    assert restored.summary()['contingency_tokens']==28700
    assert restored.summary()['by_agent']['C']['limit']==61300
    assert restored.summary()['budget_state']['unconfirmed_by_agent']['D']>0
    assert restored.total_tokens==value.total_tokens
    assert_balanced(restored)


def test_unexpected_input_usage_is_funded_only_within_remaining_pool():
    value=budget();value.record('C.office_agent',60000)
    value.reserve_request('one','C.office_agent',[[HumanMessage('검토')]],2000,'research_report')
    value.finish_request('one',{'input_tokens':5000,'output_tokens':500})
    assert value.summary()['by_agent']['C']['from_contingency']==5500
    assert_balanced(value)
    value.reserve_request('too-large','C.office_agent',[[HumanMessage('추가 검토')]],2000,'research_report')
    with pytest.raises(AgentBudgetExceeded):
        value.finish_request('too-large',{'input_tokens':40000,'output_tokens':500})
    assert value.summary()['by_agent']['C']['used']==106000
    assert value.summary()['contingency_tokens']>=0


def test_pending_topup_does_not_become_new_pool_money_on_restart():
    value=budget();value.record('D.office_agent',90000)
    value.reserve_request('pending','D.loop_findings',[[HumanMessage('검토')]],2000,'document_research')
    saved=value.summary();loan=saved['by_agent']['D']['from_contingency']
    restored=budget();restored.restore(saved)
    assert restored.summary()['contingency_tokens']==30000-loan
    assert restored.summary()['budget_state']['unconfirmed_by_agent']['D']==loan
    assert restored.summary()['by_agent']['D']['used']==90000+loan
    assert_balanced(restored)


def test_parallel_agents_cannot_spend_the_same_pool_twice():
    value=budget();value.record('C.office_agent',60000);value.record('D.office_agent',90000)
    messages=[[HumanMessage('x'*15000)]]
    value.reserve_request('first','C.office_agent',messages,1024,'research_report')
    entered=threading.Event()
    def second():
        """진행 중 정산의 반환액을 기다린 뒤에도 부족하면 다음 호출을 시작하지 않는다."""
        entered.set()
        value.reserve_request('second','D.office_agent',messages,1024,'research_report')
    with ThreadPoolExecutor(max_workers=1) as executor:
        future=executor.submit(second)
        assert entered.wait(2)
        with pytest.raises(TimeoutError):future.result(timeout=.05)
        value.finish_request('first',{'input_tokens':14000,'output_tokens':500})
        with pytest.raises(AgentBudgetExceeded):future.result(timeout=3)
    assert value.calls==1
    assert value.summary()['by_agent']['C']['from_contingency']==14500
    assert value.summary()['by_agent']['D']['from_contingency']==0
    assert_balanced(value)


def test_pool_never_replaces_e_final_protected_funds_or_global_limit():
    value=budget()
    for agent in 'BCDF':value.record(agent+'.office_agent',value.plan.allocations[agent].tokens)
    value.record('E.office_agent',150000)
    value.reserve_request('one','C.office_agent',[[HumanMessage('x'*20000)]],1024,'research_report')
    with pytest.raises(AgentBudgetExceeded):
        value.reserve_request('large','D.office_agent',[[HumanMessage('x'*50000)]],1024,'research_report')
    assert value.summary()['final_verification_reserved_remaining']==120000
    value.finish_request('one',{'input_tokens':20000,'output_tokens':500})
    assert value.summary()['contingency_tokens']==9500
    assert_balanced(value)


def test_e_old_final_review_shortfall_is_funded_without_disabling_guard():
    """최근 50만 실행과 같은 E 부족 상황도 검토 호출을 건너뛰지 않고 예비분으로 해결한다."""
    value=OfficeBudget(plan=workload_plan(500000))
    value.record('E.office_agent',155310)
    value.final_used=97093;value.final_review_used=42171
    from sai_research_office.token_budget import estimate_request_tokens
    framing=estimate_request_tokens([[HumanMessage('x')]])-1
    value.reserve_request('guard','E.office_agent',[[HumanMessage('x'*(18807-framing))]],4096,'guard_report')
    assert value.inflight['guard']['review'] and value.inflight['guard']['tokens']==22903
    assert value.summary()['by_agent']['E']['from_contingency']==8213
    assert value.summary()['contingency_tokens']==21787
    value.finish_request('guard',{'input_tokens':18000,'output_tokens':1000})
    assert value.summary()['by_agent']['E']['used']==174310
    assert value.summary()['contingency_tokens']==30000-4310


def test_early_e_topup_cannot_spend_its_final_review_protection():
    value=budget();value.record('E.office_agent',150000)
    value.reserve_request('early','E.office_agent',[[HumanMessage('추가 수집 검토')]],2000,'guard_collection')
    assert value.summary()['final_verification_reserved_remaining']==120000
    value.finish_request('early',{'input_tokens':200,'output_tokens':100})
    assert value.summary()['by_agent']['E']['from_contingency']==300
    assert value.summary()['contingency_tokens']==29700
    assert value.summary()['final_verification_reserved_remaining']==120000
    assert_balanced(value)


def test_apply_formal_plan_does_not_double_count_earlier_topups():
    value=budget();value.record('C.office_agent',60000)
    value.reserve_request('one','C.office_agent',[[HumanMessage('검토')]],6000,'research_report')
    value.finish_request('one',{'input_tokens':4000,'output_tokens':1000})
    raw=value.plan.model_dump()
    raw['allocations']['C']['tokens']+=5000;raw['allocations']['F']['tokens']-=5000
    value.apply_plan(TokenBudgetPlan.model_validate(raw))
    assert value.summary()['by_agent']['C']['limit']==65000
    assert value.summary()['by_agent']['C']['from_contingency']==0
    assert value.summary()['budget_state']['pool_history'][-1]['action']=='rebased'
    assert_balanced(value)


def test_old_session_without_plan_still_restores_and_limits_calls():
    value=OfficeBudget(max_total_tokens=500000,max_llm_calls=1)
    value.restore({'calls':0,'input_tokens':0,'output_tokens':0})
    value.reserve_call('E.office_agent')
    with pytest.raises(BudgetExceeded):value.reserve_call('E.office_agent')


def test_additional_research_forecast_can_use_pool_without_actually_transferring_it():
    from sai_research_office.models import OfficeRun
    from sai_research_office.research_budget import admit_additional_research
    request=OfficeRequest(request='합성 조사',mode='live',targets=[dict(company='합성기업',corp_code='99999999',
        fiscal_year=2025,rcept_no='20260101000000')])
    run=OfficeRun(request=request,token_budget=workload_plan(600000))
    key=request.targets[0].key
    run.plans[key]={'subtopics':[{'id':'profitability'}]}
    run.findings[key]=[{'subtopic_id':'profitability','status':'partial','question_results':[
        {'question':'추가 설명','status':'insufficient_evidence','retryable':True,'stop_reason':'pending'}]}]
    value=budget();value.record('D.office_agent',65000);value.by_role['D.office_agent']['calls']=20
    result=admit_additional_research(run,value,{key:['profitability']})
    assert result['admitted']=={key:['profitability']}
    assert value.summary()['contingency_tokens']==30000
    value.auto_replenish=False
    assert not admit_additional_research(run,value,{key:['profitability']})['admitted']


def test_office_persists_transfer_events_effective_limits_and_restores_pool(tmp_path):
    """서비스의 실제 저장·복원 경로에서도 이체액과 사용량을 별도로 보존한다."""
    from sai_research_office.backends import LiveBackend
    from sai_research_office.service import OfficeService
    from sai_research_office.store import RunStore
    request=OfficeRequest(request='합성 예산 시험',mode='live',targets=[dict(company='합성기업',corp_code='99999999',
        fiscal_year=2025,rcept_no='20260101000000')])
    service=OfficeService(RunStore(tmp_path),allow_live=True)
    run=service.register_request(request)
    async def check():
        backend=LiveBackend()
        async with backend.session(run,lambda kind,**payload:service.emit(run,kind,**payload)):
            backend.budget.record('C.office_agent',60000)
            backend.budget.reserve_request('test','C.office_agent',[[HumanMessage('합성 검토')]],2000,'research_report')
            backend.budget.finish_request('test',{'input_tokens':1000,'output_tokens':300})
        saved=service.store.get(run.run_id)
        assert saved.usage['contingency_tokens']==28700
        assert saved.usage['by_agent']['C']['limit']==61300
        assert saved.token_budget.allocations['C'].tokens==60000
        kinds=[event['kind'] for event in service.store.events(run.run_id)]
        assert 'contingency_allocated' in kinds and 'contingency_returned' in kinds
        resumed=LiveBackend()
        async with resumed.session(saved,lambda *a,**kw:None):
            assert resumed.budget.summary()['contingency_tokens']==28700
            assert resumed.budget.summary()['by_agent']['C']['used']==61300
            assert_balanced(resumed.budget)
    asyncio.run(check())


def test_late_settlement_cannot_publish_pool_returns_into_a_resumed_session():
    value=budget();events=[];value.on_transfer=events.append
    value.record('D.office_agent',90000)
    value.reserve_request('old','D.office_agent',[[HumanMessage('검토')]],2000,'document_research')
    saved=value.summary();count=len(events)
    value.close()
    value.finish_request('old',{'input_tokens':100,'output_tokens':100})
    assert len(events)==count
    resumed=budget();resumed.restore(saved)
    assert resumed.summary()['contingency_tokens']==saved['contingency_tokens']
    assert resumed.summary()['budget_state']['unconfirmed_by_agent']['D']>0
    assert_balanced(resumed)
