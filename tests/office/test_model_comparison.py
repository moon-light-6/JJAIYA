"""외부 모델·DB 없이 고정 입력·승인 경계·오류 집계·배치 재개를 검증한다."""
import asyncio
import json
from pathlib import Path
import pytest
from sai_research_office.models import OfficeRun, OfficeRequest
from sai_research_office.store import RunStore
from evaluation.office_snapshot import export_snapshot,load_snapshot,FrozenAccounts,SnapshotBackend
from evaluation.office_compare import prepare_batch,continue_batch,review_app,trial_metrics,DEFAULT_MODELS


def snapshot(tmp_path):
    request=OfficeRequest(request='평가 기업의 수익성만 조사',mode='live',targets=[dict(company='평가용가상기업',corp_code='99999999',fiscal_year=2025,rcept_no='20260101000000')])
    run=OfficeRun(request=request);key=request.targets[0].key
    run.evidences[key]=[{'evidence_id':'S1','source_format':'db','source_file':'fin.dart_financial_accounts',
        'chunk_id':'sql:1','text':'2025년 매출액: 1000원'},
        {'evidence_id':'S2','source_format':'xml','source_file':'20260101000000.xml','chunk_id':'c1',
         'source_xpath':'/DOCUMENT/P[1]','text':'매출이 감소한 원인은 수요 감소입니다.'}]
    store=RunStore(tmp_path/'source');store.create(run)
    path=tmp_path/'snapshot.json';export_snapshot(store.root,run.run_id,path)
    return path,request.targets[0]


def test_snapshot_is_immutable_and_lookup_never_invents_missing_facts(tmp_path):
    path,target=snapshot(tmp_path);value=load_snapshot(path)
    accounts=FrozenAccounts(value['payload']['targets'][target.key]['facts'],target)
    assert accounts.account_lookup(target.corp_code,2025,'매출액').amount==1000
    assert accounts.account_lookup(target.corp_code,2025,'영업이익') is None
    assert not accounts.has_company_data(target.corp_code,2025,'separate')
    value['payload']['request']['request']='변경'
    path.write_text(json.dumps(value),encoding='utf-8')
    with pytest.raises(ValueError,match='해시'):load_snapshot(path)


def test_all_models_use_same_request_and_require_real_human_plan_approval(tmp_path):
    from fastapi.testclient import TestClient
    path,_=snapshot(tmp_path);folder=tmp_path/'batch'
    manifest=asyncio.run(prepare_batch(path,folder,DEFAULT_MODELS,mock=True))
    store=RunStore(folder/'office')
    assert len(manifest['trials'])==4
    assert all(store.get(t['run_id']).status=='awaiting_plan_approval' for t in manifest['trials'])
    client=TestClient(review_app(folder))
    assert client.post('/api/office/runs',json={}).status_code==409
    for trial in manifest['trials']:
        run=store.get(trial['run_id'])
        assert set(run.request.agent_models.values())=={DEFAULT_MODELS[trial['model']]}
        assert not run.findings
        root='/api/office/runs/'+run.run_id
        assert client.post(root+'/advance',json={}).status_code==409
        assert client.post(root+'/decisions/plan',json={'actor':'사람 검수자','approve':True}).status_code==200
    result=asyncio.run(continue_batch(folder))
    assert all(r['status']=='awaiting_final_approval' and r['report_ready'] for r in result['trials'])
    assert all(r['total_tokens']==0 for r in result['trials'])
    assert result['execution_mode']=='mock'
    assert (folder/'summary.csv').exists() and (folder/'comparison.md').exists()
    # 재개를 반복해도 완료된 작업을 중복 실행하지 않는다.
    assert asyncio.run(continue_batch(folder))['trials']==result['trials']


def test_error_metrics_separate_output_errors_from_guard_failures(tmp_path):
    path,_=snapshot(tmp_path)
    run=OfficeRun(request=OfficeRequest.model_validate(load_snapshot(path)['payload']['request']))
    run.guard_history=[{'passed':False}]
    events=[{'kind':k} for k in ['model_parse_error','agent_response_rejected','agent_task_failed','task_failed']]
    result=trial_metrics(run,events,{'model':'gpt','run_id':run.run_id})
    assert result['output_error_count']==2
    assert result['agent_task_failures']==1
    assert result['guard_failures']==1


def test_parser_observer_counts_recovered_format_errors_without_raw_content():
    from langchain_core.language_models.fake_chat_models import FakeListChatModel
    from fin_research.llm.output_parser import PARSE_OBSERVER,ainvoke_structured
    from sai_research_office.agents import AgentReply
    seen=[];token=PARSE_OBSERVER.set(lambda *args:seen.append(args))
    try:
        model=FakeListChatModel(responses=['잘못된 출력','{"speech":"수정된 출력"}'])
        result=asyncio.run(ainvoke_structured(model,'테스트',AgentReply,max_retries=1))
        assert result.speech=='수정된 출력'
        assert seen==[('AgentReply',1,True)]
    finally:PARSE_OBSERVER.reset(token)


def test_snapshot_backend_uses_frozen_search_and_accounts_without_external_connections(tmp_path):
    """실제 백엔드의 자료 준비를 고정 입력으로 대체하고 외부 연결이 없어도 조회하는지 확인한다."""
    path,target=snapshot(tmp_path)
    backend=SnapshotBackend(load_snapshot(path));backend.root=tmp_path/'runtime'
    data=asyncio.run(backend.prepare(target))
    assert data.account_store.lookup(target.corp_code,2025,'매출액').amount==1000
    results=data.search_tools.session(target)('매출 감소',5)
    assert [r['chunk_id'] for r in results]==['c1']
    assert results[0]['source_xpath']=='/DOCUMENT/P[1]'


def test_request_error_observer_records_only_role_and_exception_type():
    """요청 실패를 집계하면서 오류 본문 속 비밀 값이 기록되지 않게 한다."""
    from fin_research.llm.budget import Budget,BudgetCallbackHandler,CALL_ERROR_OBSERVER
    seen=[];token=CALL_ERROR_OBSERVER.set(lambda *args:seen.append(args))
    try:
        BudgetCallbackHandler(Budget(),'D.researcher').on_llm_error(ValueError('비밀 값'))
        assert seen==[('D.researcher','ValueError')]
    finally:CALL_ERROR_OBSERVER.reset(token)
