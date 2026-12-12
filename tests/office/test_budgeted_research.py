"""숫자 문자열·추가 조사 승인·E 변경분 검토를 외부 연결 없이 검사한다."""
import asyncio
from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace

import pytest

from fin_research.verify.numbers import normalize_numeric_lexeme
from fin_research.verify.accounts import AccountStore
from fin_research.verify.state import Claim
from fin_research.verify.nodes.verify_claim import judge
from sai_research_office.models import OfficeRun,OfficeRequest,Decision
from sai_research_office.token_budget import OfficeBudget,workload_plan
from sai_research_office.research_budget import admit_additional_research,deferred_issues
from sai_research_office.verification_efficiency import review_in_units


def state():
    """원문이 있는 두 주제와 아직 시도하지 않은 설명 질문을 만든다."""
    run = OfficeRun(request=OfficeRequest(request='합성 재무 조사',mode='live',max_total_tokens=500000,targets=[dict(
        company='합성기업',corp_code='99999999',fiscal_year=2025,rcept_no='20260101000000')]))
    run.token_budget = workload_plan(500000)
    target = run.request.targets[0]
    run.plans[target.key] = {'subtopics':[{'id':t,'title':t} for t in ('profitability','stability')]}
    run.findings[target.key] = []
    run.evidences[target.key] = []
    for n,topic in enumerate(('profitability','stability'),1):
        text = f'해석 문장 {n} [S{n}]'
        run.findings[target.key].append({'subtopic_id':topic,'status':'partial','summary':text,
            'evidence_ids':[f'S{n}'],'limitations':[], 'question_results':[{'question':f'남은 질문 {n}',
                'status':'insufficient_evidence','retryable':True,'stop_reason':'pending','task_kind':'question',
                'explanation':text,'limitations':[]}]})
        run.evidences[target.key].append({'evidence_id':f'S{n}','source_file':'report.xml','chunk_id':f'c{n}',
            'source_xpath':f'/P[{n}]','text':f'원문 근거 {n}'})
    return run,target


@pytest.mark.parametrize('text,unit,expected',[
    ('1,104억원','억원','1104'),('-1,474억원','억원','-1474'),
    ('△1,474억 원','억원','-1474'),('(1,104억원)','억원','-1104'),
    ('(1,104)억원','억원','-1104'),('2.20조원','조원','2.20'),
    ('1조 663억원','억원','10663'),('1조 6.30억원','억원','10006.30'),
    ('1000KRW','원','1000'),('3.30%','%','3.30'),('3.30%p','%','3.30')])
def test_supported_numeric_units_normalize_with_precision(text,unit,expected):
    result = normalize_numeric_lexeme(text,unit)
    assert result==Decimal(expected)
    assert result.as_tuple().exponent==Decimal(expected).as_tuple().exponent


@pytest.mark.parametrize('text,unit',[
    ('1,104백만원','억원'),('1,104USD','원'),('약1,104억원','억원'),
    ('1,104억원감소','억원'),('10~20억원','억원'),('1억2천만원','억원'),
    ('1억2조원','원'),('NaN억원','억원'),('1,104억원',None)])
def test_conflicting_units_and_partial_text_are_not_guessed(text,unit):
    with pytest.raises(ValueError):normalize_numeric_lexeme(text,unit)


def test_judgement_accepts_unit_suffix_and_keeps_real_mismatches():
    run,target = state()
    def store(amount):
        return AccountStore(fetch=lambda *args:[dict(account_nm='매출액',account_id='ifrs-full_Revenue',
            sj_div='CIS',fs_div='CFS',rcept_no=target.rcept_no,thstrm_amount=amount,frmtrm_amount=0,ord=1)])
    claim = Claim(id='C1',text='매출액 1,104억원',item='매출액',value=1104,value_text='1,104억원',unit='억원',
                  scope='consolidated',year=2025,statement_type='CIS')
    assert judge(claim,store(110400000000),target.corp_code,2025,target.rcept_no).label=='match'
    assert judge(claim,store(100000000000),target.corp_code,2025,target.rcept_no).label=='mismatch'
    wrong = claim.model_copy(update={'value_text':'1,104백만원'})
    assert judge(wrong,store(110400000000),target.corp_code,2025,target.rcept_no).label=='unverifiable'
    assert claim.value_text=='1,104억원'  # 정규화 때문에 원문을 덮어쓰지 않는다.


