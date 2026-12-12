"""토큰 절약이 독립 검증·출처·단위·미검토 표시를 약화하지 않는지 검사한다."""
import asyncio
from copy import deepcopy
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage

from sai_research_office.models import OfficeRun,OfficeRequest
from sai_research_office.token_budget import OfficeBudget,workload_plan
from fin_research.llm.budget import BudgetExceeded
from sai_research_office.verification_efficiency import collection_narrative,review_in_units


def run_state():
    """실제 회사·외부 연결과 무관한 두 주제의 원문과 조사 자료를 만든다."""
    run = OfficeRun(request=OfficeRequest(request='합성 자료 조사',mode='live',max_total_tokens=500000,targets=[dict(
        company='합성회사',corp_code='99999999',fiscal_year=2025,rcept_no='20260101000000')]))
    run.token_budget = workload_plan(500000)
    target = run.request.targets[0]
    run.plans[target.key] = {'company':target.company,'years':[2025],'scope':'consolidated','subtopics':[]}
    run.findings[target.key] = []
    run.evidences[target.key] = []
    for i,topic in enumerate(('profitability','stability'),1):
        run.plans[target.key]['subtopics'].append({'id':topic,'title':topic})
        run.findings[target.key].append({'subtopic_id':topic,'status':'draft',
            'summary':f'설명 {i} [S{i}]','evidence_ids':[f'S{i}'],'limitations':[],
            'question_results':[{'question':f'질문 {i}','status':'draft','explanation':f'설명 {i} [S{i}]'}]})
        run.evidences[target.key].append({'evidence_id':f'S{i}','source_file':'report.xml',
            'chunk_id':f'c{i}','source_xpath':f'/P[{i}]','text':f'완전한 원문 {i}'})
    run.drafts[target.key] = '## profitability\n설명 1 [S1]\n\n## stability\n설명 2 [S2]'
    return run,target


def test_input_reservations_calibrate_by_model_and_survive_resume():
    """응답 실측으로 입력 과예약을 줄이되 다른 모델·미확정 요청에는 적용하지 않는다."""
    budget = OfficeBudget(plan=workload_plan(500000))
    messages = [[HumanMessage('한국어 입력 자료입니다. '*700)]]
    params = {'model':'deepseek-test'}
    budget.reserve_request('first','E.office_agent',messages,4096,'guard_plan',params)
    first = budget.inflight['first']['tokens']
    budget.finish_request('first',{'input_tokens':2500,'output_tokens':300})
    budget.reserve_request('next','E.office_agent',messages,4096,'guard_collection',params)
    assert budget.inflight['next']['estimation_method']=='usage_calibrated'
    assert budget.inflight['next']['tokens'] < first//2
    budget.finish_request('next',{'input_tokens':2500,'output_tokens':300})
    restored = OfficeBudget(plan=budget.plan)
    restored.restore(budget.summary())
    restored.reserve_request('resumed','E.office_agent',messages,4096,'guard_collection',params)
    assert restored.inflight['resumed']['estimation_method']=='usage_calibrated'
    restored.finish_request('resumed',{'input_tokens':2500,'output_tokens':300})
    restored.reserve_request('other','E.office_agent',messages,4096,'guard_collection',{'model':'another-provider'})
    assert restored.inflight['other']['estimation_method']=='utf8_fallback'
    assert restored.summary()['final_verification_reserved_remaining']==100000


def test_provider_output_overrun_is_accounted_and_not_silently_accepted():
    """공급자가 추론을 포함한 출력 상한을 넘겨도 지출 기록은 먼저 보존한다."""
    budget = OfficeBudget(plan=workload_plan(500000))
    budget.reserve_request('call','E.claim_extractor',[[HumanMessage('추출')]],100,'verify_findings')
    with pytest.raises(BudgetExceeded,match='출력 예약 상한'):
        budget.finish_request('call',{'input_tokens':200,'output_tokens':500})
    assert budget.total_tokens==700 and not budget.inflight


def test_provider_limit_violation_requires_settings_review_not_a_larger_total(tmp_path):
    """출력 제한 위반을 전체 50만 토큰 소진으로 잘못 안내하지 않는다."""
    from fin_research.llm.budget import ProviderLimitViolation
    from sai_research_office.backends import MockBackend
    from sai_research_office.service import OfficeService
    from sai_research_office.store import RunStore
    class Violating(MockBackend):
        async def _plan_tools(self,run):
            raise ProviderLimitViolation('공급자가 출력 예약 상한을 초과했습니다.')
    run,_ = run_state()
    request = run.request.model_copy(update={'mode':'mock'})
    service = OfficeService(RunStore(tmp_path),lambda mode:Violating())
    result = asyncio.run(service.create(request))
    assert result.status=='action_required'
    assert result.error['code']=='ProviderLimitViolation'
    assert result.usage['total_tokens']==0


