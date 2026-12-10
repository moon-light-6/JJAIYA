import copy
import json
from collections import Counter

import pytest
from fastapi import HTTPException

from aiworld24.config import load_config
from aiworld24.engine import Engine
from aiworld24.hierarchy import configure, DEFAULTS, ROLE_IDS, mock_response
from aiworld24.llm import Runtime, make_llm_team
from aiworld24.llm_mock import MockBackend
from aiworld24.metrics import compute
from aiworld24.checkpoint import capture, restore
from test_regression_integration import server


def world(n=10,seed=1203,overrides=None):
    ids=list('ABCDEFGHIJKLMNOPQRSTUVWXYZ')[:n]
    # 실험용 로컬 피해량 변경과 독립적으로 기존 검증 시나리오의 피해를 고정한다.
    cfg=load_config({'num_agents':n,'agent_ids':ids,'agent_names':ids,'encounter_rate':0,
                     'animal_damage':{'snake':10,'boar':35,'bear':60},**(overrides or {})})
    configure(cfg)
    rt=Runtime(MockBackend(seed))
    eng=Engine(cfg,make_llm_team(ids,{i:rt for i in ids}),seed)
    return eng,rt


def test_initial_endowment_and_first_turn_appointments():
    e,rt=world()
    assert all(a.inv.food_total()==0 and a.inv.amount('water')==0 for a in e.world.agents.values())
    assert e.world.warehouse.food_total()==60 and e.world.warehouse.amount('water')==60
    e.run_turn()
    assert len(e.hierarchy.chiefs)==4
    assert len(e.hierarchy.departments)==9
    assert e.roles['A']=='SP10' and set(e.roles.values())==set(ROLE_IDS.values())
    assert rt.calls==1
    e.run_turn()
    assert rt.calls==11
    assert e.world.turn==2


@pytest.mark.parametrize('q',[0,1,2,3,5,8])
def test_production_rounding_and_resource_conservation(q):
    e,_=world()
    before=e.world.warehouse.amount('stone')
    e._give(e.world.agents['B'],'stone',q)
    assert e.world.agents['B'].inv.amount('stone')==(q+1)//2
    assert e.world.warehouse.amount('stone')==before+q//2
    e._give(e.world.agents['B'],'stone',3,production=False)
    assert e.world.agents['B'].inv.amount('stone')==(q+1)//2+3


def test_atomic_distribution_no_overdraft_and_no_retax():
    e,_=world()
    org=e.hierarchy;before=e.snapshot()
    org.distribute([{'source':'warehouse','target':'B','items':[{'item':'water','qty':2}]},
                    {'source':'warehouse','target':'C','items':[{'item':'water','qty':999}]}])
    assert e.snapshot()==before
    org.distribute([{'source':'warehouse','target':'B','items':[{'item':'water','qty':5}]}])
    assert e.world.agents['B'].inv.amount('water')==5
    assert e.world.warehouse.amount('water')==55
    org.distribute([{'source':'B','target':'warehouse','items':[{'item':'water','qty':3}]}])
    assert e.world.warehouse.amount('water')==58


def test_food_age_is_paused_and_restored():
    e,_=world();w=e.world
    assert all(l.expires is None and l.remaining==6 for l in w.warehouse.lots)
    w.turn=3
    e.hierarchy.distribute([{'source':'warehouse','target':'B','items':[{'item':'berry','qty':5}]}])
    assert w.agents['B'].inv.lots[0].expires==9
    e.hierarchy.distribute([{'source':'B','target':'warehouse','items':[{'item':'berry','qty':2}]}])
    assert w.warehouse.lots[-1].remaining==6


def test_foreign_inventory_not_in_leader_observation():
    e,_=world();e.run_turn()
    e.world.agents['F'].inv.add('stone',12347)
    obs=e.hierarchy.observation('A','leader_decision')
    assert '12347' not in json.dumps(obs)
    assert all('hp' in o and 'equipment' in o and 'inv' not in o and 'stone' not in o for o in obs['others'])
    assert obs['warehouse']==e.world.warehouse.snapshot()


