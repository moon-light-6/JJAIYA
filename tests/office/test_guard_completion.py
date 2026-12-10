"""부호·검증 범위·선택 설명·표 구조를 실제 API 없이 검증한다."""
import asyncio
import json
from xml.etree import ElementTree as ET
import pytest

from fin_research.verify.accounts import AccountStore
from fin_research.verify.nodes.verify_claim import judge,signed_value
from fin_research.verify.state import Claim
from fin_research.verify.diagnostics import split_diagnostics
from fin_research.verify.nodes.claim_extract import postprocess
from sai_research_office.models import OfficeRequest,Decision,Issue
from sai_research_office.backends import MockBackend
from sai_research_office.service import OfficeService
from sai_research_office.store import RunStore,Conflict

CORP='99999999';RECEIPT='20260101000000'


def claim(item,value,unit='원',text=None,**extra):
    """명시된 동일 회사·기간의 합성 주장을 만든다."""
    return Claim(id='C1',item=item,text=text or f'{item}: {value}{unit}',value=value,unit=unit,
                 year=2025,scope='consolidated',**extra)


def row(name,value,statement='CF',identifier=None,prior=None):
    """표 종류와 계정 역할이 드러나는 합성 DB 행을 만든다."""
    return dict(account_nm=name,account_id=identifier or 'custom',sj_div=statement,rcept_no=RECEIPT,fs_div='CFS',
                thstrm_amount=value,frmtrm_amount=prior,account_detail='-',ord=1)


def test_loss_word_does_not_turn_expense_magnitude_negative():
    assert signed_value(claim('외화환산손실',100))==100
    assert signed_value(claim('파생상품평가손실',100))==100
    assert signed_value(claim('영업손실',100))==-100
    store=AccountStore(fetch=lambda *a:[row('외화환산손실',100,'IS','custom_Loss')])
    assert judge(claim('외화환산손실',100),store,CORP,2025,RECEIPT).label=='match'
    assert judge(claim('외화환산손실',-100),store,CORP,2025,RECEIPT).label=='mismatch'


def test_note_expense_is_not_compared_with_cashflow_adjustment():
    store=AccountStore(fetch=lambda *a:[row('외화환산손실',100,'CF','dart_AdjustmentsForLossesOnForeignExchangeTranslations')])
    c=claim('외화환산손실',100,text='주석 30의 외화환산손실 100원')
    assert judge(c,store,CORP,2025,RECEIPT).reason_code=='unclear_basis'
    c=c.model_copy(update={'text':'현금흐름표의 비현금 조정 외화환산손실 100원','statement_type':'CF'})
    assert judge(c,store,CORP,2025,RECEIPT).label=='match'


def test_cashflow_gain_subtraction_has_explicit_basis_and_does_not_use_global_abs():
    store=AccountStore(fetch=lambda *a:[row('외화환산이익',100,'CF','dart_AdjustmentsForGainOnForeignExchangeTranslations')])
    c=claim('외화환산이익',-100,text='현금흐름표의 이익 조정 (100)원',statement_type='CF')
    assert judge(c,store,CORP,2025,RECEIPT).label=='match'
    assert judge(c.model_copy(update={'value':100}),store,CORP,2025,RECEIPT).label=='mismatch'
    assert judge(c.model_copy(update={'value':100,'value_role':'amount'}),store,CORP,2025,RECEIPT).label=='match'


def test_statement_scoped_lookup_and_receipt_binding_keep_separate_run_basis():
    """추가한 표별 조회에서도 기존 별도 실행의 unknown 기준을 연결로 되돌리지 않는다."""
    from fin_research.api.data_source import RunAccountStore
    from fin_research.retrieval.search_target import SearchTarget
    target=SearchTarget(CORP,2025,'separate',RECEIPT)
    data=row('금융비용',100,'IS','ifrs-full_FinanceCosts');data['fs_div']='OFS'
    store=RunAccountStore(target,[data]).for_receipt(RECEIPT)
    c=claim('금융비용',100,text='주석의 금융비용 100원').model_copy(update={'scope':'unknown'})
    assert judge(c,store,CORP,2025,RECEIPT).label=='match'