def test_extraction_does_not_downgrade_provider_limit_violation_to_missing_data(monkeypatch):
    """공급자가 무시한 출력 제한은 상위 실행으로 전달해 추가 유료 호출을 멈춘다."""
    from fin_research.llm.budget import ProviderLimitViolation
    from fin_research.verify.nodes import claim_extract
    monkeypatch.setattr(claim_extract,'resolve_company',lambda name:({'name':'합성회사','corp_code':'99999999',
        'reports':{'2025':{'rcept_no':'20260101000000'}}},None))
    monkeypatch.setattr(claim_extract,'available_years',lambda company:[2025])
    monkeypatch.setattr(claim_extract,'load_pages',lambda path:[(1,'매출액 1000원')])
    monkeypatch.setattr(claim_extract,'get_llm_for_role',lambda *a,**kw:SimpleNamespace(model_name='fake'))
    async def violation(*args,**kwargs):
        return [ProviderLimitViolation('공급자 출력 상한 위반')]
    monkeypatch.setattr(claim_extract,'_extract_batches',violation)
    with pytest.raises(ProviderLimitViolation):
        asyncio.run(claim_extract.claim_extract_node({'pdf_path':'unused.json','company':'합성회사'},{}))


def test_deepseek_native_output_limit_is_in_actual_payload():
    """API를 호출하지 않고 최종 HTTP 본문의 제한 키를 확인한다."""
    from fin_research.llm.client import DeepSeekChatOpenAI
    model = DeepSeekChatOpenAI(model='deepseek-test',api_key='fake',base_url='https://api.deepseek.com',
        max_tokens=2048,extra_body={'thinking':{'type':'disabled'}})
    payload = model._get_request_payload([HumanMessage('구조화 추출')])
    assert payload['max_tokens']==2048 and 'max_completion_tokens' not in payload
    assert payload['extra_body']['thinking']=={'type':'disabled'}


def test_structured_numbers_are_not_reextracted_but_document_text_remains():
    """C의 숫자 줄은 재추출하지 않으며 D의 원문 설명·비구조화 과거 자료는 남긴다."""
    run,target = run_state()
    finding = run.findings[target.key][0]
    finding['summary'] = 'CODE_NUMBERS_ONLY 1000원'
    finding['question_results'] = [{'task_kind':'numeric','numbers':[{'metric':'revenue','value':'1000'}],
        'summary':'CODE_NUMBERS_ONLY 1000원'}]
    text = collection_narrative(run,target)
    assert 'CODE_NUMBERS_ONLY' not in text and '설명 2' in text
    finding['question_results'] = []
    assert 'CODE_NUMBERS_ONLY' in collection_narrative(run,target)
    finding['question_results'] = [{'numbers':[{'metric':'revenue','value':'1000'}],
        'summary':'과거 혼합 설명과 숫자 1000원', 'component_status':{'explanation':'complete'}}]
    assert '과거 혼합 설명' in collection_narrative(run,target)


def test_e_rechecks_c_numbers_against_accounts_without_a_second_llm_extraction(tmp_path,monkeypatch):
    """E는 C의 성공 표시를 믿지 않고 기준 DB 값으로 다시 비교하며 틀린 값은 차단한다."""
    from sai_research_office.backends import LiveBackend
    from fin_research.verify.accounts import AccountStore
    from fin_research.verify import graph
    run,target = run_state()
    context = dict(company=target.company,corp_code=target.corp_code,year=2025,
                   scope=target.scope,rcept_no=target.rcept_no)
    number = dict(metric='revenue',value='1000',unit='원',context=context,source_ids=['S1'])
    run.findings[target.key] = [dict(subtopic_id='profitability',status='draft',summary='매출액: 1000원 [S1]',
        evidence_ids=['S1'],question_results=[dict(question='매출액은?',status='draft',task_kind='numeric',
            summary='매출액: 1000원 [S1]',numbers=[number],component_status={'explanation':'not_requested'})])]
    run.evidences[target.key] = [dict(evidence_id='S1',source_file='fin.dart_financial_accounts',
        chunk_id='db1',text='2025년 매출액: 1000원')]
    def forbidden():
        raise AssertionError('이미 구조화된 숫자를 LLM으로 다시 추출했습니다.')
    monkeypatch.setattr(graph,'build_graph',forbidden)
    backend = LiveBackend();backend.root=tmp_path
    (tmp_path/target.key).mkdir()
    value = [1000]
    async def prepare(_):
        store = AccountStore(fetch=lambda *a:[dict(account_nm='매출액',account_id='ifrs-full_Revenue',
            sj_div='CIS',fs_div='CFS',rcept_no=target.rcept_no,thstrm_amount=value[0],frmtrm_amount=900,ord=1)])
        return SimpleNamespace(account_store=store)
    backend.prepare=prepare
    async def check():
        first = await backend._verify_numbers(run,final=False)
        assert run.fact_ledger[target.key] and not any(i.severity=='blocking' for i in first.issues)
        value[0] = 900
        second = await backend._verify_numbers(run,final=False)
        assert not run.fact_ledger[target.key]
        assert any(i.code=='fact_mismatch' and i.severity=='blocking' for i in second.issues)
    asyncio.run(check())


