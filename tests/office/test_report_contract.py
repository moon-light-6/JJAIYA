"""보고서 본문 계약과 형식 보완의 범위·E 독립 검증을 모의로 검사한다."""
import asyncio
import json
import re
from copy import deepcopy
from types import SimpleNamespace
import pytest
from langchain_core.messages import AIMessage
from fin_research.research.report_output import normalize_section,format_problems,ReportBodyError
from fin_research.research.nodes.writer import write_checked,check_section
from sai_research_office.models import OfficeRun,OfficeRequest,Issue,Verification,Decision
from sai_research_office.agents import AgentRuntime
from sai_research_office.report_format import repair_format_only


def run_state():
    """회사·출처가 서로 연결된 두 절의 합성 실행을 만든다."""
    run=OfficeRun(request=OfficeRequest(request='합성 보고서',targets=[dict(company='가상회사',corp_code='99999999',
        fiscal_year=2025,rcept_no='20260101000000')]))
    target=run.request.targets[0]
    run.evidences[target.key]=[dict(evidence_id='S1',text='매출액 1000원',source_file='a.xml',chunk_id='c1')]
    run.plans[target.key]={'subtopics':[{'id':'profitability','title':'수익성','questions':['질문']},
                                     {'id':'stability','title':'재무 안정성','questions':['질문']} ]}
    run.findings[target.key]=[dict(subtopic_id=s['id'],status='draft',summary='설명 [S1]',
        evidence_ids=['S1'],limitations=[],question_results=[]) for s in run.plans[target.key]['subtopics']]
    envelope=json.dumps(dict(section='수익성',section_body='매출액은 1000원 [S1]입니다.'),ensure_ascii=False)
    run.drafts[target.key]='# 보고서\n\n## 수익성\n```json\n'+envelope+'\n```\n\n## 재무 안정성\n다른 절 [S1]\n'
    run.verification=Verification(issues=[Issue(code='format_error',detail='JSON 포장 노출',severity='blocking',
        category='actual_error',check_kind='semantic',responsible_agents=['F'],target_key=target.key,subtopic_ids=['profitability'])])
    return run,target


def test_writer_and_meeting_instructions_have_separate_contracts():
    run,target=run_state()
    runtime=AgentRuntime(run,lambda *a,**k:None)
    runtime.run.agent_states['F']['memory']=[{'kind':'own_statement','text':'회의 speech JSON을 반복하라'}]
    writer=runtime.instruction('F','write_report',{})
    meeting=runtime.instruction('F','meeting',{})
    assert 'Follow the requested JSON schema' not in writer
    assert 'Return only the requested report section body' in writer
    assert json.loads(writer.split('\n',1)[1])['own_memory']==[]
    assert 'Follow the requested JSON schema' in meeting


@pytest.mark.parametrize('field', ['section_body','section_text'])
def test_known_envelope_preserves_body_limits_and_references(field):
    raw=json.dumps({field:'매출액은 1000원 [S1]입니다.','section':'수익성','agent_id':'F','phase':'write_report',
        'evidence_ids':['S1','S2'],'limitations':['세부 원인을 확인하지 못했습니다.'],
        'uncertain_points':['추가 원문 확인이 필요합니다.'],'needs_human_review':True},ensure_ascii=False)
    body=normalize_section('```json\n'+raw+'\n```','수익성',{'S1','S2'})
    assert body.startswith('매출액은 1000원 [S1]입니다.')
    assert '세부 원인을 확인하지 못했습니다.' in body and '추가 원문 확인이 필요합니다.' in body
    assert '[S2]' in body and '사람의 확인' in body and not format_problems(body)


@pytest.mark.parametrize('change', [
    {'speech':'회의 발언','questions':[]}, {'section_body':'본문','unknown_fact':'삭제하면 안 되는 내용'},
    {'section_body':'본문','section_text':'다른 본문'}, {'section_body':'본문','section':'다른 절'},
    {'section_body':'본문','evidence_ids':['S999']}, {'section_body':'본문','agent_id':'E'}])
def test_ambiguous_meeting_or_unseen_data_is_not_silently_discarded(change):
    with pytest.raises(ReportBodyError):normalize_section(json.dumps(change,ensure_ascii=False),'수익성',{'S1'})