def test_rounded_operand_difference_is_unclear_not_automatically_correct():
    # 정밀 차이는 37,780.2백만원이지만 각각 반올림해 빼면 37,781백만원이 된다(버림 표기도 아니다).
    store=AccountStore(fetch=lambda *a:[row('금융비용',174300600000,'IS','ifrs-full_FinanceCosts',136520400000)])
    c=claim('금융비용',37781,'백만원',operation='difference',base_item='금융비용',
        text='금융비용 174,301백만원은 전기 136,520백만원보다 37,781백만원 증가했습니다.')
    result=judge(c,store,CORP,2025,RECEIPT)
    assert result.label=='unverifiable' and result.reason_code=='unclear_basis'
    assert judge(c.model_copy(update={'text':'금융비용 증감액은 37,781백만원입니다.'}),store,CORP,2025,RECEIPT).label=='mismatch'
    assert judge(c.model_copy(update={'value':30000}),store,CORP,2025,RECEIPT).label=='mismatch'


def test_verification_coverage_is_not_a_parser_failure():
    info='claim_extract: 주장 86개 중 앞의 40개만 검증합니다.'
    fatal,warning=split_diagnostics([info,'claim_extract: 응답을 해석하지 못했습니다'])
    assert fatal==['claim_extract: 응답을 해석하지 못했습니다'] and warning==[info]
    coverage={};c=claim('매출액',100)
    postprocess([c,c.model_copy(update={'value':200,'text':'매출액: 200원'})],[(1,'매출액: 100원\n매출액: 200원')],1,coverage)
    assert coverage['selected']==1 and coverage['omitted']==1


def request(**extra):
    """실제 기업과 무관한 승인·부분 보고 흐름을 만든다."""
    return OfficeRequest(request='합성 재무 조사',targets=[dict(company='합성기업',corp_code=CORP,fiscal_year=2025,rcept_no=RECEIPT)],**extra)


class PartialBackend(MockBackend):
    """정상 근거를 유지하면서 검색이 끝난 설명만 미완료인 상황을 재현한다."""
    async def _collect_tools(self,run,selected):
        await super()._collect_tools(run,selected)
        for values in run.findings.values():
            for f in values:
                f.update(status='partial',retryable=False,limitations=['원인 설명은 확인하지 못했습니다.'])


def test_optional_incomplete_explanations_reach_human_review_without_guard_rollback(tmp_path):
    service=OfficeService(RunStore(tmp_path),lambda mode:PartialBackend())
    async def execute():
        r=await service.create(request())
        service.decide(r.run_id,'plan',Decision(actor='사람',approve=True))
        r=await service.advance(r.run_id)
        assert r.status=='awaiting_final_approval',r.error
        assert not [e for e in service.store.events(r.run_id) if e['kind']=='guard_rollback']
        assert any(i.code=='research_incomplete' and i.category=='missing_data' for i in r.verification.issues)
        with pytest.raises(Conflict):service.decide(r.run_id,'final',Decision(actor='사람',approve=True))
        assert service.decide(r.run_id,'final',Decision(actor='사람',approve=True,acknowledge_partial=True)).status=='completed'
    asyncio.run(execute())


def test_required_explanation_still_stops_after_one_guard_repair(tmp_path):
    service=OfficeService(RunStore(tmp_path),lambda mode:PartialBackend())
    async def execute():
        r=await service.create(request(required_research_topics=['profitability']))
        service.decide(r.run_id,'plan',Decision(actor='사람',approve=True))
        r=await service.advance(r.run_id)
        assert r.status=='guard_failed' and not r.report
        assert len([e for e in service.store.events(r.run_id) if e['kind']=='guard_rollback'])==1
    asyncio.run(execute())


def test_required_data_is_not_demanded_before_human_plan_approval():
    from sai_research_office.models import OfficeRun
    from sai_research_office.retry_policy import normalize_issue
    run=OfficeRun(request=request(required_research_topics=['profitability'],required_verification_items=['매출액']))
    issue=Issue(code='data_not_collected',detail='아직 자료 수집 전',category='missing_data',subject='매출액',
                subtopic_ids=['profitability'],severity='blocking')
    assert normalize_issue(run,issue,'plan').severity=='warning'
    assert normalize_issue(run,issue,'collection').severity=='blocking'


