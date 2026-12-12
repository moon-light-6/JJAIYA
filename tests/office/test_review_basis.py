"""대상 고정·의견 출처·표시값과 현금흐름 비교를 유료 호출 없이 검증한다."""
import json
import asyncio
from decimal import Decimal
import pytest
from ai_world.aiworld24.organization_engine import OrganizationPermissionError
from sai_research_office.models import OfficeRun, OfficeRequest
from sai_research_office.agents import AgentReview, AgentRuntime
from sai_research_office.review_contract import review_binding, response_schema, bind_review
from sai_research_office.feedback import record_feedback, human_feedback, automatic_feedback
from fin_research.verify.accounts import AccountStore
from fin_research.verify.nodes.verify_claim import judge
from fin_research.verify.state import Claim

CORP, RECEIPT = '12345678', '20260301000001'


def run_state():
    """실제 기업의 DB와 무관한 승인 범위를 만든다."""
    run = OfficeRun(request=OfficeRequest(request='합성 검토', targets=[dict(company='가상기업',
        corp_code=CORP, fiscal_year=2025, rcept_no=RECEIPT)]))
    run.plans[run.request.targets[0].key] = {'subtopics':[{'id':'cashflow'}]}
    return run


@pytest.mark.parametrize('wrong_key', ['cashflow','12345678:2025:consolidated','another_company'])
def test_routing_is_bound_by_code_not_model(wrong_key):
    run = run_state()
    target = run.request.targets[0]
    binding = review_binding(run, {'review_packet':{'target':target.model_dump(), 'topic':'cashflow'}})
    schema = response_schema(AgentReview, binding)
    fields = schema.model_json_schema()['$defs']['BoundReviewIssue']['properties']
    assert 'target_key' not in fields and 'subtopic_ids' not in fields
    reply = schema.model_validate(dict(speech='독립 검토', issues=[dict(code='missing', detail='자료 확인',
        target_key=wrong_key, subtopic_ids=['invalid'])]))
    actual = bind_review(reply, AgentReview, binding)
    assert actual.issues[0].target_key == target.key
    assert actual.issues[0].subtopic_ids == ['cashflow']
    assert actual.issues[0].code == 'missing'


@pytest.mark.parametrize('field,value', [('corp_code','87654321'), ('rcept_no','20260301000002'), ('scope','separate')])
def test_actual_foreign_packet_is_rejected(field, value):
    run = run_state()
    packet = run.request.targets[0].model_dump()
    packet[field] = value
    with pytest.raises(OrganizationPermissionError):
        review_binding(run, {'review_packet':{'target':packet,'topic':'cashflow'}})


def test_guard_feedback_is_not_human_authority_even_after_resume():
    run = run_state()
    run.feedback = ['Agent Guard 보완 요청 (collection): 이전 오류', '출처 불명 의견']
    record_feedback(run, '사람이 요청한 비교 범위', 'human', stage='plan')
    record_feedback(run, 'Agent Guard 보완 요청 (collection): 재검토', 'agent_guard', stage='collection')
    resumed = OfficeRun.model_validate_json(run.model_dump_json())
    assert human_feedback(resumed) == ['사람이 요청한 비교 범위']
    assert len(automatic_feedback(resumed)) == 3
    context = json.loads(AgentRuntime(resumed, lambda *a,**k:None).instruction('E','guard_plan',{}).split('\n',1)[1])
    assert context['human_feedback'] == ['사람이 요청한 비교 범위']
    assert all('Agent Guard' not in s for s in context['human_feedback'])


def test_global_review_remains_separate_from_scoped_unit():
    run = run_state()
    binding = review_binding(run, {'review_packet':{'purpose':'최종 전체 정합성 검토','unit_reviews':[]}})
    assert binding == (run.request.targets[0].key, None)
    assert review_binding(run, {'review_packet':{'purpose':'최종 검토'}}) == binding


def store(item, current, previous, statement='CF'):
    """DB 기준값의 단위는 원으로 고정한다."""
    return AccountStore(fetch=lambda *a:[dict(account_nm=item, account_id='test_'+item,
        sj_div=statement, fs_div='CFS', rcept_no=RECEIPT, thstrm_amount=Decimal(current),
        frmtrm_amount=Decimal(previous), ord=1)])


def source(text, **context):
    """원문 인용에 실제 실행 대상의 출처 메타데이터를 결합한다."""
    return dict(evidence_id='S1', text=text, title='현금흐름표' if '현금흐름표' in text else '경영진 분석',
        context_key=json.dumps(dict(corp_code=CORP, year=2025, scope='consolidated',
            rcept_no=RECEIPT, **context)))


def test_cashflow_named_increase_is_not_year_over_year_difference():
    claim = Claim(id='C1',text='2025년 연결 현금흐름표 재고자산의 증가 -129,117,335,849원 [S1]',
        item='재고자산의 증가', value=-129117335849, value_text='-129117335849', unit='원',
        year=2025,scope='consolidated',statement_type='CF',value_role='cashflow_adjustment')
    data = store(claim.item,'-129117335849','-98546500188')
    result = judge(claim,data,CORP,2025,RECEIPT)
    assert result.label == 'match' and result.db_value_won == -129117335849
    changed = claim.model_copy(update={'operation':'difference','base_item':claim.item,'value':-30570835661,
        'value_text':'-30570835661','text':'전년 대비 재고자산의 증가 증감액은 -30,570,835,661원'})
    assert judge(changed,data,CORP,2025,RECEIPT).label == 'match'


