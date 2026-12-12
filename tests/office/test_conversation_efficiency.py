"""60만 예산에서 대화·검토의 중복을 줄이면서 독립 검증을 유지하는지 검사한다."""
import asyncio
import json
from types import SimpleNamespace
from copy import deepcopy
import pytest
from langchain_core.messages import AIMessage
from sai_research_office.models import OfficeRun,OfficeRequest,Verification,Issue
from sai_research_office.communication import meeting_packet,finding_digest,output_contract
from sai_research_office.verification_efficiency import review_units
from fin_research.verify.accounts import AccountStore
from fin_research.verify.nodes.verify_claim import judge
from fin_research.verify.state import Claim,ClaimDraft,ClaimExtraction

CORP, RECEIPT = '99999999','20260101000000'


def state():
    """오프라인 검사에 쓸 두 주제의 자료를 만든다."""
    run = OfficeRun(request=OfficeRequest(request='합성 자료 조사',targets=[dict(company='가상기업',
        corp_code=CORP,fiscal_year=2025,rcept_no=RECEIPT)]))
    target=run.request.targets[0]
    run.plans[target.key]={'subtopics':[{'id':'profitability','title':'수익성'},
                                      {'id':'stability','title':'재무 안정성'}]}
    run.findings[target.key]=[{'subtopic_id':s['id'],'status':'draft','summary':'조사 설명 [S1]',
        'evidence_ids':['S1'],'limitations':[],'question_results':[]} for s in run.plans[target.key]['subtopics']]
    run.evidences[target.key]=[{'evidence_id':'S1','text':'단위: 원\n매출액 | 1,000 | 900',
        'source_file':'a.xml','chunk_id':'c1','source_xpath':'/TABLE[1]','context_key':'공통 대상 정보'}]
    run.drafts[target.key]='## 요약\n전체 설명\n\n## 수익성\n수익 설명 [S1]\n\n## 재무 안정성\n안정성 설명 [S1]'
    return run,target


@pytest.mark.parametrize('value,label', [(0.10745,'match'), (10.745,'mismatch')])
def test_operating_margin_base_item_does_not_change_ratio_into_amount(value,label):
    rows=[dict(account_nm=name,account_id=identifier,sj_div='CIS',fs_div='CFS',rcept_no=RECEIPT,
               thstrm_amount=amount,ord=i) for i,(name,identifier,amount) in enumerate([
        ('매출액','ifrs-full_Revenue',1066330738953),('영업이익','dart_OperatingIncomeLoss',1145784823)])]
    claim=Claim(id='C1',text=f'영업이익률 {value}%',item='영업이익률',base_item='영업이익',
        value=value,unit='%',year=2025,scope='consolidated')
    result=judge(claim,AccountStore(fetch=lambda *a:rows),CORP,2025,RECEIPT)
    assert result.label==label and result.account_nm=='영업이익/매출액'
    assert result.db_value_won < 1
    from fin_research.tools.financial_expression import requirement_key
    assert requirement_key('영업이익률',base_item='영업이익')==requirement_key('영업이익률')


@pytest.mark.parametrize('item,unit', [('영업이익','%'),('영업이익률','원')])
def test_incompatible_measurement_is_not_a_numeric_error(item,unit):
    result=judge(Claim(id='C1',text='비교 대상',item=item,value=1,unit=unit),
                 AccountStore(fetch=lambda *a:[]),CORP,2025,RECEIPT)
    assert result.label=='unverifiable' and result.reason_code=='unclear_basis'


def test_meeting_uses_changes_and_keeps_blocking_agenda_without_raw_ledger():
    run,target=state()
    run.fact_ledger[target.key]=[{'id':'F1','value':'1'*4000}]
    run.meetings=[{'revision':1,'finding_fingerprints':{
        target.key+':'+f['subtopic_id']:finding_digest(f) for f in run.findings[target.key]}}]
    run.findings[target.key][0]['summary']='변경된 설명 [S1]'
    run.verification=Verification(issues=[Issue(code='mismatch',severity='blocking',detail='수치 확인',
        target_key=target.key,subtopic_ids=['profitability']),Issue(code='review',detail='긴 원문 '*500)])
    packet=meeting_packet(run,'C',{'question':{'text':'변경 사항은?'},'transcript':[]})
    assert [f['subtopic_id'] for f in packet['changed_findings'][target.key]]==['profitability']
    assert packet['unchanged_topics']==[target.key+':stability']
    assert packet['current_issues'][0]['severity']=='blocking'
    assert packet['current_issues'][0]['detail']=='수치 확인'
    assert packet['current_issues'][1]['detail_available_in']=='verification.issues'
    assert '긴 원문 '*500 not in json.dumps(packet,ensure_ascii=False)
    assert 'fact_ledger' not in packet and '1'*4000 not in json.dumps(packet)
    assert packet['question']['text']=='변경 사항은?'