def test_unexecuted_optional_questions_get_one_bounded_followup_without_guard_failure(tmp_path):
    from fin_research.llm.agent_scope import CURRENT_AGENT
    class Pending(MockBackend):
        """질문 수 제한으로 미실행 질문이 다음 상위 라운드에 남은 경우를 재현한다."""
        def __init__(self):super().__init__();self.document_rounds=[]
        async def _collect_tools(self,run,selected):
            await super()._collect_tools(run,selected)
            if CURRENT_AGENT.get().agent_id=='D':self.document_rounds.append(run.research_round)
            for findings in run.findings.values():
                for f in findings:
                    ready=run.research_round>=2
                    f['status']='draft' if ready else 'partial'
                    f['question_results']=[dict(question='아직 실행하지 않은 설명',status='draft' if ready else 'insufficient_evidence',
                        task_kind='question',retryable=not ready,stop_reason='completed' if ready else 'pending')]
    backend=Pending();service=OfficeService(RunStore(tmp_path),lambda mode:backend)
    async def execute():
        r=await service.create(request(max_research_rounds=2))
        service.decide(r.run_id,'plan',Decision(actor='사람',approve=True))
        r=await service.advance(r.run_id)
        assert r.status=='awaiting_final_approval',r.error
        assert backend.document_rounds==[1,2]
        assert not [e for e in service.store.events(r.run_id) if e['kind']=='guard_rollback']
    asyncio.run(execute())


def test_no_usable_evidence_does_not_produce_an_empty_report(tmp_path):
    class Empty(MockBackend):
        """근거가 하나도 없는 결과를 선택 설명 경고로 통과시키지 않는다."""
        async def _collect_tools(self,run,selected):
            await super()._collect_tools(run,selected)
            for findings in run.findings.values():
                for f in findings:f.update(evidence_ids=[],summary='',sources=[],status='insufficient_evidence',retryable=False)
    service=OfficeService(RunStore(tmp_path),lambda mode:Empty())
    async def execute():
        r=await service.create(request())
        service.decide(r.run_id,'plan',Decision(actor='사람',approve=True))
        r=await service.advance(r.run_id)
        assert r.status=='guard_failed' and not r.report
        assert any(i.code=='no_usable_result' and i.severity=='blocking' for i in r.verification.issues)
    asyncio.run(execute())


def test_nested_section_table_keeps_empty_cells_merges_headers_and_original_number():
    from fin_research.ingestion.xml_documents import element_text
    from fin_research.ingestion.xml_layout import table_metadata
    from fin_research.ingestion.report_parser import build_locations
    from scripts.processing.build_xml_chunks_v2 import build_xml_chunks
    root=ET.fromstring('''<DOCUMENT><SECTION-1><TITLE>경영진 분석</TITLE><LIBRARY>
      <P>(단위: 백만원)</P><TABLE><THEAD><TR><TH ROWSPAN="2">구분</TH><TH COLSPAN="2">기간</TH><TH ROWSPAN="2">증감</TH></TR>
      <TR><TH>2025</TH><TH>2024</TH></TR></THEAD><TBODY>
      <TR><TD>자본총계</TD><TE>733,461</TE><TD>869,989</TD><TD>298,713</TD></TR>
      <TR><TD>빈칸검사</TD><TD></TD><TE>2</TE><TD>-</TD></TR>
      <TR><TD>다른항목</TD><TD>9</TD><TD>8</TD><TD>1</TD></TR>
      </TBODY></TABLE></LIBRARY></SECTION-1></DOCUMENT>''')
    section=root.find('SECTION-1');text=element_text(section)
    assert '자본총계 | 733,461 | 869,989 | 298,713' in text
    assert '빈칸검사 |  | 2 | -' in text
    _,locations=build_locations(root);metadata=table_metadata(section,locations)
    rows=json.loads(metadata['table_structure_json'])[0]['rows']
    assert rows[2]['cells'][1]['tag']=='TE' and rows[3]['cells'][1]['text']==''
    record=dict(page_id='fake',company='합성기업',fiscal_year=2025,statement_scope='consolidated',
        document_type='xml_management_analysis',source_format='xml',source_file='fake.xml',source_xpath='/DOCUMENT/SECTION-1',
        source_element_index=1,section='경영진 분석',title='경영진 분석',text=text,**metadata)
    chunks=build_xml_chunks([record],170,0)
    tables=[c for c in chunks if '[표 시작]' in c['text']]
    assert len(tables)>=2
    assert all('2025 | 2024' in c['text'] and '단위: 백만원' in c['text'] for c in tables)
    assert all('table_structure_json' not in c and c['table_layout_version']==2 for c in chunks)
