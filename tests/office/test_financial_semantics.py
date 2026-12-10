"""공통 연산·동적 계정·사실 장부·주석·Guard 분류를 외부 API 없이 검증한다."""
import asyncio
from decimal import Decimal
from types import SimpleNamespace
import pytest

from fin_research.tools.financial_models import FinancialContext,FinancialFact
from fin_research.tools.financial_expression import resolve_expression,calculate_period_change
from fin_research.tools.financial_account_tool import FinancialAccountTool
from fin_research.verify.accounts import AccountStore,AmbiguousAccountError
from fin_research.verify.nodes.verify_claim import judge
from fin_research.verify.state import Claim
from fin_research.verify.note_facts import extract_note_facts,judge_note
from fin_research.research.loop.planner import ResearchPlan
from fin_research.research.loop.router import route_plan
from fin_research.research.loop.executor import ResearchToolExecutor
from fin_research.research.loop.tool_graph import run_tool_research
from sai_research_office.models import OfficeRequest,OfficeRun,Issue,Decision
from sai_research_office.backends import MockBackend
from sai_research_office.service import OfficeService
from sai_research_office.store import RunStore,Conflict
from sai_research_office.fact_ledger import build_fact_ledger,render_fact,expand_fact_references
from sai_research_office.retry_policy import normalize_issue,selected_for_kind

CORP='99999999';RECEIPT='20260101000000'
CONTEXT=FinancialContext(company='평가용가상기업',corp_code=CORP,year=2025,scope='consolidated',rcept_no=RECEIPT)


def account(name='매출원가',current=800,prior=1000,**extra):
    """실제 DB 행 계약을 따르는 합성 계정 하나를 만든다."""
    return dict(corp_code=CORP,fiscal_year=2025,fs_div='CFS',rcept_no=RECEIPT,sj_div='IS',
        account_id='ifrs-full_CostOfSales',account_nm=name,account_detail='-',thstrm_amount=current,
        frmtrm_amount=prior,ord=1,record_index=1,reprt_code='11011',currency='KRW',**extra)


def claim(item='매출원가 증감',value=-200,unit='원',**extra):
    """명시된 기준을 갖는 합성 숫자 주장을 만든다."""
    return Claim(id='C1',text=f'{item} {value}{unit}',item=item,value=value,unit=unit,year=2025,
                 scope='consolidated',**extra)


def make_run(**options):
    """사람 승인 경계와 공시 범위를 유지한 합성 실행을 만든다."""
    return OfficeRun(request=OfficeRequest(request='합성 기업 조사',targets=[dict(company=CONTEXT.company,
        corp_code=CORP,fiscal_year=2025,scope='consolidated',rcept_no=RECEIPT)],**options))


@pytest.mark.parametrize('item,operation',[('매출액 증감','difference'),('금융비용 감소액','difference'),
    ('매출원가 증감률','growth_rate'),('재고자산 증가율','growth_rate')])
def test_common_expression_does_not_require_per_metric_aliases(item,operation):
    assert resolve_expression(item).operation==operation


def test_dynamic_account_and_delta_have_independent_grounds():
    store=AccountStore(fetch=lambda *args:[account()])
    assert judge(claim(),store,CORP,2025,RECEIPT).label=='match'
    assert judge(claim(value=-20,unit='%',item='매출원가 증감률'),store,CORP,2025,RECEIPT).label=='match'
    assert judge(claim(value=200,item='매출원가 감소액'),store,CORP,2025,RECEIPT).label=='match'
    assert judge(claim(value=300),store,CORP,2025,RECEIPT).label=='mismatch'
    assert judge(claim(item='소송충당부채',value=800),store,CORP,2025,RECEIPT).reason_code=='unsupported'
    assert judge(claim(),AccountStore(fetch=lambda *args:[account(prior=None)]),CORP,2025,RECEIPT).reason_code=='missing_data'
    assert judge(claim(value=-20,unit='원',item='매출원가 증감률'),store,CORP,2025,RECEIPT).reason_code=='unclear_basis'
    with pytest.raises(ValueError):calculate_period_change(10,0,'growth_rate')
    with pytest.raises(ValueError):calculate_period_change(10,-1,'growth_rate')


def test_dynamic_lookup_never_guesses_similar_names_or_conflicting_values():
    other=account(current=900);other['account_id']='custom_Cost'
    store=AccountStore(fetch=lambda *args:[account(),other])
    with pytest.raises(AmbiguousAccountError):store.lookup(CORP,2025,'매출원가')
    assert store.lookup(CORP,2025,'매출') is None
    other=account(current=900);other['rcept_no']='20260101000001'
    bound=AccountStore(fetch=lambda *args:[other,account()]).for_receipt(RECEIPT)
    assert bound.lookup(CORP,2025,'매출원가').amount==800


