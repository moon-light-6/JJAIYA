"""시작 전 임명, 웹·CMD 입력 및 저장된 조직 복원을 검증한다."""
import copy
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

from aiworld24.checkpoint import capture, restore
from aiworld24.config import load_config
from aiworld24.engine import Engine
from aiworld24.hierarchy import configure, starting_chiefs, DEPARTMENTS, VERSION
from aiworld24.llm import Runtime, make_llm_team
from aiworld24.llm_mock import MockBackend
from test_regression_integration import server

ROOT=Path(__file__).resolve().parents[1]
CHIEFS={'berry':'I','fish':'H','water':'G','materials':'F'}


def game():
    ids=list('ABCDEFGHIJ')
    cfg=configure(load_config({'num_agents':10,'agent_ids':ids,'agent_names':ids,'encounter_rate':0}),
                  'J',initial_chiefs=CHIEFS)
    rt=Runtime(MockBackend(3))
    return Engine(cfg,make_llm_team(ids,{i:rt for i in ids}),3),rt


def test_roles_exist_before_first_turn_and_leader_only_assigns_workers():
    eng,rt=game()
    assert eng.world.turn==0 and eng.hierarchy.chiefs==CHIEFS
    assert eng.roles['J']=='SP10' and eng.roles['I']=='SP11' and eng.roles['F']=='SP14'
    assert eng.events[0]['state']['organization']['chiefs']==CHIEFS
    assert '시작 전에 지정' in eng.cfg['agent_instructions']['J']
    assert '첫 턴에 서로 다른 주민 네 명' not in eng.cfg['agent_instructions']['J']
    eng.run_turn()
    decision=next(e['message'] for e in eng.events if e['type']=='organization_message' and e['stage']=='leader_decision')
    assert decision['appointments']==[]
    assert {r['agent'] for r in decision['assignments']}==set('ABCDE')
    assert eng.hierarchy.chiefs==CHIEFS and rt.calls==1
    assert next(e for e in eng.events if e['type']=='chief_appointments')['source']=='researcher'
    assert not any(e['type']=='command_invalid' for e in eng.events)
    eng.run_turn()
    assert rt.calls==11
    stages={e['agent']:e['stage'] for e in eng.events if e['type']=='organization_message' and e['turn']==2}
    assert all(stages[i]=='chief_report' for i in CHIEFS.values())


@pytest.mark.parametrize('chiefs',[
    {}, {'berry':'B'}, {'berry':'B','fish':'B','water':'D','materials':'E'},
    {'berry':'A','fish':'C','water':'D','materials':'E'},
    {'berry':'Z','fish':'C','water':'D','materials':'E'},
    {'berry':'B','fish':'C','water':'D','other':'E'},
])
def test_invalid_appointments_are_rejected_before_run(server,chiefs):
    # HTTP 형식 검증과 별도로, 실행 전 의미 검증에서 잘못된 배정을 거절한다.
    req=server.StartReq(mode='mock',society_mode='hierarchy',ordinary_agents=10,organization_condition='custom').model_copy(update={'initial_chiefs':chiefs})
    with pytest.raises(HTTPException) as error:server.start(req)
    assert error.value.status_code==400 and server.HUB.run is None


def test_leader_cannot_replace_researcher_chiefs():
    eng,_=game();original=eng.hierarchy.ask
    def ask(aid,stage,payload=None):
        answer=original(aid,stage,payload)
        if stage=='leader_decision':
            answer['appointments']=[{'department':d,'agent':a} for d,a in zip(DEPARTMENTS,'ABCD')]
        return answer
    eng.hierarchy.ask=ask;eng.run_turn()
    assert eng.hierarchy.chiefs==CHIEFS
    assert any(e['type']=='organization_message' and e['stage']=='leader_repair' for e in eng.events)
    assert not any(e['type']=='command_invalid' for e in eng.events)


@pytest.mark.parametrize('before_turns',[0,2])
def test_checkpoint_keeps_current_chiefs_and_exact_future(before_turns):
    eng,rt=game()
    for _ in range(before_turns):eng.run_turn()
    data=capture(eng,rt,'mock')
    resumed=restore(json.loads(json.dumps(data)),Runtime(MockBackend(0)))
    assert resumed.hierarchy.chiefs==CHIEFS
    for _ in range(2):eng.run_turn();resumed.run_turn()
    normalize=lambda e:json.loads(json.dumps([x for x in e.events if x['type']!='llm_call']))
    assert eng.snapshot()==resumed.snapshot()
    assert normalize(eng)==normalize(resumed)


def test_dead_chief_successor_survives_checkpoint_instead_of_reset_to_initial():
    eng,rt=game();eng.run_turn()
    eng._die(eng.world.agents['I'],'animal');eng.hierarchy.death_check()
    successor=eng.hierarchy.chiefs['berry']
    assert successor in 'ABCDE' and eng.roles[successor]=='SP11'
    restored=restore(json.loads(json.dumps(capture(eng,rt,'mock'))),Runtime(MockBackend(0)))
    assert restored.hierarchy.chiefs['berry']==successor
    assert restored.hierarchy.settings['initial_chiefs']==CHIEFS