def test_writer_unwraps_locally_without_another_model_call():
    calls=[]
    class Model:
        """이전 실제 응답의 section_body 포장을 재현한다."""
        model_name='fake'
        async def ainvoke(self,*a):
            calls.append(1)
            return AIMessage(json.dumps(dict(section_body='매출액은 [[FACT:F1]]입니다.',section='수익성',
                evidence_ids=['S1'],limitations=[]),ensure_ascii=False))
    fact=dict(id='F1',value='1000',unit='원',source_ids=['S1'],verification='verified')
    text,warning=asyncio.run(write_checked(Model(),'본문 작성','수익성','매출액 1000원 [S1]',{'S1'},'대체',
        '가상회사','2025',fact_ledger=[fact]))
    assert len(calls)==1 and warning is None
    assert '1,000원 [S1]' in text and not format_problems(text)
    assert check_section('```json\n{"section_body":"매출액 1000원 [S1]"}\n```','매출액 1000원 [S1]',{'S1'})


def test_only_affected_e_cache_is_invalidated_and_other_bytes_stay_identical():
    run,target=run_state()
    before=deepcopy(run.evidences)
    key='semantic:'+target.key+':stability:guard_report'
    cached={'fingerprint':'kept','review':{'issues':[]}}
    run.verification_cache[key]=deepcopy(cached)
    run.verification_cache['semantic:'+target.key+':profitability:guard_report']={'review':{'issues':[run.verification.issues[0].model_dump()]}}
    other=run.drafts[target.key].split('## 재무 안정성',1)[1]
    assert repair_format_only(run,lambda *a,**k:None)
    assert '```json' not in run.drafts[target.key]
    assert run.drafts[target.key].split('## 재무 안정성',1)[1]==other
    assert run.evidences==before and run.verification_cache[key]==cached
    assert len(run.verification.issues)==1 and run.verification.issues[0].severity=='blocking'
    assert OfficeRun.model_validate_json(run.model_dump_json()).report_format_repairs


def test_real_numeric_error_prevents_format_only_shortcut():
    run,target=run_state()
    before=deepcopy(run.drafts)
    run.verification.issues.append(Issue(code='verdict_mismatch',detail='금액이 다름',severity='blocking',check_kind='numeric'))
    assert not repair_format_only(run,lambda *a,**k:None) and run.drafts==before


def test_unrecognized_json_does_not_partially_modify_report():
    run,target=run_state()
    run.drafts[target.key]+='\n```json\n{"section_body":"내용","new_field":"정보"}\n```'
    before=deepcopy(run.drafts)
    assert not repair_format_only(run,lambda *a,**k:None) and run.drafts==before


def test_format_repair_rechecks_changed_e_unit_and_global_review_only():
    from sai_research_office.verification_efficiency import review_in_units
    from sai_research_office.token_budget import workload_plan
    run,target=run_state();run.token_budget=workload_plan(600000)
    calls=[]
    class Team:
        """원문을 독립 검토하는 E의 호출 경계만 재현한다."""
        context_coverage={}
        def model_key(self,aid):return 'deepseek'
        async def review(self,aid,phase,material):
            assert aid=='E'
            packet=material['review_packet'];calls.append(packet.get('topic','global'))
            issues=[run.verification.issues[0].model_dump()] if '```json' in packet.get('draft','') else []
            return dict(speech='독립 검토',questions=[],evidence_ids=[],issues=issues)
    team=Team();backend=SimpleNamespace(emit=lambda *a,**k:None)
    data={'numeric_verification':{'issues':[],'details':{}},'review_rule':'독립 검토'}
    async def check():
        await review_in_units(team,run,'guard_report',data,backend)
        assert calls==['profitability','stability','global']
        assert repair_format_only(run,lambda *a,**k:None)
        run.correction_requests=[dict(revision=1,issue=run.verification.issues[0].model_dump())]
        await review_in_units(team,run,'guard_report',data,backend)
        assert calls==['profitability','stability','global','profitability','global']
    asyncio.run(check())