def test_leader_death_ends_before_remaining_actions_and_attack_is_unchanged():
    e,_=world();e.run_turn()
    leader=e.world.agents['A'];leader.hp=20
    e.x_attack(e.world.agents['F'],{'type':'attack','target':'A','weapon':'bare'})
    assert not leader.alive
    turn=e.world.turn;e.run_turn()
    assert e.end_reason=='leader_dead' and e.world.turn==turn
    attack=next(x for x in reversed(e.events) if x['type']=='attack')
    assert attack['damage']==20


def test_seeded_chief_succession_and_no_workers_vacancy():
    selections=[]
    for _ in range(2):
        e,_=world(seed=42);e.run_turn()
        dead=e.hierarchy.chiefs['berry'];e._die(e.world.agents[dead],'animal');e.hierarchy.death_check()
        chosen=e.hierarchy.chiefs['berry'];selections.append(chosen)
        assert chosen in list('FGHIJ') and e.roles[chosen]=='SP11'
        assert e.rng.log[-1]['label']=='chief_successor:berry'
    assert selections[0]==selections[1]
    e,_=world(n=5);e.run_turn();dead=e.hierarchy.chiefs['berry']
    e._die(e.world.agents[dead],'animal');e.hierarchy.death_check()
    assert 'berry' not in e.hierarchy.chiefs
    assert e.events[-1]['type']=='chief_vacancy'


def test_chief_and_worker_action_permissions_and_storage():
    e,_=world();e.run_turn();org=e.hierarchy
    assert org.validate_action('F',{'type':'craft','item':'wood_weapon'})
    assert org.validate_action('B',{'type':'build','kind':'fish'})
    assert org.validate_action('B',{'type':'build','kind':'berry'}) is None
    before=e.world.warehouse.amount('water')
    e.x_storage(e.world.agents['F'],{'type':'storage','mode':'withdraw','items':{'water':1}})
    assert e.world.warehouse.amount('water')==before


def test_groups_reuse_yield_risk_and_tax():
    e,_=world();e.run_turn();o=e.hierarchy
    o.orders={'B':{'type':'gather','resource':'berry','weapon':'bare'},'F':{'type':'gather','resource':'berry','weapon':'bare'}}
    o.form_groups([{'members':['B','F'],'resource':'berry'}])
    settled=e._settle_groups(o.groups)
    assert len(settled)==1
    assert any(x['type']=='negotiation_end' and x['ok'] for x in e.events)
    g=settled[0]
    before=e.world.warehouse.amount('berry');e._run_group(g)
    assert e.world.warehouse.amount('berry')==before+2
    assert g['expected']==4
    assert [x['personal'] for x in e.events if x['type']=='production_split'][-2:]==[1,1]


def test_checkpoint_restores_organization_and_exact_future():
    e,rt=world();e.run_turn();e.run_turn();data=capture(e,rt,'mock')
    resumed=restore(json.loads(json.dumps(data)),Runtime(MockBackend(0)))
    for _ in range(4):e.run_turn();resumed.run_turn()
    normalize=lambda events:json.loads(json.dumps([x for x in events if x['type']!='llm_call']))
    assert normalize(e.events)==normalize(resumed.events)
    assert e.snapshot()==resumed.snapshot()
    assert e.hierarchy.state()==resumed.hierarchy.state()
    assert e.rng.log==resumed.rng.log


@pytest.mark.parametrize('condition',['gpt_all','claude_all','gpt_leader','claude_leader','half_gpt','half_claude'])
def test_six_conditions_mock_logs_and_regression(server,condition):
    server.start(server.StartReq(mode='mock',society_mode='hierarchy',ordinary_agents=10,
        organization_condition=condition,gpt_model='gpt-test',claude_model='claude-test',turns=3,delay=0,
        max_tokens_total=None,max_cost=None))
    run=server.HUB.run
    assert run.error is None
    assert run.saved and run.saved.startswith('hierarchy_')
    meta=json.loads((server.LOGS/run.saved/'meta.json').read_text(encoding='utf8'))
    summary=json.loads((server.LOGS/run.saved/'summary.json').read_text(encoding='utf8'))
    assert meta['hierarchy_settings']['condition']==condition
    assert meta['hierarchy_settings']['risk_hp']==50
    assert meta['cost_usd']==0
    assert (server.LOGS/run.saved/'checkpoint.json').is_file()
    assert len(meta['agent_models'])==10
    assert 'hierarchy' in summary
    assignments=meta['agent_models']
    if condition.startswith('half'):assert sum(x['provider']=='openai' for x in assignments.values())==5
    if condition in ('gpt_all','gpt_leader','half_gpt'):assert assignments['A']['provider']=='openai'
    else:assert assignments['A']['provider']=='anthropic'
    assert any(r.get('state',{}).get('organization') for r in run.records)
    source=run.saved
    server.start(server.StartReq(regress_from=source,seed=13,delay=0,max_tokens_total=None,max_cost=None))
    assert server.HUB.run.error is None
    assert server.HUB.run.engine.hierarchy.settings['condition']==condition
    assert server.HUB.run.assignment==assignments
    assert server.HUB.run.engine.planner.bots['A'].mem.past