def test_low_d_and_e_budget_defers_optional_research_without_spending():
    run,target = state()
    budget = OfficeBudget(plan=run.token_budget,max_llm_calls=200,auto_replenish=False)
    budget.record('D.loop_evaluator',100000)
    budget.record('E.office_agent',66674)
    before = budget.summary()
    selected = {target.key:['profitability','stability']}
    decision = admit_additional_research(run,budget,selected)
    assert decision['admitted']=={} and len(decision['deferred'])==2
    assert budget.summary()['total_tokens']==before['total_tokens']
    assert budget.summary()['final_verification_reserved_remaining']==100000
    for entry in decision['deferred']:
        run.research_deferrals.append({**entry,'revision':run.revision})
    assert len(deferred_issues(run))==2
    assert all(q['status']=='insufficient_evidence' for f in run.findings[target.key] for q in f['question_results'])


def test_affordable_topic_can_proceed_and_required_deferral_remains_blocking():
    run,target = state()
    budget = OfficeBudget(plan=run.token_budget,max_llm_calls=200,auto_replenish=False)
    selected = {target.key:['profitability','stability']}
    assert admit_additional_research(run,budget,selected)['admitted']
    run.request.required_research_topics=['stability']
    budget.record('D.loop_evaluator',100000)
    decision = admit_additional_research(run,budget,selected)
    assert decision['deferred'][0]['subtopic_id']=='stability' and decision['deferred'][0]['required']
    run.research_deferrals=[{**e,'revision':run.revision} for e in decision['deferred']]
    from sai_research_office.verification_policy import classify_issue
    issue=next(i for i in deferred_issues(run) if i.subtopic_ids==['stability'])
    assert classify_issue(run,issue,'report').severity=='blocking'


def test_existing_blocking_error_is_not_waived_as_an_optional_budget_deferral():
    from sai_research_office.models import Verification,Issue
    run,target=state()
    run.verification=Verification(issues=[Issue(code='verdict_mismatch',detail='검증된 실제 오류',severity='blocking',
        category='actual_error',target_key=target.key,subtopic_ids=['profitability'])])
    budget=OfficeBudget(plan=run.token_budget,max_llm_calls=200,auto_replenish=False)
    budget.record('D.loop_evaluator',100000)
    result=admit_additional_research(run,budget,{target.key:['profitability']})
    assert result['deferred'][0]['required'] and not result['admitted']


def test_call_limit_and_writing_budget_are_checked_before_optional_search():
    run,target = state()
    selected = {target.key:['profitability']}
    budget = OfficeBudget(plan=run.token_budget,max_llm_calls=5,auto_replenish=False)
    decision = admit_additional_research(run,budget,selected)
    assert not decision['admitted'] and '호출 횟수' in decision['deferred'][0]['reason']
    budget = OfficeBudget(plan=run.token_budget,max_llm_calls=200,auto_replenish=False)
    budget.record('F.writer',run.token_budget.allocations['F'].tokens-1000)
    decision = admit_additional_research(run,budget,selected)
    assert not decision['admitted'] and decision['deferred'][0]['budget_agent']=='F'


def test_only_affordable_subset_of_topics_is_admitted():
    run,target = state()
    budget = OfficeBudget(plan=run.token_budget,max_llm_calls=200,auto_replenish=False)
    budget.record('D.office_agent',35000)
    budget.by_role['D.office_agent']['calls']=7
    decision=admit_additional_research(run,budget,{target.key:['profitability','stability']})
    assert len(decision['admitted'].get(target.key,[]))==1 and len(decision['deferred'])==1