def test_actual_multi_tool_graph_uses_dynamic_account_and_common_change(tmp_path):
    class Store:
        """읽기 전용 DB 호출만 대체하고 나머지 실제 도구 그래프를 실행한다."""
        def read_financial_accounts(self,*args):
            return SimpleNamespace(rows=[account()],truncated=False)
    result=run_tool_research('매출원가 증감액',CONTEXT,tmp_path,account_tool=FinancialAccountTool(Store()),
        plan_override={'status':'ready','metrics':[],'ratios':[],'account_items':['매출원가'],
            'changes':[{'metric':'account:매출원가','operation':'difference'}],
            'document_question':None,'reason':'동일 공시 당기·전기 비교'})
    assert result['stop_reason']=='completed'
    assert result['numbers'][0]['value']=='800'
    assert result['numbers'][1]['value']=='-200'
    assert result['numbers'][1]['unit']=='원'
    assert len(result['calculations'][0]['source_ids'])==2
    assert result['component_status']['ratios']=='complete'
    # 실제 변환·근거 장부까지 연결해 계산 출처가 보고서용 사실로 이어지는지 확인한다.
    from fin_research.evidence.registry import EvidenceRegistry
    from fin_research.research.multi_tool_adapter import convert_result
    registry=EvidenceRegistry()
    finding=convert_result('매출원가 증감액',result,CONTEXT,'profitability.r1.q1',1,registry)
    run=make_run();target=run.request.targets[0]
    run.findings[target.key]=[dict(subtopic_id='profitability',question_results=[finding.model_dump(mode='json')])]
    run.evidences[target.key]=[e.model_dump(mode='json') for e in registry.values()]
    facts,issues=build_fact_ledger(run,target,AccountStore(fetch=lambda *args:[account()]))
    assert len(facts)==2 and not issues


def test_fact_ledger_checks_context_and_source_before_reuse():
    run=make_run();target=run.request.targets[0]
    run.evidences[target.key]=[{'evidence_id':'S1','source_file':'fin.dart_financial_accounts','chunk_id':'row1','text':'2025년 매출원가: 800원'}]
    number=dict(metric='account:매출원가',value='800',unit='원',context=CONTEXT.model_dump(),source_ids=['S1'])
    run.findings[target.key]=[dict(subtopic_id='profitability',question_results=[dict(numbers=[number])])]
    facts,issues=build_fact_ledger(run,target,AccountStore(fetch=lambda *args:[account()]))
    assert len(facts)==1 and not issues
    assert expand_fact_references('값 [[FACT:'+facts[0]['id']+']]',facts)=='값 800원 [S1]'
    assert '[[FACT:없는ID]]'==expand_fact_references('[[FACT:없는ID]]',facts)
    number['value']='8000'
    assert build_fact_ledger(run,target,AccountStore(fetch=lambda *args:[account()]))[1][0].code=='fact_mismatch'
    number['source_ids']=['S999']
    assert build_fact_ledger(run,target,AccountStore(fetch=lambda *args:[account()]))[1][0].code=='fact_source_missing'
    number['value']='800';number['source_ids']=['S1']
    run.evidences[target.key][0]['text']='2025년 당기순이익: 800원'
    assert build_fact_ledger(run,target,AccountStore(fetch=lambda *args:[account()]))[1][0].code=='fact_source_mismatch'


def note_source(text):
    """접수번호·원문 위치가 확인된 합성 주석 조각을 만든다."""
    return dict(evidence_id='S2',source_file=RECEIPT+'_note.xml',chunk_id='n1',source_format='xml',
                source_xpath='/DOCUMENT/P[1]',text=text,metadata={'scope':'consolidated'})


def test_notes_require_explicit_period_unit_and_unique_event_scope():
    facts=extract_note_facts([note_source('2025년 연결 기준 총 소송건수: 3건')],CONTEXT)
    c=claim(item='소송사건 건수',value=3,unit='건')
    assert judge_note(c,facts,CORP,2025,RECEIPT).label=='match'
    assert judge_note(c.model_copy(update={'value':4}),facts,CORP,2025,RECEIPT).label=='mismatch'
    ambiguous=extract_note_facts([note_source('소송건수: 3건')],CONTEXT)
    assert judge_note(c,ambiguous,CORP,2025,RECEIPT).reason_code=='unclear_basis'
    assert not extract_note_facts([note_source('소송가액 | 300 | 200 (단위: 백만원)')],CONTEXT)
    mixed=extract_note_facts([note_source('2025년 연결 소송금액: 3억원\n2025년 연결 소송금액: 2억원')],CONTEXT)
    assert judge_note(claim(item='소송가액',value=5,unit='억원'),mixed,CORP,2025,RECEIPT).reason_code=='unclear_basis'