def test_unrepairable_summary_format_targets_summary_not_all_body_sections():
    from fin_research.research.state import Outline,OutlineSection
    from sai_research_office.report_format import affected_sections
    outline=Outline(sections=[OutlineSection(title=t,subtopic_ids=['profitability'],evidence_ids=['S1'])
                              for t in ('요약','수익성','결론')])
    text='## 요약\n```json\n{"speech":"회의용 응답"}\n```\n\n## 수익성\n정상 본문 [S1]\n'
    errors=[Issue(code='format_error',detail='JSON 포장 노출',severity='blocking')]
    assert affected_sections(text,errors,outline)=={'요약'}


def test_summary_format_retry_keeps_other_writer_sections_cached(monkeypatch):
    from fin_research.research.nodes import writer
    from fin_research.research.state import Brief,SubTopic,Finding,Outline,OutlineSection
    calls=[]
    class Model:
        """외부 호출 대신 작성 대상 절의 이름만 기록한다."""
        model_name='fake'
        async def ainvoke(self,messages):
            calls.append(re.search(r'섹션: (.+)',messages[1].content)[1])
            return AIMessage('공시에서 확인한 내용입니다 [S1].')
    monkeypatch.setattr(writer,'get_llm_for_role',lambda *a,**k:Model())
    brief=Brief(company='가상회사',years=[2025],objective='합성 검사',subtopics=[
        SubTopic(id='profitability',title='수익성',questions=['질문']),SubTopic(id='stability',title='재무 안정성',questions=['질문'])])
    findings=[Finding(subtopic_id=s.id,status='draft',summary='공시에서 확인한 내용입니다 [S1].',
        evidence_ids=['S1'],round=1) for s in brief.subtopics]
    outline=Outline(sections=[OutlineSection(title=t,subtopic_ids=ids,evidence_ids=['S1']) for t,ids in (
        ('요약',['profitability','stability']),('수익성',['profitability']),('재무 안정성',['stability']),('결론',['profitability','stability']))])
    state=dict(brief=brief,findings=findings,outline=outline)
    config={'configurable':{'writer_cache':{}}}
    async def check():
        first=await writer.writer_node(state,config)
        assert len(calls)==4
        config['configurable']['writer_format_corrections']={'요약':['회의용 JSON 대신 본문만 작성']}
        second=await writer.writer_node(state,config)
        assert len(calls)==5 and calls.count('요약')==2
        assert first.update['report']==second.update['report']
    asyncio.run(check())


@pytest.mark.parametrize('persistent_false_flag',[False,True])
def test_service_avoids_second_f_generation_but_never_skips_e(tmp_path,persistent_false_flag):
    from sai_research_office.backends import MockBackend
    from sai_research_office.service import OfficeService
    from sai_research_office.store import RunStore
    writes=[];checks=[]
    class Backend(MockBackend):
        """최종 형식 검사에서만 보완을 요구하는 모의 부서다."""
        async def _write_tools(self,run):
            writes.append(1)
            reports=await super()._write_tools(run)
            if not persistent_false_flag:
                for key,text in reports.items():
                    def wrap(match):
                        return match[1]+'```json\n'+json.dumps(dict(section='profitability',section_body=match[2].strip()),ensure_ascii=False)+'\n```\n'
                    reports[key]=re.sub(r'(?ms)(^## profitability\n)(.*?)(?=^## |\Z)',wrap,text)
            return reports
        async def _verify_numbers(self,run,*,final):
            result=await super()._verify_numbers(run,final=final)
            if final:
                checks.append(1)
                if persistent_false_flag or any('```json' in t for t in run.drafts.values()):
                    result.issues.append(Issue(code='format_error',detail='JSON 포장 노출',severity='blocking',
                        category='actual_error',check_kind='semantic',subtopic_ids=['profitability']))
            return result
    service=OfficeService(RunStore(tmp_path),lambda mode:Backend())
    async def check():
        run=await service.create(run_state()[0].request)
        service.decide(run.run_id,'plan',Decision(actor='사람',approve=True))
        result=await service.advance(run.run_id)
        assert len(writes)==1 and len(checks)==2
        assert result.status==('guard_failed' if persistent_false_flag else 'awaiting_final_approval')
        assert any(e['kind']=='report_format_repaired' for e in service.store.events(run.run_id))
    asyncio.run(check())
