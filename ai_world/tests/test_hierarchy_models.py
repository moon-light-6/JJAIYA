"""네 모델 고정 구성과 리더 선택을 실제 API 없이 검증한다."""
import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

from aiworld24.hierarchy_models import LEADER_MODELS, CHIEF_MODELS, FIXED_CHIEFS, fixed_assignment
from aiworld24.llm_backends import DeepSeekBackend, make_backend, parse_model_spec, PROVIDERS
from aiworld24.llm_mock import MockBackend
from test_composition import FakeOpenAIClient
from test_regression_integration import server

ROOT=Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('leader_model',LEADER_MODELS)
def test_fixed_assignment_has_distinct_chiefs_gpt_workers_and_selectable_leader(leader_model):
    a=fixed_assignment(list('ABCDEFGHIJ'),leader_model)
    assert a['A']['model']==leader_model and a['A']['provider']==LEADER_MODELS[leader_model]
    assert {i:a[i]['model'] for i in 'BCDE'}==CHIEF_MODELS
    assert {a[i]['model'] for i in 'FGHIJ'}=={'gpt-6-luna'}
    assert a['D']['provider']=='google' and a['E']['provider']=='deepseek'


@pytest.mark.parametrize('model',LEADER_MODELS)
def test_web_mock_records_all_four_models_and_regression_keeps_them(server,model):
    server.start(server.StartReq(mode='mock',society_mode='hierarchy',ordinary_agents=8,
        leader_model=model,turns=2,delay=0,max_tokens_total=None,max_cost=None))
    run=server.HUB.run
    assert run.error is None
    assert run.engine.hierarchy.leader=='A' and run.engine.hierarchy.chiefs==FIXED_CHIEFS
    assert run.assignment==fixed_assignment(list('ABCDEFGH'),model)
    assert len(run.rts)==4 and all(rt.cost==0 for rt in run.rts)
    assert {i:run.engine.roles[i] for i in 'ABCDE'}==dict(zip('ABCDE',['SP10','SP11','SP12','SP13','SP14']))
    meta=json.loads((server.LOGS/run.saved/'meta.json').read_text(encoding='utf8'))
    assert meta['config']['hierarchy']['leader_model']==model
    before={i:{k:v[k] for k in ('slot','provider','model')} for i,v in run.assignment.items()};source=run.saved
    server.start(server.StartReq(regress_from=source,leader_model='gpt-6-luna',seed=9,
                                 delay=0,max_tokens_total=None,max_cost=None))
    assert server.HUB.run.error is None and server.HUB.run.assignment==before


@pytest.mark.parametrize('kw',[{'leader_id':'B'},{'initial_chiefs':{'berry':'C','fish':'B','water':'D','materials':'E'}}])
def test_web_rejects_override_of_fixed_residents_before_start(server,kw):
    with pytest.raises(HTTPException) as error:
        server.start(server.StartReq(mode='mock',society_mode='hierarchy',ordinary_agents=8,**kw))
    assert error.value.status_code==400 and server.HUB.run is None


def test_missing_deepseek_key_rejected_before_any_backend_creation(server,monkeypatch):
    for spec in PROVIDERS.values():
        for key in spec['key_envs']:monkeypatch.delenv(key,raising=False)
    for key in ['OPENAI_API_KEY','ANTHROPIC_API_KEY','GEMINI_API_KEY']:
        monkeypatch.setenv(key,'test-not-a-real-key')
    monkeypatch.setattr(server,'BACKEND_FACTORY',lambda *args:pytest.fail('API client must not be created'))
    with pytest.raises(HTTPException,match='DEEPSEEK_API_KEY'):
        server.start(server.StartReq(mode='llm',confirm_paid=True,society_mode='hierarchy',ordinary_agents=6,
                                     max_tokens_total=None,max_cost=None))
    assert server.HUB.run is None


def test_meta_lists_the_four_allowed_leader_models_and_fixed_roles(server,monkeypatch):
    monkeypatch.setattr(server.OpenAIBackend,'DEFAULT_MODEL','gpt-6-luna',raising=False)
    data=server.meta()['hierarchy']
    assert {x['model']:x['provider'] for x in data['leader_models']}==LEADER_MODELS
    assert data['fixed_chiefs']==FIXED_CHIEFS and data['chief_models']==CHIEF_MODELS
    assert data['worker_model']=='gpt-6-luna'