def test_guard_limits_are_not_errors_but_required_items_and_mismatches_still_block():
    run=make_run()
    missing=Issue(code='verdict_unverifiable',detail='매출원가는 검증 지원 항목이 아닙니다',severity='blocking',retryable=True)
    normalized=normalize_issue(run,missing)
    assert normalized.category=='unsupported' and normalized.severity=='warning' and not normalized.retryable
    actual=normalize_issue(run,Issue(code='verdict_mismatch',detail='잘못된 금액',category='unsupported',severity='warning'))
    assert actual.category=='actual_error' and actual.severity=='blocking'
    assert normalize_issue(run,Issue(code='source_contradiction',detail='원문과 반대의 설명',
        category='actual_error',severity='warning')).severity=='blocking'
    run.request.required_verification_items=['매출원가']
    assert normalize_issue(run,missing.model_copy(update={'subject':'매출원가'})).severity=='blocking'
    # 실적 검증과 증감 검증을 서로 대신하지 않는다.
    from fin_research.tools.financial_expression import requirement_key
    assert requirement_key('매출액')!=requirement_key('매출액 증감액')
    assert requirement_key('매출 증감')==requirement_key('매출액','difference')
    assert requirement_key('ROE')==requirement_key('자기자본이익률')


def test_office_continues_with_limits_and_keeps_human_partial_acknowledgement(tmp_path):
    class Limited(MockBackend):
        """미지원 안내를 잘못 차단으로 보고해도 결정론적 정책이 바로잡는지 확인한다."""
        async def _verify_numbers(self,run,*,final):
            result=await super()._verify_numbers(run,final=final)
            result.issues.append(Issue(code='verdict_unverifiable',detail='소송가액 검증 지원 항목이 아닙니다',severity='blocking'))
            return result
    service=OfficeService(RunStore(tmp_path),lambda mode:Limited())
    async def execute():
        run=await service.create(make_run().request)
        service.decide(run.run_id,'plan',Decision(actor='사람',approve=True))
        run=await service.advance(run.run_id)
        assert run.status=='awaiting_final_approval',run.error
        assert not [e for e in service.store.events(run.run_id) if e['kind']=='guard_rollback']
        with pytest.raises(Conflict):service.decide(run.run_id,'final',Decision(actor='사람',approve=True))
        assert service.decide(run.run_id,'final',Decision(actor='사람',approve=True,acknowledge_partial=True)).status=='completed'
    asyncio.run(execute())


def test_writer_uses_validated_fact_tokens_and_rejects_unknown_ids():
    """작성 모델이 값을 재계산하지 않고 토큰을 출력하면 정확한 숫자·출처로 치환한다."""
    from langchain_core.language_models.fake_chat_models import FakeListChatModel
    from fin_research.research.nodes.writer import write_checked
    fact=dict(id='Ftest',value='800',unit='원',source_ids=['S1'],verification='verified')
    source='검증된 매출원가: 800원 [S1]'
    model=FakeListChatModel(responses=['매출원가는 [[FACT:Ftest]]입니다.'])
    text,warning=asyncio.run(write_checked(model,'테스트','수익성',source,{'S1'},'대체 문장','합성 기업','2025',fact_ledger=[fact]))
    assert text=='매출원가는 800원 [S1]입니다.' and warning is None
    model=FakeListChatModel(responses=['[[FACT:wrong]]','[[FACT:wrong]]'])
    text,warning=asyncio.run(write_checked(model,'테스트','수익성',source,{'S1'},'대체 문장','합성 기업','2025',fact_ledger=[fact]))
    assert text=='대체 문장' and '사실 참조' in warning


def test_completed_document_with_real_mismatch_is_selected_for_repair():
    run=make_run();target=run.request.targets[0]
    run.findings[target.key]=[dict(subtopic_id='stability',question_results=[dict(task_kind='question',status='draft',retryable=False)])]
    from sai_research_office.models import Verification
    run.verification=Verification(issues=[Issue(code='verdict_mismatch',detail='단위 오류',location='유동부채 100억원',
        target_key=target.key,subtopic_ids=['stability'],severity='blocking',retryable=True)])
    assert selected_for_kind(run,{target.key:['stability']},'document')=={target.key:['stability']}
    run.verification.issues[0]=Issue(code='verdict_unverifiable',detail='검증 지원 항목이 아닙니다',target_key=target.key,subtopic_ids=['stability'])
    assert selected_for_kind(run,{target.key:['stability']},'document')=={}