def test_korean_report_headings_reach_e_unit_with_full_source():
    run,target=state()
    packets=[packet for _,packet,_ in review_units(run,True)]
    assert '수익 설명' in packets[0]['draft'] and '안정성 설명' not in packets[0]['draft']
    assert '안정성 설명' in packets[1]['draft']
    assert packets[0]['source_cards'][0]['text']==run.evidences[target.key][0]['text']
    assert packets[0]['source_cards'][0]['source_xpath']=='/TABLE[1]'
    assert packets[0]['source_cards'][0]['context_key']=='공통 대상 정보'


def test_unchanged_extraction_survives_page_move_and_unrelated_source_change(monkeypatch):
    from fin_research.verify.nodes import claim_extract
    calls=[]
    text='매출액 1000원 [S1, S2]'
    async def extract(*a,**k):
        calls.append(1)
        return ClaimExtraction(claims=[ClaimDraft(text=text,item='매출액',value=1000,unit='원',page=1)])
    monkeypatch.setattr(claim_extract,'ainvoke_structured',extract)
    cache={}
    async def check():
        lineage=[{'evidence_id':'S1','text':'첫째'},{'evidence_id':'S2','text':'둘째'}]
        await claim_extract._extract_batches(SimpleNamespace(model_name='fake'),'추출','회사',
            [f'[p.1]\n{text}'],1,cache=cache,lineage=lineage)
        shifted=await claim_extract._extract_batches(SimpleNamespace(model_name='fake'),'추출','회사',
            [f'[p.9]\n{text}'],1,cache=cache,lineage=lineage+[{'evidence_id':'S3','text':'무관'}])
        assert len(calls)==1 and shifted[0].claims[0].page==9
        changed=deepcopy(lineage);changed[1]['text']='바뀐 인용 원문'
        await claim_extract._extract_batches(SimpleNamespace(model_name='fake'),'추출','회사',
            [f'[p.9]\n{text}'],1,cache=cache,lineage=changed)
        assert len(calls)==2
        await claim_extract._extract_batches(SimpleNamespace(model_name='fake'),'추출','회사',
            [f'[p.9]\n{text}'],1,cache=cache,lineage=changed,cache_context={'scope':'separate'})
        assert len(calls)==3  # 동일 문장도 다른 승인 대상·기준의 추출을 공유하지 않는다.
    asyncio.run(check())


def test_writer_reuses_only_checked_section_and_invalidates_source_change():
    from fin_research.research.nodes.writer import write_checked
    class Model:
        model_name='fake'
        calls=0
        async def ainvoke(self,*a):
            self.calls+=1
            return AIMessage('매출액은 1000원 [S1]입니다.')
    model,cache=Model(),{}
    async def check():
        async def write(dependencies):
            return await write_checked(model,'작성','수익성','매출액 1000원 [S1]',{'S1'},'대체',
                '회사','2025',section_cache=cache,cache_dependencies=dependencies)
        first=await write(['원문 해시 1'])
        assert await write(['원문 해시 1'])==first and model.calls==1
        await write(['원문 해시 2'])
        assert model.calls==2
        # 저장된 본문을 변조해도 현재 출처·숫자 검사에서 거부한다.
        for record in cache.values():record['text']='매출액은 2000원 [S1]입니다.'
        await write(['원문 해시 2'])
        assert model.calls==3
    asyncio.run(check())


def test_generated_ledger_is_excluded_only_on_exact_match():
    from sai_research_office.fact_ledger import ledger_table
    from sai_research_office.report_parts import verification_report
    run,target=state()
    fact=dict(id='F1',label='매출액',value='1000',unit='원',source_ids=['S1'],metric='revenue',
              context=dict(year=2025,scope='consolidated',rcept_no=RECEIPT),verification='verified')
    run.fact_ledger[target.key]=[fact]
    run.drafts[target.key]=ledger_table([fact])+'\n\n## 수익성\n매출액 1000원 [S1]'
    filtered,checked=verification_report(run,target)
    assert len(checked)==1 and '사실 ID' not in filtered and '매출액 1000원' in filtered
    run.drafts[target.key]=run.drafts[target.key].replace('1,000원','2,000원')
    filtered,checked=verification_report(run,target)
    assert checked==[] and '2,000원' in filtered


@pytest.mark.parametrize('phase,limit', [('meeting',3072),('meeting_reply',3072),
    ('research_report',3584),('guard_report',6144)])
def test_router_uses_phase_limit_and_preserves_independent_review(monkeypatch,phase,limit):
    from fin_research.llm import router
    from fin_research.llm.agent_scope import AgentScope,agent_scope
    from sai_research_office.token_budget import OfficeBudget,workload_plan,NEW_RUN_TOKEN_LIMIT
    options=[]
    monkeypatch.setattr(router,'get_chat_model',lambda name,**kw:options.append(kw) or SimpleNamespace())
    with agent_scope(AgentScope('E','gpt6','역할',lambda *a:None,phase=phase)):
        router.get_llm_for_role('office_agent',budget=OfficeBudget(plan=workload_plan(600000)))
    assert options[0]['max_tokens']==limit
    assert options[0]['callbacks'][0].output_limit==limit
    assert output_contract('guard_report')['max_tokens']==4096
    assert NEW_RUN_TOKEN_LIMIT==800000 and OfficeRequest.model_fields['max_total_tokens'].default==800000