def test_deepseek_uses_json_object_schema_prompt_and_token_usage():
    client=FakeOpenAIClient()
    backend=make_backend('deepseek','deepseek-flash',client=client,max_tokens=2048)
    assert isinstance(backend,DeepSeekBackend)
    result=backend.complete('system','user',{'type':'object','properties':{'ok':{'type':'integer'}}})
    assert client.kw['response_format']=={'type':'json_object'}
    assert client.kw['max_tokens']==2048 and 'max_completion_tokens' not in client.kw
    assert 'JSON schema' in client.kw['messages'][0]['content'] and '"properties"' in client.kw['messages'][0]['content']
    assert result.input_tokens==10 and result.output_tokens==5
    assert parse_model_spec('deepseek-flash')==('deepseek','deepseek-flash')


def test_claude_schema_constraints_are_transformed_without_changing_local_rules():
    from types import SimpleNamespace
    from aiworld24.llm_backends import AnthropicBackend
    from aiworld24.hierarchy import REPORT_SCHEMA, validate_schema, mock_response
    import copy
    seen={}
    def create(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(type='text',text='{}')],stop_reason='end_turn',
                               usage=SimpleNamespace(input_tokens=1,output_tokens=1))
    schema=copy.deepcopy(REPORT_SCHEMA)
    schema['properties']['report_turn']['minimum']=0
    original=copy.deepcopy(schema)
    backend=AnthropicBackend(client=SimpleNamespace(messages=SimpleNamespace(create=create)))
    backend.complete('system','user',schema)
    assert schema==original and schema['properties']['report_turn']['minimum']==0
    assert 'minimum' not in seen['output_config']['format']['schema']['properties']['report_turn']


def test_cmd_leader_selection_and_resume_keep_saved_assignment(tmp_path):
    args=[sys.executable,'scripts/run_hierarchy.py','--backend','mock','--agents','6',
          '--turns','2','--output',str(tmp_path)]
    first=subprocess.run(args+['--leader-model','deepseek-flash','--stop-after','1'],cwd=ROOT,
                         capture_output=True,text=True,encoding='utf8',errors='replace',timeout=45)
    assert first.returncode==0,first.stdout+first.stderr
    checkpoint=next(tmp_path.glob('*/checkpoint.json'))
    source=json.loads(checkpoint.read_text(encoding='utf8'))
    assert source['assignment']==fixed_assignment(list('ABCDEF'),'deepseek-flash')
    continued=subprocess.run(args+['--resume',str(checkpoint)],cwd=ROOT,capture_output=True,
                             text=True,encoding='utf8',errors='replace',timeout=45)
    assert continued.returncode==0,continued.stdout+continued.stderr
    metas=[json.loads(p.read_text(encoding='utf8')) for p in tmp_path.glob('*/meta.json')]
    resumed=next(m for m in metas if m.get('resumed_from'))
    assert resumed['agent_models']==source['assignment'] and resumed['max_turns']==2


def test_promoting_worker_does_not_change_its_model(server):
    server.start(server.StartReq(mode='mock',society_mode='hierarchy',ordinary_agents=8,
        leader_model='claude-haiku-5-5',turns=1,delay=0,max_tokens_total=None,max_cost=None))
    run=server.HUB.run
    run.engine._die(run.engine.world.agents['C'],'animal');run.engine.hierarchy.death_check()
    successor=run.engine.hierarchy.chiefs['fish']
    assert successor in 'FGH' and run.assignment[successor]['model']=='gpt-6-luna'


def test_each_chief_and_the_workers_model_can_be_chosen_and_defaults_stay_when_omitted():
    from aiworld24.hierarchy_models import WORKER_MODEL
    ids=list('ABCDEFGH')
    base=fixed_assignment(ids,'gpt-6-luna')
    assert {i:base[i]['model'] for i in 'BCDE'}==CHIEF_MODELS and base['F']['model']==WORKER_MODEL
    a=fixed_assignment(ids,'claude-haiku-5-5',{'B':'deepseek-flash','D':'gpt-6-luna'},'gemini-3.1-flash-lite')
    assert [a[i]['model'] for i in 'ABCDE']==['claude-haiku-5-5','deepseek-flash','claude-haiku-5-5','gpt-6-luna','deepseek-flash']
    assert all(a[i]['model']=='gemini-3.1-flash-lite' for i in 'FGH')
    assert a['B']['provider']=='deepseek' and a['F']['provider']=='google'
    assert [a[i]['slot'] for i in ids]==list(ids)