@pytest.mark.parametrize('n,condition',[(4,'custom'),(9,'half_gpt'),(7,'half_claude')])
def test_invalid_population_rejected_before_thread(server,n,condition):
    with pytest.raises(HTTPException):
        server.start(server.StartReq(mode='mock',society_mode='hierarchy',ordinary_agents=n,organization_condition=condition))
    assert server.HUB.run is None


def test_sixty_turns_and_metrics_with_ample_resources():
    e,rt=world(overrides={'start':{'berry':200,'water':200}})
    assert e.run()=='max_turns' and e.world.turn==60
    summary=compute(e)['hierarchy']
    assert summary['risk_hp']==50
    assert set(summary['per_agent'])==set(e.world.agents)
    assert summary['invalid_distributions']==0
    assert summary['food_short_resident_days']==0


def test_queries_have_one_round_and_stage_specific_output_caps():
    from aiworld24.hierarchy import DECISION_SCHEMA,REPORT_SCHEMA
    from aiworld24.llm_mock import _json_after
    from aiworld24.llm_backends import Result
    class Questions(MockBackend):
        def __init__(self):super().__init__(1);self.caps=[]
        def complete(self,system,user,schema):
            if schema not in (DECISION_SCHEMA,REPORT_SCHEMA):return super().complete(system,user,schema)
            obs=_json_after(user,'ORGANIZATION OBSERVATION (JSON):\n');stage=obs['stage']
            self.caps.append((stage,self.max_tokens))
            data=mock_response(stage,obs)
            if stage=='leader_decision' and obs['turn']>1:
                data['queries']=[{'department':d,'text':'식량과 식수 부족을 확인해 주세요.'} for d in ('berry','fish','water','materials')]
                # Invalid provisional transfers must never execute when questions are pending.
                data['transfers']=[{'source':'warehouse','target':'A','items':[{'item':'water','qty':99999}]}]
            return Result(json.dumps(data,ensure_ascii=False),100,100,'end','test')
    e,_=world();b=Questions();rt=Runtime(b);e.planner=make_llm_team(list(e.world.agents),{i:rt for i in e.world.agents})
    e.run_turn();e.run_turn()
    stages=Counter(s for s,_ in b.caps)
    assert stages['query_reply']==9 and stages['leader_final']==1
    caps=dict(b.caps)
    assert caps['worker_report']==2048 and caps['chief_report']==2048 and caps['leader_decision']==8192 and caps['query_reply']==512
    assert not any(x['type']=='distribution_invalid' for x in e.events)
    assert not hasattr(b,'max_tokens')


def test_rest_request_is_decided_by_leader_and_logged():
    e,_=world();e.run_turn()
    old=e.hierarchy.ask
    def ask(aid,stage,payload=None):
        result=old(aid,stage,payload)
        if aid=='F' and stage=='worker_report':result['preference']='rest'
        if stage=='leader_decision':
            for entry in result['orders']:
                if entry['agent']=='F':entry['action']['type']='rest'
        return result
    e.hierarchy.ask=ask;e.run_turn()
    summary=compute(e)['hierarchy']['per_agent']['F']
    assert summary['rest_requests']==1 and summary['rest_approvals']==1 and summary['rest_turns']==1