@pytest.mark.parametrize('value,expected', [(-36205053221,'match'), (36205053221,'mismatch'), (-3620505322,'mismatch')])
def test_cashflow_signed_effect_uses_confirmed_source_row(value, expected):
    claim = Claim(id='C1',text=f'현금흐름표 사용권자산의 증가 {value}원 [S1]',item='사용권자산의 증가',
        value=value,value_text=str(value),unit='원',year=2025,scope='consolidated',
        statement_type='CF',value_role='cashflow_adjustment')
    raw = source('[2025년 연결 | 현금흐름표 | 단위: 원 | 열: 제19기(2025년), 제18기(2024년)]\n사용권자산의 증가 | (36,205,053,221) | -')
    result = judge(claim,store(claim.item,'36205053221','0'),CORP,2025,RECEIPT,[raw])
    assert result.label == expected


@pytest.mark.parametrize('defect', ['', 'wrong_scope', 'wrong_receipt', 'wrong_operands', 'no_citation', 'wrong_claim'])
def test_display_operand_precision_does_not_hide_actual_errors(defect):
    claim = Claim(id='C1',text='판매비와 관리비는 전년 대비 4,585백만원 증가했습니다 [S1]',
        item='판매비와 관리비',base_item='판매비와 관리비',operation='difference',value=4585,
        value_text='4585',unit='백만원',year=2025,scope='consolidated',statement_type='IS')
    raw = source('단위 : 백만원) 구분영업실적 증감 제19기 제18기 판매비와 관리비 109,309 104,724 4,585')
    if defect in ('wrong_scope','wrong_receipt'):
        context = json.loads(raw['context_key'])
        context['scope' if defect=='wrong_scope' else 'rcept_no'] = 'separate' if defect=='wrong_scope' else '20260301000002'
        raw['context_key'] = json.dumps(context)
    if defect == 'wrong_operands':raw['text'] = raw['text'].replace('109,309','109,399')
    if defect == 'no_citation':claim = claim.model_copy(update={'text':'전년 대비 판매비와 관리비는 4585백만원 증가'})
    if defect == 'wrong_claim':claim = claim.model_copy(update={'value':4584,'value_text':'4584'})
    result = judge(claim,store(claim.item,'109309758698','104724000000','CIS'),CORP,2025,RECEIPT,[raw])
    assert result.label == ('unverifiable' if not defect else 'mismatch')
    if not defect:assert result.reason_code == 'unclear_basis'


@pytest.mark.parametrize('value,confirmed', [('4,585',False), ('4,584',True)])
def test_e_numeric_objection_uses_separately_grounded_source_ids(value, confirmed):
    """E가 인용 표기를 생략한 원문 문장도 별도로 확인한 출처 ID와 함께 코드 재검증한다."""
    from sai_research_office.models import Issue
    from sai_research_office.numeric_review import adjudicate
    run = run_state()
    key = run.request.targets[0].key
    text = f'2025년 연결 판매비와 관리비는 전년 대비 {value}백만원 증가했습니다.'
    run.findings[key] = [{'subtopic_id':'cashflow','summary':text}]
    run.evidences[key] = [source('단위 : 백만원) 제19기 제18기 판매비와 관리비 109,309 104,724 4,585')]
    issue = Issue(code='NUMERIC_ERROR', detail='E의 독립 수치 지적', target_key=key,
        check_kind='numeric', severity='blocking', numeric_check=dict(text=text,item='판매비와 관리비',
        value_text=value,unit='백만원',year=2025,scope='consolidated',operation='difference',
        base_item='판매비와 관리비',statement_type='IS',value_role='expense_amount',evidence_ids=['S1']))
    result = adjudicate(run, {'issues':[issue.model_dump()]},
                        {key:store('판매비와 관리비','109309758698','104724000000','CIS')})
    assert result['numeric_adjudications'][0]['confirmed_numeric_error'] is confirmed
    assert result['issues'][0]['category'] == ('actual_error' if confirmed else 'unclear_basis')
    assert result['issues'][0]['severity'] == ('blocking' if confirmed else 'warning')


def test_unit_review_rejects_another_approved_company_source(monkeypatch):
    """두 기업이 모두 승인됐더라도 단일 검토 업무의 출처는 대상 기업에 고정한다."""
    from sai_research_office.agents import AgentReferenceError
    run = run_state()
    run.request.mode = 'live'
    target = run.request.targets[0]
    other = target.model_copy(update={'corp_code':'87654321','company':'다른기업'})
    run.request.targets.append(other)
    run.evidences[other.key] = [{'evidence_id':'S2','text':'타사 근거'}]
    async def fake(model, messages, schema, **kwargs):
        return schema.model_validate(dict(speech='검토 결과',evidence_ids=[other.key+'.S2'],issues=[]))
    monkeypatch.setattr('fin_research.llm.router.get_llm_for_role', lambda *a,**k:object())
    monkeypatch.setattr('fin_research.llm.output_parser.ainvoke_structured', fake)
    runtime = AgentRuntime(run, lambda *a,**k:None)
    with pytest.raises(AgentReferenceError):
        asyncio.run(runtime._ask('E','guard_collection',{'review_packet':{
            'target':target.model_dump(),'topic':'cashflow'}},AgentReview))