def test_web_run_and_regression_keep_initial_appointments(server):
    server.start(server.StartReq(mode='mock',society_mode='hierarchy',ordinary_agents=10,
        leader_id='J',initial_chiefs=CHIEFS,organization_condition='gpt_all',gpt_model='gpt-test',
        turns=2,delay=0,max_tokens_total=None,max_cost=None))
    run=server.HUB.run
    assert run.error is None and run.engine.hierarchy.chiefs==CHIEFS
    meta=json.loads((server.LOGS/run.saved/'meta.json').read_text(encoding='utf8'))
    assert meta['config']['hierarchy']['initial_chiefs']==CHIEFS
    assert meta['config']['special_agent_types']['H']=='SP12'
    source=run.saved
    server.start(server.StartReq(regress_from=source,seed=8,delay=0,max_tokens_total=None,max_cost=None))
    assert server.HUB.run.error is None
    assert server.HUB.run.engine.hierarchy.chiefs==CHIEFS
    assert server.HUB.run.engine.hierarchy.leader=='J'


def test_omitted_api_mapping_uses_preselected_names_not_llm_appointments(server):
    server.start(server.StartReq(mode='mock',society_mode='hierarchy',ordinary_agents=5,
        leader_id='C',organization_condition='custom',turns=1,delay=0,max_tokens_total=None,max_cost=None))
    assert server.HUB.run.error is None
    assert server.HUB.run.engine.hierarchy.settings['initial_chiefs']==dict(zip(DEPARTMENTS,'ABDE'))


def cli(*args):
    return subprocess.run([sys.executable,'scripts/run_hierarchy.py',*args],cwd=ROOT,
                          capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=45)


def test_cmd_arguments_reach_saved_run(tmp_path):
    result=cli('--backend','mock','--condition','gpt_all','--agents','6','--leader','F',
        '--berry-chief','E','--fish-chief','D','--water-chief','C','--materials-chief','B',
        '--gpt-model','gpt-test','--turns','1','--output',str(tmp_path))
    assert result.returncode==0,result.stdout+result.stderr
    meta=json.loads(next(tmp_path.glob('*/meta.json')).read_text(encoding='utf8'))
    assert meta['config']['hierarchy']['initial_chiefs']==dict(zip(DEPARTMENTS,'EDCB'))
    assert meta['config']['hierarchy']['leader']=='F'
    assert meta['rule_version'].endswith(VERSION)


@pytest.mark.parametrize('args',[
    ['--berry-chief','B'],
    ['--berry-chief','B','--fish-chief','B','--water-chief','D','--materials-chief','E'],
    ['--resume','missing.json','--berry-chief','B','--fish-chief','C','--water-chief','D','--materials-chief','E'],
])
def test_cmd_rejects_incomplete_duplicate_and_resume_reassignment(args):
    result=cli(*args)
    assert result.returncode==2


@pytest.mark.skipif(shutil.which('node') is None,reason='node 없음')
def test_web_fixed_roles_keep_leader_choice_when_population_changes():
    js=(ROOT/'server24/static/app.js').read_text(encoding='utf8')
    names=['modelOf','selectedChiefModels','selectedChiefs','hierarchyInfo','renderHierarchyPanel']
    chunks=[]
    for name in names:
        start=js.index('function '+name+'(')
        end=js.index('\nfunction ',start+1)
        chunks.append(js[start:end])
    harness=r'''
const assert=require('node:assert/strict');
const nodes={};
const CHIEF_IDS=['B','C','D','E'];
const $=id=>nodes[id] ||= {value:'',dataset:{},hidden:false,innerHTML:'',textContent:''};
let pop={ids:[...'ABCDEFGHIJ']};
const selectedPopulation=()=>pop;
const isHierarchy=()=>true;
const S={meta:{hierarchy:{fixed_chiefs:{berry:'B',fish:'C',water:'D',materials:'E'},
chief_models:{B:'gpt-6-luna',C:'claude-haiku-5-5',D:'gemini-3.1-flash-lite',E:'deepseek-flash'},
worker_model:'gpt-6-luna',leader_models:[{model:'gpt-6-luna'},{model:'claude-haiku-5-5'},{model:'gemini-3.1-flash-lite'},{model:'deepseek-flash'}]}}};
$('#leaderModel').value='deepseek-flash';$('#mode').value='mock';
for(const x of ['reportTokens','chiefTokens','leaderTokens','queryTokens'])$('#'+x).value='2048';
CODE
renderHierarchyPanel(pop);
assert.deepEqual(Object.values(selectedChiefs()),[...'BCDE']);
assert(hierarchyInfo().ok);
assert($('#hierarchyPreview').textContent.includes('A(리더): deepseek-flash'));
assert($('#hierarchyPreview').textContent.includes('J: gpt-6-luna'));
pop={ids:[...'ABCDE']};renderHierarchyPanel(pop);
assert.equal($('#leaderModel').value,'deepseek-flash');assert(hierarchyInfo().ok);
assert.deepEqual(Object.values(selectedChiefs()),[...'BCDE']);
pop={ids:[...'ABCD']};renderHierarchyPanel(pop);assert(!hierarchyInfo().ok);
pop={ids:[...'ABCDEFG']};
$('#chiefModelB').value='deepseek-flash';$('#chiefModelE').value='gpt-6-luna';$('#workerModel').value='claude-haiku-5-5';
renderHierarchyPanel(pop);assert(hierarchyInfo().ok);
const preview=$('#hierarchyPreview').textContent;
assert(preview.includes('B: deepseek-flash')&&preview.includes('E: gpt-6-luna')&&preview.includes('C: claude-haiku-5-5')&&preview.includes('G: claude-haiku-5-5'));
assert.deepEqual(selectedChiefModels(),{B:'deepseek-flash',C:'claude-haiku-5-5',D:'gemini-3.1-flash-lite',E:'gpt-6-luna'});
$('#workerModel').value='not-a-model';assert(!hierarchyInfo().ok);
'''.replace('CODE','\n'.join(chunks))
    result=subprocess.run(['node','-e',harness],capture_output=True,text=True,timeout=15)
    assert result.returncode==0,result.stderr