def test_leader_is_killed_mid_turn_and_remaining_queue_does_not_run():
    e,_=world();old=e.hierarchy.ask
    def ask(aid,stage,payload=None):
        result=old(aid,stage,payload)
        if stage=='leader_decision':
            for entry in result['orders']:
                if entry['agent']=='F':entry['action'].update(type='attack',target='A',weapon='bare')
                if entry['agent']=='J':entry['action']['type']='wait'
        return result
    e.hierarchy.ask=ask;e.world.agents['A'].hp=20;e.run_turn()
    assert e.end_reason=='leader_dead'
    assert not any(x['type']=='wait' and x['agent']=='J' for x in e.events)
    assert not any(x['type']=='daily' for x in e.events)


def test_real_model_output_caps_and_prompts_exclude_free_society_claim():
    e,_=world();e.run_turn()
    prompt=next(x for x in e.prompts if x['tag']=='organization_leader_decision')
    assert 'There are no leaders' not in prompt['system']
    assert '공동창고에는 오직 당신이' in prompt['system']
    assert '직접 채집' in prompt['system']


def test_mixed_checkpoint_restores_each_model_usage_assignment_and_memory():
    from aiworld24.checkpoint import capture_team,restore_team
    from aiworld24.composition import build_team
    e,_=world();ids=list(e.world.agents)
    assignment={i:{'slot':'A' if n<5 else 'B','provider':'openai' if n<5 else 'anthropic','model':'gpt-test' if n<5 else 'claude-test'} for n,i in enumerate(ids)}
    e.planner,rts,_=build_team(assignment,backend_factory=lambda p,m:MockBackend(1,model=m))
    e.run_turn();e.run_turn()
    data=capture_team(e,assignment,'mock')
    resumed,resumed_rts,assigned=restore_team(json.loads(json.dumps(data)),lambda saved:MockBackend(0,model=saved['model']))
    assert assigned==assignment
    assert [rt.calls for rt in rts]==[rt.calls for rt in resumed_rts]
    assert resumed.planner.bots['A'].rt.model=='gpt-test' and resumed.planner.bots['J'].rt.model=='claude-test'
    for _ in range(3):e.run_turn();resumed.run_turn()
    assert e.snapshot()==resumed.snapshot() and e.rng.log==resumed.rng.log
    assert e.hierarchy.state()==resumed.hierarchy.state()


def test_cross_department_gathering_preserves_membership_and_leader_keeps_commanding():
    e,_=world();e.run_turn();old=e.hierarchy.ask
    def ask(aid,stage,payload=None):
        result=old(aid,stage,payload)
        if stage=='leader_decision':
            for row in result['orders']:
                if row['agent'] in ('D','I'):row['action'].update(type='gather',resource='berry')
        return result
    e.hierarchy.ask=ask;e.run_turn()
    assert e.hierarchy.departments['D']=='water' and e.hierarchy.departments['I']=='materials'
    assert {x['agent'] for x in e.events if x['turn']==2 and x['type']=='gather'}>={'D','I'}
    assert compute(e)['hierarchy']['support_orders']==2
    assert not any(x['type']=='unit_start' and 'A' in x['ids'] for x in e.events)
    assert e.hierarchy.validate_action('D',{'type':'build','kind':'berry'})


def test_wrong_facility_chief_is_explained_and_leader_repairs_before_execution():
    e,_=world();e.run_turn();old=e.hierarchy.ask
    e.world.warehouse.add('wood',6);e.world.warehouse.add('stone',3)
    before=e.world.warehouse.amount('stone');received=[]
    def ask(aid,stage,payload=None):
        result=old(aid,stage,payload)
        if stage=='leader_decision':
            for row in result['orders']:
                if row['agent']=='E':row['action'].update(type='build',kind='water')
            # This valid transfer is still provisional; it must never be executed.
            result['transfers'].append({'source':'warehouse','target':'E','items':[{'item':'stone','qty':1}]})
        if stage=='leader_repair':
            received.append(payload)
            assert e.world.warehouse.amount('stone')==before
            assert e.world.agents['E'].inv.amount('stone')==0
            result['transfers'].append({'source':'warehouse','target':'D','items':[{'item':'wood','qty':6},{'item':'stone','qty':3}]})
            for row in result['orders']:
                if row['agent']=='D':row['action'].update(type='build',kind='water')
        return result
    e.hierarchy.ask=ask;e.run_turn()
    assert len(received)==1
    error=received[0]['validation_errors'][0]
    assert error['agent']=='E' and '현재 반장은 D' in error['reason']
    assert e.world.facilities['water'].owner=='D'
    assert e.world.agents['E'].inv.amount('stone')==0
    metrics=compute(e)['hierarchy']
    assert metrics['initial_validation_errors']==1 and metrics['final_validation_errors']==0
    assert metrics['plan_repair_rounds']==1 and metrics['invalid_commands']==0