def test_semantic_cache_reuses_only_same_e_review_and_final_crosscheck_always_runs():
    """원문 한 주제가 바뀌면 그 E 검토만 다시 수행하며 최종 전체 검토는 생략하지 않는다."""
    run,target = run_state()
    calls,events = [],[]
    class Team:
        context_coverage = {}
        def model_key(self,aid):
            assert aid=='E'
            return 'large'
        async def review(self,aid,phase,material):
            assert aid=='E'
            calls.append(deepcopy(material))
            return {'speech':'독립 검토','questions':[],'evidence_ids':[],
                'issues':[{'code':'source_unclear','detail':'해석 확인 필요','severity':'warning'}]}
    team = Team()
    backend = SimpleNamespace(emit=lambda kind,**fields:events.append((kind,fields)))
    data = {'numeric_verification':{'issues':[],'details':{}},'review_rule':'독립 검토'}
    async def check():
        first = await review_in_units(team,run,'guard_collection',data,backend)
        assert len(calls)==2 and len(first['issues'])==2
        await review_in_units(team,run,'guard_collection',data,backend)
        assert len(calls)==2
        from sai_research_office.feedback import record_feedback
        record_feedback(run, 'Agent Guard 보완 요청 (collection): 다른 업무의 자동 안내', 'agent_guard')
        await review_in_units(team,run,'guard_collection',data,backend)
        assert len(calls)==2  # 실제 내용·담당 보완이 같으면 자동 문구만으로 전부 다시 검토하지 않는다.
        run.evidences[target.key][0]['text']='수정된 완전한 원문'
        await review_in_units(team,run,'guard_collection',data,backend)
        assert len(calls)==3
        await review_in_units(team,run,'guard_report',data,backend)
        assert len(calls)==6
        await review_in_units(team,run,'guard_report',data,backend)
        assert len(calls)==7  # 최종 전체 정합성 검토는 매번 E가 수행한다.
        assert all(r['reviewer']=='E' for k,r in run.verification_cache.items() if k.startswith('semantic:'))
        assert any(k=='verification_reused' for k,_ in events)
        restored = OfficeRun.model_validate_json(run.model_dump_json())
        assert restored.verification_cache==run.verification_cache
    asyncio.run(check())


def test_search_packet_limits_whole_sources_and_rejects_unseen_citations():
    """제외된 원문을 근거로 충분 판정하지 못하게 하고 숫자·표 행은 자르지 않는다."""
    from fin_research.research.loop.evaluator import evidence_packet,EvidenceEvaluation,normalize_evaluation
    cards = [{'evidence_id':'S1','text':'이전 원문'*100,'source_file':'a.xml'},
        {'evidence_id':'S2','text':'새 원문'*100,'source_file':'a.xml'},
        {'evidence_id':'S3','text':'긴 표 행 '*3000,'source_file':'a.xml'}]
    packet = evidence_packet(cards,{'new_ids':['S2'],'previous':{'evidence_ids':['S1']}},limit=2000)
    assert {e['evidence_id'] for e in packet['items']}=={'S1','S2'}
    assert packet['coverage']['omitted']==1 and packet['items'][0]['text']==cards[1]['text']
    result = normalize_evaluation(EvidenceEvaluation(sufficient=True,reason='확인',evidence_ids=['S3'],
        missing_items=[],next_query=None),{'S1','S2'})
    assert not result.sufficient and result.evidence_ids==[]


def test_extraction_cache_reuses_quotes_but_invalidates_changed_source(monkeypatch):
    """추출 성공만 캐시하며 원문·인용문이 바뀌면 다시 호출한다."""
    from fin_research.verify.nodes import claim_extract
    from fin_research.verify.state import ClaimExtraction,ClaimDraft
    calls=[]
    async def extract(*args,**kwargs):
        calls.append(1)
        return ClaimExtraction(claims=[ClaimDraft(item='매출액',text='매출액 1000원',value=1000,unit='원')])
    monkeypatch.setattr(claim_extract,'ainvoke_structured',extract)
    cache = {}
    async def check():
        for lineage in (['same'],['same'],['changed']):
            result = await claim_extract._extract_batches(SimpleNamespace(model_name='fake-model'),
                '원문 추출','합성회사',['[p.1] 매출액 1000원'],1,cache=cache,lineage=lineage)
            assert isinstance(result[0],ClaimExtraction)
        assert len(calls)==2
    asyncio.run(check())
