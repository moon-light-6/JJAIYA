"""검증 한계의 재검색 방지·숫자 보존·미완료 문서 질문 선택을 외부 API 없이 평가한다."""
import asyncio
from sai_research_office.models import OfficeRun, Verification, Issue
from sai_research_office.guard import record
from sai_research_office.retry_policy import normalize_issue, pending_finding, selected_for_kind
from sai_research_office.departments import collecting
from sai_research_office.backends import MockBackend, verdict_topics
from sai_research_office.models import OfficeRequest


def request():
    return OfficeRequest(request='재무 조사 보완 평가',targets=[dict(company='평가용가상기업',
        corp_code='99999999',fiscal_year=2025,rcept_no='20260101000000')])


def state():
    """숫자·완료 질문·반복 종료 질문·미완료 질문이 섞인 조사 결과를 만든다."""
    run=OfficeRun(request=request())
    key=run.request.targets[0].key
    run.findings[key]=[{'subtopic_id':'profitability','status':'partial','retryable':True,
        'evidence_ids':[], 'summary':'확인된 숫자', 'question_results':[
          {'task_kind':'numeric','status':'draft','retryable':False,'numbers':[{'metric':'roe'}]},
          {'question':'확인된 설명','status':'draft','retryable':True},
          {'question':'반복된 검색','status':'partial','retryable':True,'stop_reason':'repeated_query'},
          {'question':'아직 실행하지 않은 질문','status':'insufficient_evidence','retryable':True,'stop_reason':'pending'}]}]
    return run,key


def test_structural_limits_never_become_search_requests_even_when_llm_repeats_them():
    run,key=state()
    for code in ('verdict_unverifiable','verdict_not_found','semantic_review_required'):
        issue=normalize_issue(run,Issue(code=code,detail='검증 한계',target_key=key,
                     subtopic_ids=['profitability'],retryable=True))
        assert not issue.retryable
        assert issue.detail=='검증 한계'
    result=Verification(issues=[issue],details={'guard_llm':{'speech':'검증 한계', 'issues':[issue.model_copy(update={'retryable':True}).model_dump()]}})
    errors=record(run,'collection',result,lambda *a,**k:None)
    assert not errors and result.issues
    assert all(not i.retryable for i in result.issues)


def test_document_retry_does_not_rerun_completed_numeric_lookup_or_terminal_queries():
    run,key=state()
    selected={key:['profitability']}
    assert selected_for_kind(run,selected,'numeric')=={}
    assert selected_for_kind(run,selected,'document')==selected
    run.findings[key][0]['question_results'].pop()
    assert selected_for_kind(run,selected,'document')=={}
    assert not pending_finding(run.findings[key][0])


def test_real_numeric_mismatch_remains_blocking_and_targets_its_topic_only():
    run,key=state()
    issue=Issue(code='verdict_mismatch',detail='실제 수치 불일치',severity='blocking',
                target_key=key,subtopic_ids=['profitability'],retryable=True)
    run.verification=Verification(issues=[issue])
    assert selected_for_kind(run,{key:['profitability']},'numeric')=={key:['profitability']}
    assert record(run,'collection',run.verification,lambda *a,**k:None)
    detail={'claims':[{'id':'C1','item':'ROE'}]}
    verdict={'claim_id':'C1'}
    assert verdict_topics(detail,verdict,run.findings[key])==['profitability']


def test_dispatch_skips_numeric_worker_for_explanation_only_repair():
    run,key=state()
    calls=[]
    class Spy(MockBackend):
        async def _collect_tools(self,state,selected):
            from fin_research.llm.agent_scope import CURRENT_AGENT
            calls.append((CURRENT_AGENT.get().agent_id,selected))
    backend=Spy()
    async def check():
        async with backend.session(run,lambda *a,**k:None):
            await collecting(backend,run,{key:['profitability']})
    asyncio.run(check())
    assert calls==[('D',{key:['profitability']})]


def test_report_rewrite_request_is_not_suppressed_by_completed_research():
    """검색할 질문이 없어도 보고서 자체의 누락은 F의 재작성 대상으로 유지한다."""
    run,key=state()
    run.findings[key][0]['question_results']=[]
    run.findings[key][0]['status']='draft'
    issue=Issue(code='report_missing_requirement',detail='보고서에서 확인한 원인을 누락했습니다.',
                target_key=key,subtopic_ids=['profitability'],retryable=True)
    assert record(run,'report',Verification(issues=[issue]),lambda *a,**k:None)
    # 같은 내용이라도 AI 검토 의견이면 재작성을 강제하지 않고 경고로 남긴다.
    result=Verification(details={'guard_llm':{'speech':'작성 보완 필요','issues':[issue.model_dump()]}})
    assert not record(run,'report',result,lambda *a,**k:None)
    assert [i.severity for i in result.issues]==['warning']


def test_non_searchable_warning_does_not_repeat_research_but_requires_human_ack(tmp_path):
    """검증 한계는 재검색하지 않되 최종 승인에서 사람이 반드시 확인하게 한다."""
    import pytest
    from sai_research_office.service import OfficeService
    from sai_research_office.store import RunStore, Conflict
    from sai_research_office.models import Decision
    class LimitedVerifier(MockBackend):
        async def verify(self,run,*,final):
            return Verification(issues=[Issue(code='verdict_unverifiable',detail='지원 밖 지표는 확인하지 못했습니다.',
                target_key=run.request.targets[0].key,subtopic_ids=['profitability'],retryable=True)])
    service=OfficeService(RunStore(tmp_path),lambda mode:LimitedVerifier())
    async def check():
        run=await service.create(request())
        service.decide(run.run_id,'plan',Decision(actor='사람',approve=True))
        run=await service.advance(run.run_id)
        assert run.status=='awaiting_final_approval',run.error
        assert run.research_round==1
        assert not run.guard_retries
        assert run.verification.issues and all(not i.retryable for i in run.verification.issues)
        with pytest.raises(Conflict):
            service.decide(run.run_id,'final',Decision(actor='사람',approve=True))
        assert service.decide(run.run_id,'final',Decision(actor='사람',approve=True,
                    acknowledge_partial=True)).status=='completed'
    asyncio.run(check())