@pytest.mark.parametrize('kw',[{'chief_models':{'B':'not-a-model'}},{'worker_model':'gpt-4'},{'chief_models':{'F':'gpt-6-luna'}}])
def test_unknown_models_or_non_chief_slots_are_rejected(kw):
    with pytest.raises(ValueError):
        fixed_assignment(list('ABCDEFG'),'gpt-6-luna',kw.get('chief_models'),kw.get('worker_model'))


def test_web_chosen_chief_and_worker_models_reach_the_run_meta_and_regression(server):
    chosen={'B':'deepseek-flash','C':'gpt-6-luna','D':'claude-haiku-5-5','E':'gemini-3.1-flash-lite'}
    server.start(server.StartReq(mode='mock',society_mode='hierarchy',ordinary_agents=8,leader_model='claude-haiku-5-5',
                                 chief_models=chosen,worker_model='deepseek-flash',turns=1,delay=0,max_tokens_total=None,max_cost=None))
    run=server.HUB.run
    assert run.error is None and run.engine.hierarchy.chiefs=={'berry':'B','fish':'C','water':'D','materials':'E'}
    assert {i:run.assignment[i]['model'] for i in 'BCDE'}==chosen
    assert run.assignment['A']['model']=='claude-haiku-5-5' and all(run.assignment[i]['model']=='deepseek-flash' for i in 'FGH')
    meta=json.loads((server.LOGS/run.saved/'meta.json').read_text(encoding='utf8'))
    assert meta['config']['hierarchy']['chief_models']==chosen and meta['config']['hierarchy']['worker_model']=='deepseek-flash'
    before={i:v['model'] for i,v in run.assignment.items()}
    server.start(server.StartReq(regress_from=run.saved,seed=9,delay=0,max_tokens_total=None,max_cost=None))
    assert server.HUB.run.error is None and {i:v['model'] for i,v in server.HUB.run.assignment.items()}==before


def test_model_choice_is_only_for_fixed_roles(server):
    with pytest.raises(HTTPException) as error:
        server.start(server.StartReq(mode='mock',society_mode='hierarchy',ordinary_agents=8,organization_condition='gpt_all',
                                     worker_model='deepseek-flash'))
    assert error.value.status_code==400 and server.HUB.run is None


def test_deepseek_chief_cap_is_separate_and_saved(server,monkeypatch):
    from aiworld24.llm_mock import _json_after
    seen={}
    original=MockBackend.complete
    monkeypatch.setattr(MockBackend,'name',property(lambda self: 'deepseek' if self.model=='deepseek-flash' else 'mock'))
    def complete(self,system,user,schema):
        obs=_json_after(user,'ORGANIZATION OBSERVATION (JSON):\n')
        if obs and obs['stage'] in ('chief_report','query_reply'):
            seen[(obs['you']['id'],obs['stage'])]=self.max_tokens
        return original(self,system,user,schema)
    monkeypatch.setattr(MockBackend,'complete',complete)
    server.start(server.StartReq(mode='mock',society_mode='hierarchy',ordinary_agents=13,turns=2,delay=0,
        hierarchy_settings=server.HierarchySettings(deepseek_chief_tokens=8192),max_tokens_total=None,max_cost=None))
    run=server.HUB.run
    assert run.error is None
    assert seen=={(i,'chief_report'):(8192 if i=='E' else 2048) for i in 'BCDE'}
    checkpoint=json.loads((server.LOGS/run.saved/'checkpoint.json').read_text(encoding='utf8'))
    assert checkpoint['config']['hierarchy']['deepseek_chief_tokens']==8192
    run.engine.hierarchy.ask('E','query_reply',{'question':'Current needs?'})
    run.engine.hierarchy.ask('B','query_reply',{'question':'Current needs?'})
    assert seen[('E','query_reply')]==8192 and seen[('B','query_reply')]==512