def test_deferred_optional_work_still_reaches_final_e_guard_and_human_approval(tmp_path,monkeypatch):
    """2차 검색을 보류해도 최종 Guard를 생략하거나 미완료 설명을 완료로 바꾸지 않는다."""
    from sai_research_office.backends import MockBackend
    from sai_research_office.service import OfficeService
    from sai_research_office.store import RunStore
    from fin_research.llm.agent_scope import CURRENT_AGENT
    from sai_research_office import research_budget
    class Pending(MockBackend):
        async def _collect_tools(self,run,selected):
            await super()._collect_tools(run,selected)
            if CURRENT_AGENT.get().agent_id=='D':
                f=run.findings[run.request.targets[0].key][0]
                f['status']='partial'
                f['question_results'].append({'question':'남겨 둔 선택 설명','status':'insufficient_evidence',
                    'summary':'','retryable':True,'stop_reason':'pending'})
    def deny(run,budget,selected):
        return {'admitted':{},'deferred':[{'target_key':key,'subtopic_id':topic,'reason':'D·E 여유 부족',
            'budget_agent':'E','required':False} for key,topics in selected.items() for topic in topics], 'estimates':{}}
    monkeypatch.setattr(research_budget,'admit_additional_research',deny)
    run,_=state();request=run.request.model_copy(update={'mode':'mock'})
    store=RunStore(tmp_path);service=OfficeService(store,lambda mode:Pending())
    async def check():
        created=await service.create(request)
        service.decide(created.run_id,'plan',Decision(actor='사람',approve=True))
        result=await service.advance(created.run_id)
        assert result.status=='awaiting_final_approval', result.error
        assert result.research_round==1 and result.drafts
        # 최종 보고서 Guard 뒤에는 수정 후 재검증(report_revision) 기록이 붙을 수 있다. 마지막 보고서 검증을 본다.
        final_guard=[g for g in result.guard_history if g['stage']=='report'][-1]
        assert final_guard['llm']['executed']
        assert result.guard_history[-1]['stage'] in ('report','report_revision')
        assert any(i.code=='additional_research_deferred' for i in result.verification.issues)
        assert any(q['status']!='draft' for f in result.findings[request.targets[0].key]
                   for q in f.get('question_results',[]))
    asyncio.run(check())


def test_numeric_scope_ignores_claim_sequence_but_preserves_changed_values():
    from sai_research_office.verification_efficiency import scoped_numeric_review
    run,target=state()
    info={'claims':[{'id':'C1','item':'부채총계','text':run.findings[target.key][1]['summary'],
                    'value_text':'1000','unit':'원','page':1}],
          'verdicts':[{'claim_id':'C1','label':'match','db_value_won':1000,
                       'evidence':[{'id':'C1.db','source_file':'db'}]}],
          'coverage':{'new_batches':1},'summary':{'total':1}}
    numeric={'issues':[],'details':{target.key:info}}
    assert not scoped_numeric_review(run,target.key,'profitability',numeric)['outcomes']
    before=scoped_numeric_review(run,target.key,'stability',numeric)
    info['claims'][0].update(id='C7',page=3)
    info['verdicts'][0]['claim_id']='C7'
    info['verdicts'][0]['evidence'][0]['id']='C7.db'
    assert scoped_numeric_review(run,target.key,'stability',numeric)==before
    info['verdicts'][0].update(label='mismatch',db_value_won=900)
    assert scoped_numeric_review(run,target.key,'stability',numeric)!=before


def test_only_content_changes_invalidate_e_reviews_not_cache_counts_or_status():
    run,target = state()
    calls=[]
    class Team:
        context_coverage={}
        def model_key(self,aid):
            assert aid=='E'
            return 'large'
        async def review(self,aid,phase,material):
            calls.append(deepcopy(material))
            return {'speech':'원문 의미 독립 검토','questions':[],'evidence_ids':[],'issues':[]}
    team=Team(); backend=SimpleNamespace(emit=lambda *args,**kw:None)
    data={'numeric_verification':{'issues':[],'details':{target.key:{'summary':{'total':1},
          'coverage':{'new_batches':1},'claims':[],'verdicts':[]}}},'review_rule':'독립 검토'}
    async def check():
        await review_in_units(team,run,'guard_collection',data,backend)
        assert len(calls)==2
        data['numeric_verification']['details'][target.key]['coverage']={'reused_batches':1}
        data['numeric_verification']['details'][target.key]['summary']={'total':20}
        run.findings[target.key][0]['status']='insufficient_evidence'
        run.findings[target.key][0]['question_results'][0].update(status='partial',stop_reason='budget_exceeded')
        result = await review_in_units(team,run,'guard_collection',data,backend)
        assert len(calls)==2 and all(r['reused'] for r in result['unit_reviews'])
        assert result['unit_reviews'][0]['current_workflow_state']['finding_status']=='insufficient_evidence'
        run.evidences[target.key][1]['text']='변경된 원문 2'
        await review_in_units(team,run,'guard_collection',data,backend)
        assert len(calls)==3
        run.findings[target.key][0]['summary']='바뀐 수익성 해석 [S1]'
        await review_in_units(team,run,'guard_collection',data,backend)
        assert len(calls)==4
        await review_in_units(team,run,'guard_report',data,backend)
        assert len(calls)==7  # 두 주제 및 캐시하지 않는 전체 정합성 검토
        await review_in_units(team,run,'guard_report',data,backend)
        assert len(calls)==8
    asyncio.run(check())