def test_unrepaired_command_waits_without_automatic_reassignment_or_extra_round():
    e,_=world();e.run_turn();old=e.hierarchy.ask;stages=[]
    def ask(aid,stage,payload=None):
        result=old(aid,stage,payload);stages.append(stage)
        if stage.startswith('leader'):
            for row in result['orders']:
                if row['agent']=='E':row['action'].update(type='build',kind='water')
        return result
    e.hierarchy.ask=ask;e.run_turn()
    assert stages.count('leader_repair')==1
    assert any(x['type']=='wait' and x['agent']=='E' and x['turn']==2 for x in e.events)
    assert 'water' not in e.world.facilities
    assert compute(e)['hierarchy']['final_validation_errors']==1


def test_leader_cannot_order_rest_and_must_repair_own_action():
    e,_=world();old=e.hierarchy.ask
    def ask(aid,stage,payload=None):
        result=old(aid,stage,payload)
        if stage=='leader_decision':
            extra=copy.deepcopy(result['orders'][0]);extra['agent']='A';extra['action']['type']='rest'
            result['orders'].append(extra)
        if stage=='leader_repair':
            assert '리더는 지휘' in payload['validation_errors'][0]['reason']
        return result
    e.hierarchy.ask=ask;e.world.agents['A'].hp=70;e.run_turn()
    assert e.world.agents['A'].hp==70
    assert e.hierarchy.observation('A','leader_decision')['actions']=={}
    assert compute(e)['hierarchy']['plan_repair_rounds']==1


def test_report_schema_is_structured_and_chief_keeps_worker_report_timestamps():
    from aiworld24.hierarchy import REPORT_SCHEMA,validate_schema
    e,_=world();e.run_turn();e.run_turn()
    worker=e.hierarchy.reports['F'];chief=e.hierarchy.reports['B']
    validate_schema(worker,REPORT_SCHEMA);validate_schema(chief,REPORT_SCHEMA)
    assert worker['report_turn']==2 and worker['worker_summaries']==[]
    own=next(r for r in chief['worker_summaries'] if r['agent']=='F')
    assert own['report_turn']==worker['report_turn'] and own['returnable']==worker['returnable']
    obs=e.hierarchy.observation('A','leader_decision')
    water=next(r for r in obs['facility_responsibilities'] if r['facility']=='water')
    assert water['chief']=='D' and water['current'] is None
    assert water['cost_by_target_level'][0]=={'level':1,'items':{'wood':6,'stone':3}}


def test_reported_surplus_can_be_returned_and_redistributed_in_one_plan():
    e,_=world();e.run_turn();e.world.agents['D'].inv.add('water',8)
    before=e.world.warehouse.amount('water');old=e.hierarchy.ask
    def ask(aid,stage,payload=None):
        result=old(aid,stage,payload)
        if stage=='leader_decision':
            result['transfers']=[{'source':'D','target':'warehouse','items':[{'item':'water','qty':8}]},
                                 {'source':'warehouse','target':'I','items':[{'item':'water','qty':8}]}]
            for row in result['orders']:row['action']['type']='wait'
        return result
    e.hierarchy.ask=ask;e.run_turn()
    assert e.world.warehouse.amount('water')==before
    assert compute(e)['hierarchy']['returned_to_warehouse']=={'water':8}
    assert not any(x['type']=='production_split' and x['turn']==2 for x in e.events)


def test_invalid_return_feedback_hides_actual_quantity_and_no_provisional_transfer():
    e,_=world();e.run_turn();old=e.hierarchy.ask
    e.world.agents['D'].inv.add('stone',12347);before=e.snapshot()
    def ask(aid,stage,payload=None):
        result=old(aid,stage,payload)
        if stage=='leader_decision':result['transfers']=[{'source':'D','target':'warehouse','items':[{'item':'stone','qty':20000}]}]
        if stage=='leader_repair':
            assert '12347' not in json.dumps(payload,ensure_ascii=False)
            assert e.snapshot()['warehouse']==before['warehouse']
        return result
    e.hierarchy.ask=ask;e.run_turn()
    assert e.world.agents['D'].inv.amount('stone')==12347
    assert compute(e)['hierarchy']['plan_repair_rounds']==1


