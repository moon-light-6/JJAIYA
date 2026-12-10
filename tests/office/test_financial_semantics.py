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


def _research_balance(tmp_path,metrics,ratios):
    """같은 이름이 재무상태표와 현금흐름표에 다른 값으로 있는 계정을 함께 요청한다."""
    def balance(index,account_id,name,value,statement='BS'):
        return {**account(name,value,None),'account_id':account_id,'sj_div':statement,'record_index':index}
    rows=[balance(1,'ifrs-full_Liabilities','부채총계',200),balance(2,'ifrs-full_Equity','자본총계',100),
          balance(3,'custom_a','기타항목',1),balance(4,'custom_b','기타항목',2,'CF')]
    class Store:
        def read_financial_accounts(self,*args):
            return SimpleNamespace(rows=rows,truncated=False)
    return run_tool_research('부채비율',CONTEXT,tmp_path,account_tool=FinancialAccountTool(Store()),
        plan_override={'status':'ready','metrics':metrics,'ratios':ratios,'account_items':['기타항목'],
            'document_question':None,'reason':'재무 상태 확인'})


def test_ambiguous_account_does_not_drop_the_other_numbers(tmp_path):
    result=_research_balance(tmp_path,['total_liabilities','total_equity'],['debt_ratio'])
    found={n['metric']:n['value'] for n in result['numbers']}
    assert set(found)=={'total_liabilities','total_equity','debt_ratio'}
    assert Decimal(found['debt_ratio'])==200
    assert result['stop_reason']=='missing_data'
    assert '기타항목 확인 필요' in str(result)


def test_only_ambiguous_account_still_reports_ambiguity(tmp_path):
    result=_research_balance(tmp_path,[],[])
    assert result['stop_reason']=='ambiguous_data'
    assert not result['numbers']


def test_account_name_variant_is_found_and_partial_calculation_is_named(tmp_path):
    """'(손실)'이 붙은 DB 계정명도 찾고, 실패한 계산만 짚어 성공한 비율과 모순되지 않게 한다."""
    def row(index,account_id,name,value,statement):
        return {**account(name,value,None),'account_id':account_id,'sj_div':statement,'record_index':index}
    rows=[row(1,'ifrs-full_Liabilities','부채총계',200,'BS'),row(2,'ifrs-full_Equity','자본총계',100,'BS'),
          row(3,'ifrs-full_ProfitLossBeforeTax','법인세비용차감전순이익(손실)',-50,'CIS')]
    class Store:
        def read_financial_accounts(self,*args):
            return SimpleNamespace(rows=rows,truncated=False)
    result=run_tool_research('안정성',CONTEXT,tmp_path,account_tool=FinancialAccountTool(Store()),
        plan_override={'status':'ready','metrics':['total_liabilities','total_equity'],'ratios':['debt_ratio'],
            'account_items':['법인세비용차감전순이익','사채'],'changes':[{'metric':'account:사채','operation':'difference'}],
            'document_question':None,'reason':'재무 상태 확인'})
    found={n['metric']:n['value'] for n in result['numbers']}
    assert found['account:법인세비용차감전순이익']=='-50'
    answer=result['findings']['answer']
    assert '확인하지 못했습니다: 사채 증감액' in answer and '요청한 비율 계산은' not in answer
    assert "재무 DB 조회에서 '사채' 계정을 찾지 못했습니다" in str(result['findings']['limitations'])


def test_partly_answered_document_question_is_reported_as_partial(tmp_path):
    """근거가 일부만 확인돼도 찾은 내용과 출처는 남기고, 완료가 아닌 부분 결과로 올린다."""
    from unittest.mock import Mock
    from langchain_core.runnables import RunnableLambda
    from fin_research.research.multi_tool_adapter import convert_result
    replies=iter([{'sufficient':False,'reason':'담보 표를 확인하지 못했습니다.','evidence_ids':['S1'],
                   'missing_items':['담보 제공 자산'],'next_query':None},
                  {'status':'draft','answer':'진행 중인 소송은 없습니다. [S1]','evidence_ids':['S1'],'limitations':[]}])
    model=Mock();model.model_name='test-model'
    model.with_structured_output.side_effect=lambda *a,**k:RunnableLambda(lambda prompt:next(replies))
    hit={'evidence_id':'S1','chunk_id':'c1','text':'진행 중인 소송은 없습니다.','source_file':CONTEXT.rcept_no+'.xml',
         'pdf_page':None,'source_xpath':'/DOCUMENT[1]','title':'주석','metadata':{}}
    question='소송과 담보 제공 내용은?'
    result=run_tool_research(question,CONTEXT,tmp_path,model=model,search_function=lambda *a:[hit],max_rounds=1,keep_partial=True,
        plan_override={'status':'ready','metrics':[],'ratios':[],'document_question':question,'reason':'설명 조사'})
    record=convert_result(question,result,CONTEXT,'risk',1)
    assert record.status=='partial' and record.evidence_ids==['risk.S1'] and record.retryable
    assert '진행 중인 소송은 없습니다. [risk.S1]' in record.summary and '확인된 범위만' in record.summary
    assert '담보 제공 자산' in record.limitations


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


def test_percentages_are_shown_with_two_decimals():
    fact = {'value': '-12.14597093482164221379849487', 'scale': 1, 'unit': '%', 'source_ids': ['S1']}
    assert render_fact(fact) == '-12.15% [S1]'


def test_debt_ratio_over_covenant_limit_is_added_to_the_risk_section():
    from sai_research_office.backends import narrative_only
    from sai_research_office.fact_ledger import add_covenant_lines, covenant_lines
    facts = [{'metric': 'debt_ratio', 'verification': 'verified', 'context': {'year': 2025},
              'value': '212.6238', 'source_ids': ['S33']}]
    evidences = [{'evidence_id': 'S94', 'text': '재무비율 등의 유지(부채비율 200% 이하 유지)가 포함되어 있습니다.'}]
    lines = covenant_lines(facts, evidences, 2025)
    assert len(lines) == 1 and '부채비율 200% 이하' in lines[0] and '212.62%가 초과' in lines[0]
    assert '[S94, S33]' in lines[0]
    report = add_covenant_lines('# 보고서\n\n## 리스크\n\n본문입니다.\n', lines)
    assert report.index('## 리스크') < report.index(lines[0]) < report.index('본문입니다.')
    # 코드가 만든 문장의 200%는 실제 수치가 아니므로 수치 대조에 넣지 않는다.
    assert '200%' not in narrative_only(report)
    # 기준 안이거나, 검증된 부채비율이 없거나, 약정 조건이 아니면 아무것도 쓰지 않는다.
    assert covenant_lines([{**facts[0], 'value': '140.21'}], evidences, 2025) == []
    assert covenant_lines([], evidences, 2025) == []
    assert covenant_lines(facts, [{'evidence_id': 'S1', 'text': '업계 부채비율 200% 이하가 일반적입니다.'}], 2025) == []


def test_unit_added_after_a_fact_token_is_not_doubled():
    facts = [{'id': 'F1', 'verification': 'verified', 'value': '100', 'scale': 1, 'unit': '원', 'source_ids': ['S1']}]
    assert expand_fact_references('자산총계는 [[FACT:F1]]원입니다.', facts) == '자산총계는 100원 [S1]입니다.'