def test_number_missing_from_source_sends_sentence_back_to_document_researcher_only():
    """출처 대조에서 막힌 숫자는 D가 그 문장을 고친다. C의 숫자 조회는 다시 하지 않는다."""
    from sai_research_office.models import Verification
    from sai_research_office.retry_policy import normalize_issue
    run=make_run();target=run.request.targets[0]
    run.findings[target.key]=[dict(subtopic_id='stability',question_results=[dict(task_kind='question',status='draft',retryable=False)])]
    issue=Issue(code='number_not_in_source',detail='출처에 없음',location='차입금은 9,999억원입니다.[S64]',
        target_key=target.key,subtopic_ids=['stability'],severity='blocking',retryable=True)
    run.verification=Verification(issues=[issue])
    assert selected_for_kind(run,{target.key:['stability']},'document')=={target.key:['stability']}
    assert selected_for_kind(run,{target.key:['stability']},'numeric')=={}
    kept=normalize_issue(run,issue.model_copy(update={'category':'unclear_basis','severity':'warning'}))
    assert (kept.severity,kept.category)==('blocking','actual_error')
    citation=normalize_issue(run,Issue(code='number_citation_missing',detail='인용 없음',target_key=target.key,retryable=True))
    assert (citation.severity,citation.retryable)==('warning',False)


def test_brief_keeps_template_and_adds_dynamic_account_and_change():
    from fin_research.research.nodes.brief import BriefDraft,build_brief,load_template
    from fin_research.research.state import ClarifyResult
    draft=BriefDraft(objective='원가 검증',subtopics=[dict(id='profitability',questions=['합성 기업 2025년 원가 원인?','합성 기업 2025년 이익 원인?'],
        account_items=['매출원가'],changes=[dict(metric='account:매출원가',operation='difference')])])
    brief=build_brief(draft,ClarifyResult(need_clarification=False,company='합성 기업',corp_code=CORP,years=[2025]),load_template())
    assert brief.subtopics[0].account_items==['매출원가']
    assert brief.subtopics[0].changes==[dict(metric='account:매출원가',operation='difference')]
    assert 'revenue' in brief.subtopics[0].db_items


def test_guard_rejects_invalid_new_calculation_before_human_plan_approval():
    from sai_research_office.guard import plan_checks
    run=make_run();target=run.request.targets[0]
    run.plans[target.key]=dict(company=target.company,corp_code=target.corp_code,years=[2025],scope=target.scope,
        objective='원가 검증',subtopics=[dict(id='profitability',title='원가',questions=[],
        account_items=['매출원가'],changes=[dict(metric='account:매출원가',operation='difference')])])
    assert not plan_checks(run).issues
    run.plans[target.key]['subtopics'][0]['changes'][0]['operation']='임의파이썬실행'
    assert plan_checks(run).issues[0].code=='invalid_plan'


def test_document_correction_runs_even_when_answer_was_completed_and_other_questions_are_pending():
    """미실행 질문보다 Guard가 특정한 잘못된 문장 정정을 우선하며 기존 정상 결과는 유지한다."""
    from fin_research.research.multi_tool_adapter import make_tool_researcher
    from fin_research.research.state import Brief,SubTopic,Finding,QuestionFinding
    from pathlib import Path
    context=CONTEXT.model_copy(update={'company':'서진시스템','corp_code':'00838005','rcept_no':'20260323001543'})
    topic=SubTopic(id='stability',title='안정성',questions=['다른 미실행 질문','유동부채 설명'],fixed_questions=True)
    brief=Brief(company=context.company,corp_code=context.corp_code,years=[2025],scope='consolidated',objective='검수',subtopics=[topic])
    previous=Finding(subtopic_id='stability',status='partial',summary='유동부채 100억원 [S9]',context=context,
        question_results=[QuestionFinding(question='다른 미실행 질문'),
            QuestionFinding(question='유동부채 설명',status='draft',summary='유동부채 100억원 [S9]',
                retryable=False,evidence_ids=['S9'],attempts=[{'round':1}])])
    seen=[]
    class Search:
        persist_directory=Path('unused')
        def session(self,*args,**kwargs):return lambda *args:[]
    def loop(question,*args,**kwargs):
        seen.append(question)
        return dict(context=context.model_dump(),stop_reason='completed',numbers=[],calculations=[],
            evidences=[dict(evidence_id='S1',source_file=context.rcept_no+'_note.xml',chunk_id='fixed',
                source_xpath='/P[1]',text='유동부채 정정 원문',metadata={})],
            component_status={'explanation':'complete'},findings=dict(status='draft',answer='정정된 설명 [S1]',evidence_ids=['S1'],limitations=[]))
    node=make_tool_researcher(search_tools=Search(),loop_fn=loop,questions_per_subtopic=1)
    out=asyncio.run(node(dict(subtopic=topic,brief=brief,round=2,previous_finding=previous,task_kind='document',
        document_corrections=[dict(text='유동부채 100억원',detail='단위가 10배 다릅니다.')]),
        {'configurable':{'research_rcept_no':context.rcept_no}}))
    assert len(seen)==1 and '오류 문장을 정정' in seen[0]
    assert '정정된 설명' in out['findings'][0].summary
    assert '유동부채 100억원' not in out['findings'][0].summary