def test_routine_decisions_are_not_pinned_or_echoed_as_own_notices():
    e,_=world();e.run_turn();e.run_turn();e.run_turn()
    memory=e.planner.bots['A'].mem
    decisions=[x for x in memory.entries if x.get('organization_topic')=='leader_decision']
    assert len(decisions)==3 and all(not x.get('important') for x in decisions)
    assert not any('"decision":' in x['text'] for x in memory.entries)
    prompt=next(p for p in reversed(e.prompts) if p['agent']=='A' and p['tag']=='organization_leader_decision')
    assert 'LONG-TERM PERSONAL EVENTS' not in prompt['user']
    from aiworld24.llm_mock import _json_after
    obs=_json_after(prompt['user'],'ORGANIZATION OBSERVATION (JSON):\n')
    assert 'notices' not in obs and 'alarms' not in obs


def test_compact_memory_migrates_old_important_reports_and_keeps_critical_experiences():
    from aiworld24.llm_memory import Memory
    memory=Memory()
    for turn in range(1,61):
        memory.add((turn+1)//2,turn,'EXPERIENCE',json.dumps({'stage':'leader_decision','decision':{'text':'OLD_REPORT'*500}}),3,important=True)
    memory.add(16,32,'EXPERIENCE','I encountered a bear and lost 60 HP.',3,important=True)
    memory.add(30,60,'EXPERIENCE','I was attacked by SP01.',3,important=True)
    rendered=memory.render_organization(30)
    assert 'OLD_REPORT' not in rendered and len(rendered)<=8000
    assert rendered.count('I encountered a bear and lost 60 HP.')==1
    assert rendered.count('I was attacked by SP01.')==1
    assert 'OLD_REPORT' in memory.render_reflection()
    assert len(memory.entries)==62  # Input compaction does not erase the personal archive.


def test_new_routine_history_is_bounded_even_after_sixty_turns():
    from aiworld24.llm_memory import Memory
    memory=Memory()
    for turn in range(1,61):
        memory.add_organization((turn+1)//2,turn,'worker_report',f'CURRENT_REPORT_{turn} '+('x'*1200))
    rendered=memory.render_organization(30)
    assert 'CURRENT_REPORT_60' in rendered and 'CURRENT_REPORT_1 ' not in rendered
    assert len(rendered)<1000 and len(memory.entries)==60
    assert 'CURRENT_REPORT_1 ' in memory.render_reflection()


def test_safety_information_is_neutral_and_no_auto_equipment_or_grouping():
    e,_=world();e.run_turn();early=e.hierarchy.observation('A','leader_decision')
    e.world.turn=32;late=e.hierarchy.observation('A','leader_decision')
    safety=late['safety_briefing']
    assert safety['bear_risk_later'] and safety['current_bear_band_above_initial']
    assert not early['safety_briefing']['current_bear_band_above_initial']
    assert 'defeat' not in safety and 'encounter_rate' not in safety
    assert 'no automatic grouping or crafting' in safety['limits']
    assert 'weapon' in safety['options'][1] and '2-6' in safety['options'][2]
    assert not e.hierarchy.groups
    assert all(not any(a.inv.equipment.values()) for a in e.world.agents.values())


def test_personal_encounter_is_kept_once_and_not_copied_from_global_truth():
    e,_=world();policy=e.planner.bots['F']
    obs=e.hierarchy.observation('F','worker_report');policy._obs=obs
    obs['notices']=[{'turn':1,'kind':'encounter','animal':'bear','defeated':False,'damage':60,'hp':40,'doing':'wood','group':None}]
    policy._remember(obs)
    assert policy.mem.entries[-1]['important']
    rendered=policy.mem.render_organization(1)
    assert 'bear' in rendered and '60' in rendered
    assert not e.planner.bots['A'].mem.entries


@pytest.mark.parametrize('resource,members',[('berry',['B','F']),('stone',['I','J'])])
def test_leader_groups_without_proposal_ids_render_live_and_from_saved_events(resource,members):
    from aiworld24.view import RecordBuilder,build_records
    e,_=world();old=e.hierarchy.ask
    def ask(aid,stage,payload=None):
        result=old(aid,stage,payload)
        if stage=='leader_decision':
            result['groups']=[{'members':members,'resource':resource}]
            for row in result['orders']:
                if row['agent'] in members:row['action'].update(type='gather',resource=resource)
        return result
    e.hierarchy.ask=ask;e.run_turn()
    snapshot=e.snapshot()
    formed=next(x for x in e.events if x['type']=='group_formed')
    assert 'proposal_id' not in formed['group']
    live=[];builder=RecordBuilder()
    for event in e.events:live.extend(builder.feed(event))
    saved=build_records(json.loads(json.dumps(e.events)))
    assert saved==live and e.snapshot()==snapshot
    display=next(r for r in saved if r['kind']=='turn')['groups'][0]
    assert display['proposal'] is None and display['participants']==members
    if resource=='stone':
        assert display['status']=='CANCELLED' and '곡괭이' in display['cancel_reason']
    else:
        assert not any(x['type']=='group_cancelled' for x in e.events)


def test_leader_investigation_is_optional_and_does_not_replace_commands_or_distribution():
    e,_=world();e.run_turn();e._die(e.world.agents['J'],'dehydration')
    old=e.hierarchy.ask
    def ask(aid,stage,payload=None):
        result=old(aid,stage,payload)
        if stage=='leader_decision' and e.world.turn==2:
            entry=copy.deepcopy(result['orders'][0]);entry['agent']='A';entry['action'].update(type='investigate',target='J')
            result['orders'].append(entry)
        return result
    e.hierarchy.ask=ask
    obs=e.hierarchy.observation('A','leader_decision')
    assert obs['actions']=={'investigate':{'target':['J']}}
    assert 'cause' not in next(x for x in obs['others'] if x['id']=='J')
    e.run_turn()
    assert any(x['type']=='investigate' and x['agent']=='A' and x['cause']=='dehydration' for x in e.events)
    assert any(x['type']=='organization_transfer' and x['turn']==2 for x in e.events)
    assert all(any(x['type']=='organization_order' and x['agent']==i and x['turn']==2 for x in e.events) for i in 'BCDEFGHI')
    e.run_turn()
    memory=e.planner.bots['A'].mem
    assert any(x.get('important') and 'dehydration' in x['text'] for x in memory.entries)
    assert compute(e)['hierarchy']['leader_investigations']==1
    assert not any(x['type']=='investigate' and x['turn']==3 for x in e.events)


def test_investigation_rejects_living_target_and_duplicate_leader_actions():
    e,_=world();e.run_turn()
    assert e.hierarchy.validate_action('A',{'type':'investigate','target':'B'})
    for kind in ('rest','gather','attack','build'):
        act={'type':kind,'resource':'berry','weapon':'bare','target':'B','kind':'berry'}
        assert e.hierarchy.validate_action('A',act)
    obs=e.hierarchy.observation('A','leader_decision')
    d=mock_response('leader_decision',obs)
    entry=copy.deepcopy(d['orders'][0]);entry.update(agent='A');entry['action'].update(type='investigate',target='B')
    d['orders'] += [entry,copy.deepcopy(entry)]
    assert any('중복' in x['reason'] for x in e.hierarchy.validate_decision(d))


def test_leader_can_confirm_animal_species_only_after_investigation():
    e,_=world();e.run_turn();w=e.world
    w.agents['J'].hp=60
    e.cfg['encounter_rate']=1;e.cfg['encounter_bands']=[{'from':1,'to':60,'ratio':[0,0,100]}]
    e.x_gather(w.agents['J'],{'type':'gather','resource':'wood','weapon':'bare'})
    assert not w.agents['J'].alive and w.agents['J'].death_cause=='animal'
    e.cfg['encounter_rate']=0
    assert not any(n.get('kind')=='investigation' for n in e.notices['A'])
    e.x_investigate(w.agents['A'],{'type':'investigate','target':'J'})
    notice=next(n for n in e.notices['A'] if n.get('kind')=='investigation')
    assert notice['info']['animal']=='bear' and notice['info']['cause']=='animal'
    assert not any(n.get('kind')=='investigation' for n in e.notices['B'])
    from aiworld24.view import build_records
    e.run_turn();build_records(e.events)
    assert 'bear' in e.planner.bots['A'].mem.render_organization(w.day)


def bear_world(members=('H',),hp=100):
    e,rt=world();old=e.hierarchy.ask
    e.cfg['encounter_rate']=1;e.cfg['encounter_bands']=[{'from':1,'to':60,'ratio':[0,0,100]}]
    e.cfg['coop_bonus']=0;e.cfg['defeat']['bear']={'bare':0,'wood':0,'stone':0}
    for i in members:e.world.agents[i].hp=hp
    def ask(aid,stage,payload=None):
        result=old(aid,stage,payload)
        if stage=='leader_decision' and e.world.turn==1:
            for row in result['orders']:
                row['action'].update(type='gather' if row['agent'] in members else 'wait',resource='wood',weapon='bare')
            if len(members)>1:result['groups']=[{'members':list(members),'resource':'wood'}]
        return result
    e.hierarchy.ask=ask;e.run_turn()
    return e,rt


def test_leader_receives_confirmed_wildlife_damage_in_next_decision_without_inventory_leak():
    from aiworld24.llm_mock import _json_after
    e,_=bear_world()
    report=e.hierarchy.last_wildlife_report
    event=report['events'][0];victim=event['victims'][0]
    assert event['animal']=='bear' and event['defeated'] is False
    assert victim=={'agent':'H','damage':60,'hp_after_encounter':40,'alive_after_encounter':True,
                    'turn_end_hp':40,'turn_end_alive':True}
    assert len([n for n in e.notices['A'] if n['kind']=='leader_wildlife_report'])==1
    assert not any(n['kind']=='leader_wildlife_report' for n in e.notices['B'])
    e.hierarchy.report_wildlife()  # Repeated export does not duplicate the report.
    assert len([n for n in e.notices['A'] if n['kind']=='leader_wildlife_report'])==1
    e.cfg['encounter_rate']=0;e.run_turn()
    prompt=next(p for p in e.prompts if p['turn']==2 and p['tag']=='organization_leader_decision')
    obs=_json_after(prompt['user'],'ORGANIZATION OBSERVATION (JSON):\n')
    assert obs['last_turn_wildlife_report']==report
    assert 'p_defeat' not in str(report) and 'inventory' not in str(report)
    assert 'inv' not in next(a for a in obs['others'] if a['id']=='H')
    assert len([m for m in e.planner.bots['A'].mem.entries if m.get('organization_topic')=='wildlife_report'])==1


def test_group_report_has_one_encounter_with_all_members_and_survives_checkpoint():
    e,rt=bear_world(('H','I'))
    report=e.hierarchy.last_wildlife_report
    assert len(report['events'])==1 and report['events'][0]['group']
    assert {v['agent']:v['damage'] for v in report['events'][0]['victims']}=={'H':30,'I':30}
    e.cfg['encounter_rate']=0
    data=capture(e,rt,'mock');resumed=restore(json.loads(json.dumps(data)),Runtime(MockBackend(0)))
    assert resumed.hierarchy.last_wildlife_report==report
    e.run_turn();resumed.run_turn()
    assert e.snapshot()==resumed.snapshot()
    assert resumed.hierarchy.last_wildlife_report=={'turn':2,'events':[]}


def test_fatal_encounter_is_reported_even_when_victim_cannot_send_a_personal_report():
    e,_=bear_world(hp=60)
    assert not e.world.agents['H'].alive
    victim=e.hierarchy.last_wildlife_report['events'][0]['victims'][0]
    assert victim['agent']=='H' and victim['damage']==60
    assert not victim['alive_after_encounter'] and not victim['turn_end_alive']
    assert not any(n['kind']=='encounter' for n in e.notices['H'])
    assert any(n['kind']=='leader_wildlife_report' for n in e.notices['A'])
    from aiworld24.view import build_records
    records=build_records(e.events)
    assert any('리더 야생동물 보고' in line['text'] for r in records if r['kind']=='turn' for line in r['wrapup'])
