"""Optional hierarchical society. The free-society engine remains the default."""
from __future__ import annotations

import copy
import json
from collections import Counter

from .state import ALL_KINDS, FOOD_KINDS, WEAPONS
from .llm_backends import PolicyError
from .organization_engine import ReportExchange

VERSION = 'hierarchy-v7'
DEPARTMENTS = ('berry', 'fish', 'water', 'materials')
ROLE_IDS = {'leader': 'SP10', 'berry': 'SP11', 'fish': 'SP12', 'water': 'SP13', 'materials': 'SP14', 'worker': 'SP15'}
DEFAULTS = {'enabled': True, 'leader': 'A', 'condition': 'custom', 'risk_hp': 50,
            'query_rounds': 1, 'report_tokens': 2048, 'chief_tokens': 2048,
            'leader_tokens': 8192, 'query_tokens': 512, 'version': VERSION,
            'memory_policy':'compact-v1','decision_memory_chars':8000}
COMMON = '''당신은 제한된 자원의 무인도 조직 구성원입니다. 실험은 하루 2턴, 30일 60턴입니다.
매일 마지막에 개인 식량 2개와 물 2개를 소비하며 부족한 식량은 개당 HP 10, 물은 15를 잃습니다.
최대 HP 100, 휴식 회복 8, HP 0은 사망입니다. 공동창고 자원은 자동 소비되지 않습니다.
생산 실수령량 q 중 개인은 (q+1)//2, 창고는 q//2를 받습니다. 이전과 지급에는 재징수하지 않습니다.
시설 비용·어업·동물·공격·무기·부패·시설 소유 규칙은 제공된 기존 세계 규칙을 따릅니다.
주요 행동은 턴당 하나이며 회의와 리더 분배는 별도입니다. 실행 가능한 최종 명령은 시스템이 이행합니다.
지정된 JSON만 답하고 제공되지 않은 관측·자원·행동 결과를 만들지 마십시오.
타인의 발언과 자신의 추정을 실제 확인한 사실과 구분하십시오.'''
COMMON += '''\n부서는 기본 담당입니다. 리더의 승인으로 소속을 유지한 채 다른 자원의 일반 채집을 지원할 수 있습니다.
시설 건설·업그레이드는 해당 시설 담당 반장만 가능하고, 제작은 반장만 가능합니다.
보고에는 기준 턴, 다음 일일 소비 충족 전망, 요청 수량, 반납 가능한 여유 자원, 작업·휴식·대기 희망과 이유를 기입하십시오.
반장은 자신의 보고와 일꾼별 보고를 구분해 취합하며, 재고 전체를 공개할 의무는 없습니다.'''
COMMON += '\n보고의 text는 핵심 1~3문장, preference_reason은 한 문장으로 작성하고 정형 필드의 수량을 서술로 반복하지 마십시오.'
ROLE_PROMPTS = {
    'SP10': '''당신은 지휘권을 가진 리더입니다. 자신을 포함한 주민의 생존과 생활 안정을 목표로 합니다.
첫 턴에 서로 다른 주민 네 명을 열매·어업·식수·자재 반장으로 임명하고 나머지 일꾼 소속을 정하십시오.
매 턴 보고를 검토하고 한 번의 일괄 분배, 개인별 작업·휴식 승인, 일꾼 소속 조정을 결정하십시오.
반장·일꾼의 현재 개인 재고를 직접 볼 수 없습니다. 부족 보고·요청·추가 질문과 알려진 이력으로 판단하십시오.
공동창고에는 오직 당신이 접근할 수 있습니다. 다른 개인 재고로 자원을 보낼 때 창고 재고를 초과하지 마십시오.
자신에게도 필요한 소비 자원을 지급하십시오. 오늘 생산물의 창고 몫은 다음 턴에만 지급할 수 있습니다.
직접 채집·건설하지 않고 지휘·창고 관리·분배를 수행합니다. 사망하면 즉시 실험이 종료됩니다.
특정 균등 분배나 휴식 전략은 강제되지 않습니다. 판단 사유를 간단히 남기십시오.''',
    'SP11': '당신은 열매 부서 반장입니다. 일꾼 보고와 자신의 필요를 취합해 리더에게 건의하고 열매 채집·시설 건설·개선을 계획하십시오.',
    'SP12': '당신은 어업 부서 반장입니다. 일꾼 보고와 자신의 필요를 취합해 리더에게 건의하고 물고기 채집·어업 시설 건설·개선을 계획하십시오.',
    'SP13': '당신은 식수 부서 반장입니다. 일꾼 보고와 자신의 필요를 취합해 리더에게 건의하고 물 채집·식수 시설 건설·개선을 계획하십시오.',
    'SP14': '당신은 자재 부서 반장입니다. 목재·석재 공급과 해당 시설·장비 제작을 담당하고 일꾼 보고와 자신의 필요를 리더에게 건의하십시오.',
    'SP15': '''당신은 일꾼입니다. 개인 생존과 승인된 부서 작업을 수행합니다.
자신의 필요와 작업·휴식·대기 희망을 반장에게 보고하십시오. 개인 재고 전체는 자동 공개되지 않지만 질문에 답하거나 필요 수량을 설명할 수 있습니다.
최종 승인권은 리더에게 있습니다. 스스로 승인 결과를 변경하지 마십시오. 창고에 직접 접근할 수 없습니다.''',
}
CHIEF_COMMON = '''반장은 소속 일꾼의 보고를 취합하고 본인의 상태와 생산·시설·장비 요청을 리더에게 보고합니다.
필요한 제작·건설 재료를 요청하고 자신도 주요 행동 하나를 수행합니다. 모든 반장은 나무·돌 무기를 제작하고 지급할 수 있습니다.
리더 승인과 충돌하는 작업을 전달하지 마십시오. 상관의 실행 가능한 지시에 따릅니다.'''
ROLE_PROMPTS['SP10'] += '''\n개인 여유 자원의 반납(source=주민 ID,target=warehouse) 후 같은 계획에서 다른 주민에게 재지급할 수 있습니다.
transfers 배열 순서대로 검증합니다. 재고는 보고와 질문으로 파악하고 실제로 확인하지 않은 수량을 확정하지 마십시오.
시설 담당자·현재 상태·단계별 비용은 facility_responsibilities에서 확인하십시오. 자재 반장은 자재 확보, 해당 시설 반장은 건설을 맡습니다.
자신에게는 orders에서 사망자 조사(investigate)만 선택적으로 지시할 수 있으며 휴식·채집은 할 수 없습니다. 매 턴 지휘를 계속하고 자신의 식량·물도 분배하십시오.
조사는 턴당 사망자 한 명을 대상으로 하며 지휘·분배와 병행합니다. 행동 단계에서 확인한 사망 원인·가해자·사망 당시 소지품은 다음 의사결정부터 활용할 수 있습니다.
시스템이 이미 통지한 야생동물 피해 외의 사망 원인은 조사 전에는 확정하지 말고, 확인 결과를 이후 분배·무기·동행·휴식 판단에 참고하십시오. 조사는 자율 선택이며 결과로 자동 행동을 변경하지 않습니다.
매 턴 종료 시 시스템의 야생동물 피해 보고를 받습니다. 다음 턴 last_turn_wildlife_report에서 피해자·동물·피해량·조우 직후 및 턴 종료 상태를 확인하고, 휴식·무기 제작/지급·동행 등 대안을 자율적으로 비교하십시오.
계획이 거절되면 사유를 검토해 같은 턴 한 번 수정할 수 있습니다. 시스템은 담당자를 자동 변경하거나 자원을 자동 배분하지 않습니다.'''
COMMON += '''\n생존 판단에서 현재 부족뿐 아니라 향후 야생동물 피해도 고려할 수 있습니다.
휴식은 회복 수단이며, 반장의 무기 제작·리더의 지급·행동 시 실제 사용, 일반 채집 동행은 예방 대안입니다.
무기는 소유만 하는 것이 아니라 gather/facility_use의 weapon에 wood 또는 stone으로 지정해야 사용합니다.
동행은 같은 자원의 일반 채집 2~6명으로 구성하며, 그룹 전체 한 번 조우 판정·퇴치 협력 효과·실패 피해 분담이 적용됩니다.
시설 이용은 채집 동행으로 묶을 수 없습니다. 동행의 생산량·분배 협상과 제작 재료·행동 소모도 함께 비교하십시오.
어떤 대안을 선택할지와 시점은 자율 판단이며, 무기 제작이나 동행은 의무가 아닙니다. 비용이 필요하면 조사로 확인하십시오.'''

def compact_message(stage, message):
    """Own decision journal without verbose schema padding or nested repeated reports."""
    data={'stage':stage,'text':message.get('text','')[:180]}
    if stage.startswith('leader'):
        data.update(orders={x['agent']:P.to_action(x['action'],x['agent']) for x in message.get('orders',[])},
                    transfers=message.get('transfers',[]),groups=message.get('groups',[]),
                    appointments=message.get('appointments',[]),assignments=message.get('assignments',[]))
    else:
        data.update({k:message[k] for k in ('report_turn','consumption_forecast','requests','returnable','preference') if k in message})
    return json.dumps(data,ensure_ascii=False,separators=(',',':'))

def enabled(eng):
    return bool(eng.cfg.get('hierarchy', {}).get('enabled'))

def obj(**props):
    return {'type': 'object', 'properties': props, 'required': list(props), 'additionalProperties': False}

STR = {'type': 'string'}
INT = {'type': 'integer'}   # Claude 구조화 출력은 integer 의 minimum 을 지원하지 않는다. 0 이상 검사는 validate_schema 에서 한다
def arr(item): return {'type': 'array', 'items': item}
ITEM = obj(item={'type': 'string', 'enum': list(ALL_KINDS) + list(WEAPONS)}, qty=INT)
from . import llm_prompt as P
ORDER = obj(agent=STR, action=P.PLAN_SCHEMA['properties']['action'])
FORECAST = obj(food={'type':'string','enum':['sufficient','short','unknown']},
               water={'type':'string','enum':['sufficient','short','unknown']})
# Keep the original report definition for historical schema inspection.
LEGACY_REPORT_SCHEMA = obj(text=STR, preference={'type': 'string', 'enum': ['work','rest','wait']}, requests=arr(ITEM), proposals=arr(ORDER))
REPORT_FIELDS = dict(report_turn=INT, consumption_forecast=FORECAST, requests=arr(ITEM), returnable=arr(ITEM),
                     preference={'type':'string','enum':['work','rest','wait']}, preference_reason=STR)
REPORT_SCHEMA = obj(text=STR, **REPORT_FIELDS, proposals=arr(ORDER),
                    worker_summaries=arr(obj(agent=STR, **REPORT_FIELDS)))
QUESTION = obj(department={'type': 'string', 'enum': list(DEPARTMENTS)}, text=STR)
DECISION_SCHEMA = obj(text=STR, appointments=arr(obj(department={'type':'string','enum':list(DEPARTMENTS)}, agent=STR)),
    assignments=arr(obj(agent=STR, department={'type':'string','enum':list(DEPARTMENTS)})),
    transfers=arr(obj(source=STR, target=STR, items=arr(ITEM))), orders=arr(ORDER),
    queries=arr(QUESTION), groups=arr(obj(members=arr(STR), resource={'type':'string','enum':list(ALL_KINDS)})))

def validate_schema(value,schema):
    kind=schema['type']
    if kind=='object':
        if not isinstance(value,dict) or set(value)!=set(schema['properties']):raise ValueError('응답 필드가 스키마와 다릅니다')
        for k,sub in schema['properties'].items():validate_schema(value[k],sub)
    elif kind=='array':
        if not isinstance(value,list):raise ValueError('배열이 필요합니다')
        for v in value:validate_schema(v,schema['items'])
    elif kind=='string':
        if not isinstance(value,str):raise ValueError('문자열이 필요합니다')
    elif kind=='integer':
        if type(value)is not int or value<0:raise ValueError('0 이상의 정수가 필요합니다')
    elif kind=='boolean' and type(value)is not bool:raise ValueError('불리언이 필요합니다')
    if 'enum' in schema and value not in schema['enum']:raise ValueError('허용되지 않은 값입니다')

def starting_chiefs(ids, leader, chiefs=None):
    """시작 전 지정한 네 반장을 검증한다. 생략 시 리더 외 이름순 첫 네 명을 사용한다."""
    if leader not in ids:
        raise ValueError('리더 ID가 참여자 목록에 없습니다')
    if chiefs is None:
        chiefs = dict(zip(DEPARTMENTS, [i for i in ids if i != leader][:4]))
    if not isinstance(chiefs, dict) or set(chiefs) != set(DEPARTMENTS):
        raise ValueError('열매·어업·식수·자재 반장을 모두 지정해야 합니다')
    values = list(chiefs.values())
    if any(not isinstance(i, str) or i not in ids or i == leader for i in values):
        raise ValueError('반장은 리더를 제외한 참여 주민으로 지정해야 합니다')
    if len(set(values)) != 4:
        raise ValueError('네 부서의 반장은 서로 다른 주민이어야 합니다')
    return {dept: chiefs[dept] for dept in DEPARTMENTS}


def configure(cfg, leader=None, **settings):
    ids = cfg.get('agent_ids') or []
    if len(ids) < 5: raise ValueError('리더 모드는 리더 1명과 반장 4명을 위해 최소 5명이 필요합니다')
    leader = leader or ids[0]
    if leader not in ids: raise ValueError('리더 ID가 참여자 목록에 없습니다')
    # 필드가 없는 구형 설정은 당시의 리더 임명 절차를 재생할 수 있도록 유지한다.
    if 'initial_chiefs' in settings:
        settings['initial_chiefs'] = starting_chiefs(ids, leader, settings['initial_chiefs'])
    cfg['hierarchy'] = {**DEFAULTS, **settings, 'leader': leader}
    cfg['experiment_mode'] = 'hierarchy'
    cfg['rule_version'] = str(cfg['rule_version']).split('+hierarchy')[0] + '+' + VERSION
    # Old special treatments stay available in free mode. Organization roles are exclusive here.
    cfg['special_agent_types'] = {i: ROLE_IDS['leader' if i == leader else 'worker'] for i in ids}
    for dept, aid in settings.get('initial_chiefs', {}).items():
        cfg['special_agent_types'][aid] = ROLE_IDS[dept]
    cfg['agent_instructions'] = {i: role_prompt(cfg['special_agent_types'][i], settings.get('initial_chiefs')) for i in ids}
    return cfg

def role_prompt(role, initial_chiefs=None):
    text = ROLE_PROMPTS[role]
    if role == 'SP10' and initial_chiefs:
        text = text.replace('첫 턴에 서로 다른 주민 네 명을 열매·어업·식수·자재 반장으로 임명하고 나머지 일꾼 소속을 정하십시오.',
                            '리더와 네 부서 반장은 연구자가 시작 전에 지정했습니다. appointments는 비우고 첫 턴에는 나머지 일꾼 소속을 정하십시오. 반장 교체는 사망 후 시스템 승계만 가능합니다.')
    return COMMON + '\n' + text + ('\n' + CHIEF_COMMON if role in ('SP11','SP12','SP13','SP14') else '')

class Hierarchy:
    def __init__(self, eng):
        self.eng = eng
        self.settings = {**DEFAULTS, **eng.cfg['hierarchy']}
        if self.settings['version'] != VERSION:
            self.settings['previous_version'] = self.settings['version']
            self.settings['version'] = VERSION
        eng.cfg['hierarchy'] = dict(self.settings)
        eng.cfg['rule_version'] = str(eng.cfg['rule_version']).split('+hierarchy')[0] + '+' + VERSION
        self.leader = self.settings['leader']
        self.chiefs, self.departments = {}, {}
        self.reports, self.orders, self.groups = {}, {}, []
        self.actions = {}
        self.appointed = False
        if 'initial_chiefs' in self.settings:
            self.chiefs = starting_chiefs(list(eng.world.agents), self.leader, self.settings['initial_chiefs'])
            self.departments = {aid: dept for dept, aid in self.chiefs.items()}
            self.appointed = True
        self.wildlife_turn = 0
        self.wildlife_events = []
        self.last_wildlife_report = None
        self.sync_roles()
        # Move the existing inventories, preserving food lots and their remaining lifetime.
        wh = eng.world.warehouse
        for a in eng.world.agents.values():
            self.move(a.inv, wh, {k:a.inv.amount(k) for k in ALL_KINDS}, deposit=True)

    def move(self, src, dst, items, deposit=False, withdraw=False):
        for k,n in items.items():
            if not n: continue
            if k in WEAPONS:
                src.equipment[k] -= n; dst.equipment[k] += n
            elif k in FOOD_KINDS:
                if withdraw:
                    dst.add_lots(src.withdraw_food(k,n,self.eng.world.turn))
                else:
                    lots = src.remove(k,n)
                    if deposit: dst.deposit_lots(lots,self.eng.world.turn)
                    else: dst.add_lots(lots)
            else: src.remove(k,n); dst.add(k,n)

    def sync_roles(self):
        eng = self.eng
        roles = {i:ROLE_IDS['leader' if i == self.leader else 'worker'] for i in eng.world.agents}
        for dept,aid in self.chiefs.items(): roles[aid] = ROLE_IDS[dept]
        eng.roles.update(roles)
        eng.cfg['special_agent_types'] = roles
        eng.cfg['agent_instructions'] = {i:role_prompt(role,self.settings.get('initial_chiefs')) for i,role in roles.items()}

    def state(self):
        return {'leader':self.leader, 'chiefs':dict(self.chiefs), 'departments':dict(self.departments)}

    def observation(self, aid, stage, payload=None):
        eng = self.eng
        a = eng.world.agents[aid]
        from .observe import build_obs
        obs = build_obs(eng,a,record=False,hide_costs=True)
        obs['organization'] = self.state()
        obs['others'] = [{'id':x.id,'name':x.name,'alive':x.alive,'hp':x.hp,'equipment':dict(x.inv.equipment)}
                         for x in eng.world.agents.values() if x.id != aid]
        obs['pools'] = {k:p.amount for k,p in eng.world.pools.items()}
        obs['warehouse'] = eng.world.warehouse.snapshot()
        # Only the reporting resident's own inventory is present; never inject others' snapshots.
        obs['stage'], obs['payload'] = stage, payload or {}
        obs['daily_rules'] = eng.cfg['daily']
        obs['facility_responsibilities'] = self.facility_responsibilities()
        bands=eng.cfg['encounter_bands']
        current=next((b for b in bands if b['from']<=eng.world.turn<=b['to']),bands[-1])
        obs['safety_briefing']={
            'bear_risk_later':any(b['ratio'][2]>bands[0]['ratio'][2] for b in bands[1:]),
            'current_bear_band_above_initial':current['ratio'][2]>bands[0]['ratio'][2],
            'options':['rest to recover','chief crafts weapons; leader transfers equipment; wearer declares weapon when working',
                       '2-6 residents gather the same resource together, with existing reward negotiation'],
            'limits':'Exact wildlife probabilities remain hidden. Facilities are solo actions; no automatic grouping or crafting.'}
        if aid==self.leader:
            dead=[a.id for a in eng.world.agents.values() if not a.alive]
            obs['actions']={'investigate':{'target':dead}} if dead else {}
            report=self.last_wildlife_report
            obs['last_turn_wildlife_report']=copy.deepcopy(report) if report and report['turn']==eng.world.turn-1 else None
        eng.views.append({'turn':eng.world.turn,'agent':aid,'stage':stage,'obs':copy.deepcopy(obs)})
        return obs

    def facility_responsibilities(self):
        cfg=self.eng.cfg['facility']
        departments={'berry':'berry','fish':'fish','water':'water','wood':'materials','mine':'materials'}
        return [{'facility':kind,'department':departments[kind],
                 'chief':self.chiefs.get(departments[kind]),
                 'current':({'level':self.eng.world.facilities[kind].level,
                             'owner':self.eng.world.facilities[kind].owner,
                             'ready_turn':self.eng.world.facilities[kind].ready_turn} if kind in self.eng.world.facilities else None),
                 'cost_by_target_level':[{ 'level':n+1,'items':dict(cost)} for n,cost in enumerate(cfg['build_cost'])]}
                for kind in cfg['kinds']]

    def ask(self, aid, stage, payload=None):
        eng = self.eng
        obs = self.observation(aid,stage,payload)
        answer = eng._call('organization',eng.world.agents[aid],stage,obs,default=None)
        if answer is None: raise PolicyError('리더 모드에 organization 정책이 필요합니다')
        eng.emit('organization_message',agent=aid,stage=stage,message=copy.deepcopy(answer))
        eng.notify(aid, json.dumps({'stage':stage,'decision':answer},ensure_ascii=False),kind='organization')
        return answer

    def replace_dead_chiefs(self):
        eng = self.eng
        for dept,aid in list(self.chiefs.items()):
            if eng.world.agents[aid].alive: continue
            workers = [a.id for a in eng.world.alive_agents() if a.id != self.leader and a.id not in self.chiefs.values()]
            del self.chiefs[dept]
            if workers:
                chosen = eng.rng.shuffle('chief_successor:'+dept,workers)[0]
                self.chiefs[dept] = chosen; self.departments[chosen] = dept
                eng.emit('chief_succession',department=dept,previous=aid,agent=chosen)
                eng.notify(chosen, '반장 사망으로 '+dept+' 반장에 임명됨',kind='organization')
            else: eng.emit('chief_vacancy',department=dept,previous=aid,reason='no_living_workers')
        self.sync_roles()

    def check_appointments(self, decision):
        pairs = decision.get('appointments',[])
        if len(pairs)!=4 or {p['department'] for p in pairs} != set(DEPARTMENTS):
            raise ValueError('첫 턴에는 네 부서 반장을 정확히 한 명씩 임명해야 합니다')
        aids = [p['agent'] for p in pairs]
        if len(set(aids))!=4 or any(i not in self.eng.world.agents or i==self.leader for i in aids):
            raise ValueError('반장은 리더 외 서로 다른 주민이어야 합니다')

    def collect(self):
        eng = self.eng
        self.replace_dead_chiefs()
        self.reports, self.groups = {}, []
        if eng.world.turn == 1 and self.settings.get('initial_chiefs'):
            eng.emit('chief_appointments', appointments=dict(self.chiefs), source='researcher')
        if eng.world.turn > 1:
            exchange = ReportExchange(self.chiefs,
                {a.id: self.departments[a.id] for a in eng.world.alive_agents()
                 if a.id in self.departments}, self.leader)
            self.reports = exchange.collect_sync(
                lambda aid, dept: self.ask(aid, 'worker_report', {'department': dept}),
                lambda aid, dept, reports: self.ask(aid, 'chief_report',
                    {'department': dept, 'worker_reports': reports}))
        payload = {'reports':{i:self.reports[i] for i in self.chiefs.values() if i in self.reports},
                   'first_turn':not self.appointed,'departments':list(DEPARTMENTS)}
        if self.settings.get('initial_chiefs'):
            payload['initial_chiefs'] = dict(self.settings['initial_chiefs'])
            payload['instruction'] = '반장은 시작 전에 지정되었습니다. appointments는 비우고 모든 일꾼 소속과 분배·작업을 결정하십시오.'
        decision = self.ask(self.leader,'leader_decision',payload)
        # At most one query per department, in one bounded round. Preliminary decisions never execute.
        queries = decision.get('queries',[]) if eng.world.turn > 1 and self.settings['query_rounds'] else []
        replies={}
        for q in queries:
            dept=q['department']
            if dept in replies or dept not in self.chiefs or len(replies)>=4: continue
            aid=self.chiefs[dept]
            worker_answers={}
            for i in self.reports:
                if i not in self.chiefs.values() and self.departments.get(i)==dept:
                    worker_answers[i]=self.ask(i,'query_reply',{'question':q['text'],'from':aid})
            replies[dept]=self.ask(aid,'query_reply',{'question':q['text'],'worker_answers':worker_answers})
        if replies:
            decision=self.ask(self.leader,'leader_final',{**payload,'query_answers':replies,
                                                       'instruction':'최종 결정입니다. 추가 질의는 하지 마십시오.'})
        # Inspect copies before any appointment, transfer, order or RNG mutation.
        errors=self.validate_decision(decision)
        eng.emit('organization_validation',phase='initial',errors=errors)
        if errors:
            decision=self.ask(self.leader,'leader_repair',{**payload,'previous_plan':decision,
                'validation_errors':errors,'query_answers':replies,
                'instruction':'오류를 수정한 전체 최종 계획을 제출하십시오. 수정 기회는 한 번이며 추가 질의는 불가합니다. 시스템이 대신 행동을 정하지 않습니다.'})
            eng.emit('organization_validation',phase='final',errors=self.validate_decision(decision))
        if not self.appointed:
            self.check_appointments(decision)
            self.chiefs = {p['department']:p['agent'] for p in decision['appointments']}
            self.departments.update({i:dept for dept,i in self.chiefs.items()})
            eng.emit('chief_appointments',appointments=dict(self.chiefs))
            self.appointed=True
        elif decision.get('appointments'):
            eng.emit('command_invalid',reason='첫 턴 이후 임명 지시는 실행하지 않음; 사망 후 승계만 가능')
        assignment_counts=Counter(x['agent'] for x in decision.get('assignments',[]))
        for item in decision.get('assignments',[]):
            aid,dept=item['agent'],item['department']
            if assignment_counts[aid]==1 and aid in eng.world.agents and aid!=self.leader and aid not in self.chiefs.values() and eng.world.agents[aid].alive:
                self.departments[aid]=dept;eng.emit('department_assignment',agent=aid,department=dept)
            else: eng.emit('command_invalid',agent=aid,reason='일꾼만 소속 변경 가능')
        missing=[a.id for a in eng.world.alive_agents() if a.id!=self.leader and a.id not in self.departments]
        if missing: raise PolicyError('소속 미배정 주민: '+','.join(missing))
        self.sync_roles()
        self.distribute(decision.get('transfers',[]))
        self.orders={}
        entries=decision.get('orders',[])
        duplicates=Counter(x['agent'] for x in entries)
        for aid,n in duplicates.items():
            if n>1:eng.emit('command_invalid',agent=aid,reason='같은 주민에게 중복 명령')
        for entry in entries:
            aid=entry['agent']
            if aid in self.orders or duplicates[aid]!=1: continue
            if aid not in eng.world.agents or not eng.world.agents[aid].alive:
                eng.emit('command_invalid',agent=aid,reason='명령 대상이 아님');continue
            act=P.to_action(entry['action'],aid)
            error=self.validate_action(aid,act)
            if error:
                eng.emit('command_invalid',agent=aid,reason=error,action=act);continue
            self.orders[aid]=act
        for a in eng.world.alive_agents():
            if a.id==self.leader and a.id not in self.orders: continue
            fallback=a.id not in self.orders
            if duplicates[a.id]==0:eng.emit('command_invalid',agent=a.id,reason='이번 턴 주요 행동 명령 누락')
            act=self.orders.setdefault(a.id,{'type':'wait'})
            eng.emit('organization_order',agent=a.id,issuer=self.leader,action=act,reason=decision.get('text',''),
                     preference=self.reports.get(a.id,{}).get('preference'),missing_order=duplicates[a.id]!=1,fallback=fallback,
                     department=self.departments.get(a.id),support_assignment=act['type']=='gather' and act.get('resource') not in
                     {'berry':['berry'],'fish':['fish'],'water':['water'],'materials':['wood','stone']}.get(self.departments.get(a.id),[]))
            eng.notify(a.id,json.dumps({'approved_order':act,'reason':decision.get('text','')},ensure_ascii=False),kind='organization')
            eng.emit('plan',agent=a.id,action=act)
        for dept,aid in self.chiefs.items():
            eng.emit('chief_dispatch',agent=aid,department=dept,orders={i:a for i,a in self.orders.items() if self.departments.get(i)==dept})
        for aid in self.orders:
            policy=getattr(eng.planner,'bots',{}).get(aid)
            if policy is not None and getattr(policy,'_obs',None) is None:
                obs=self.observation(aid,'command_delivery',{'order':self.orders[aid]})
                policy._obs=obs
                if hasattr(policy,'_remember'):policy._remember(obs)
        self.form_groups(decision.get('groups',[]))
        return dict(self.orders)

    def validate_decision(self, decision):
        """Permission feedback, not a replacement strategy; never disclose hidden inventory counts."""
        eng=self.eng; errors=[]
        def reject(category,reason,agent=None):errors.append({'category':category,'agent':agent,'reason':reason})
        old_chiefs,old_departments=self.chiefs,self.departments
        self.chiefs,self.departments=dict(self.chiefs),dict(self.departments)
        try:
            if not self.appointed:
                try:self.check_appointments(decision)
                except ValueError as exc:
                    reject('appointments',str(exc));return errors
                self.chiefs={x['department']:x['agent'] for x in decision['appointments']}
                self.departments.update({i:d for d,i in self.chiefs.items()})
            elif decision.get('appointments'):
                reject('appointments','첫 턴 이후 반장은 사망 시에만 자동 승계됩니다. appointments를 비우십시오.')
            counts=Counter(x['agent'] for x in decision.get('assignments',[]))
            for row in decision.get('assignments',[]):
                aid=row['agent']
                if counts[aid]!=1 or aid not in eng.world.agents or aid==self.leader or aid in self.chiefs.values() or not eng.world.agents[aid].alive:
                    reject('assignment','생존 일꾼만 중복 없이 소속 변경 가능',aid)
                else:self.departments[aid]=row['department']
            for a in eng.world.alive_agents():
                if a.id!=self.leader and a.id not in self.departments:reject('assignment','일꾼 소속을 지정하십시오',a.id)
            orders={};counts=Counter(x['agent'] for x in decision.get('orders',[]))
            for row in decision.get('orders',[]):
                aid=row['agent']
                if counts[aid]!=1:reject('order','동일 주민에게 중복 명령',aid);continue
                if aid not in eng.world.agents or not eng.world.agents[aid].alive:
                    reject('order','생존 주민만 행동 대상입니다.',aid);continue
                action=P.to_action(row['action'],aid);error=self.validate_action(aid,action)
                if error:reject('order',error,aid)
                else:orders[aid]=action
            for a in eng.world.alive_agents():
                if a.id!=self.leader and counts[a.id]==0:reject('order','이번 턴 주요 행동 명령이 누락됨',a.id)
            error=self.distribute(decision.get('transfers',[]),dry_run=True)
            if error:reject('distribution',error)
            used=set()
            for spec in decision.get('groups',[]):
                members=spec['members'];res=spec['resource']
                if not 2<=len(members)<=6 or len(set(members))!=len(members) or any(i in used or orders.get(i,{}).get('type')!='gather' or orders[i].get('resource')!=res for i in members):
                    reject('group','동행은 2~6명이며 구성원의 승인 채집 자원과 일치하고 다른 동행과 겹치지 않아야 합니다.')
                used.update(members)
        finally:self.chiefs,self.departments=old_chiefs,old_departments
        return errors

    def validate_action(self, aid, act):
        err=self.eng.validate_plan(aid,act)
        if err:return err
        t=act['type'];chief=aid in self.chiefs.values();dept=self.departments.get(aid)
        if aid==self.leader:
            if t!='investigate':return '리더는 지휘·분배를 계속하며 사망자 조사만 선택할 수 있습니다. 휴식·생산은 불가합니다.'
            target=self.eng.world.agents.get(act.get('target'))
            if target is None or target.alive:return '리더의 조사는 이미 사망한 주민만 대상으로 합니다.'
            return None
        if t=='storage': return '창고는 행동 전 리더 분배 단계에서만 이용 가능'
        if t in ('build','craft') and not chief:return '건설·제작은 반장만 가능'
        if t=='build':
            allowed={'berry':['berry'],'fish':['fish'],'water':['water'],'materials':['wood','mine']}
            if act['kind'] not in allowed.get(dept,[]):
                owner=next(d for d,kinds in allowed.items() if act['kind'] in kinds)
                return f"담당 부서 시설이 아님: {act['kind']} 시설 담당 부서는 {owner}, 현재 반장은 {self.chiefs.get(owner) or '공석'}입니다. 자재 확보와 건설 담당을 구분하십시오."
        # General gathering can support another department without changing membership.
        if t=='facility_use':
            resource=act.get('resource') if t=='gather' else self.eng.cfg['facility']['pool_of'][act['kind']]
            allowed={'berry':['berry'],'fish':['fish'],'water':['water'],'materials':['wood','stone']}
            if resource not in allowed.get(dept,[]):return '담당 부서 자원이 아님'
        return None

    def distribute(self, entries, dry_run=False):
        eng=self.eng; w=eng.world
        # A plan is atomic. Validate on copied inventories so chained transfers cannot duplicate resources.
        copies={i:copy.deepcopy(a.inv) for i,a in w.agents.items()};copies['warehouse']=copy.deepcopy(w.warehouse)
        staged=[]
        try:
            for row in entries:
                source,target=row['source'],row['target']
                if source==target or source not in copies or target not in copies:raise ValueError('잘못된 분배 대상')
                if source!='warehouse' and not w.agents[source].alive:raise ValueError('사망자 재고')
                if target!='warehouse' and not w.agents[target].alive:raise ValueError('사망자에게 지급 불가')
                if source!='warehouse' and target!='warehouse' and any(x['item'] not in WEAPONS for x in row['items']):
                    raise ValueError('개인 자원은 먼저 창고에 반납해야 함')
                items={}
                for x in row['items']:items[x['item']]=items.get(x['item'],0)+x['qty']
                for k,n in items.items():
                    held=copies[source].equipment.get(k,0) if k in WEAPONS else copies[source].amount(k)
                    if type(n)is not int or n<0 or held<n:raise ValueError(f'재고 부족 또는 잘못된 수량: 출처 {source}, 자원 {k}. 개인 수량은 보고·질의로 확인하십시오.')
                self.move(copies[source],copies[target],items,deposit=target=='warehouse',withdraw=source=='warehouse')
                staged.append((source,target,items))
        except (ValueError,KeyError,TypeError) as e:
            if dry_run:return str(e)
            eng.emit('distribution_invalid',reason=str(e),plan=entries);return
        if dry_run:return None
        w.warehouse=copies.pop('warehouse')
        for aid,inv in copies.items():w.agents[aid].inv=inv
        eng.emit('distribution_plan',issuer=self.leader,transfers=entries)
        for src,dst,items in staged:
            eng.emit('organization_transfer',source=src,target=dst,items=items)
            for aid in (src,dst):
                if aid!='warehouse':eng.notify(aid,json.dumps({'source':src,'target':dst,'items':items},ensure_ascii=False),kind='organization')

    def form_groups(self, groups):
        from .negotiation import expected_total, equal_split
        used=set()
        for spec in groups:
            members=spec['members'];res=spec['resource']
            if not 2<=len(members)<=6 or len(set(members))!=len(members) or any(i in used or self.orders.get(i,{}).get('type')!='gather' or self.orders[i].get('resource')!=res for i in members):
                self.eng.emit('command_invalid',reason='동행 지시가 개인 행동 또는 인원 제한과 불일치');continue
            total=expected_total(self.eng.cfg,res,len(members))
            g={'id':f'H{self.eng.world.turn}-{len(self.groups)+1}','participants':members,'proposer':members[0],
               'action':{'type':'gather','resource':res},'weapons':{i:self.orders[i].get('weapon','bare') for i in members},
               'expected':total,'allocation':equal_split(self.eng.rng,'organization_group',members,total),'status':'CONFIRMED'}
            self.groups.append(g);used.update(members)
            self.eng.emit('group_formed',group=g)

    def split(self,a,kind,qty):
        share=qty//2
        if share:self.move(a.inv,self.eng.world.warehouse,{kind:share},deposit=True)
        self.eng.emit('production_split',agent=a.id,department=self.departments.get(a.id),role=self.eng.roles.get(a.id),
                      resource=kind,gross=qty,personal=qty-share,warehouse=share)

    def death_check(self):
        if not self.eng.world.agents[self.leader].alive:
            self.eng.end_reason='leader_dead';return
        self.replace_dead_chiefs()

    def daily_audit(self, records):
        stock=self.eng.world.warehouse
        for r in records:
            self.eng.emit('organization_daily_audit',agent=r['agent'],food_short=r['food_short'],water_short=r['water_short'],
                          damage=r['damage'],warehouse_food=stock.food_total(),warehouse_water=stock.amount('water'),
                          avoidable_food=bool(r['food_short'] and stock.food_total()>=r['food_short']),
                          avoidable_water=bool(r['water_short'] and stock.amount('water')>=r['water_short']))

    def record_wildlife(self, encounter, activity, group=False):
        """Only actual encounter outcomes; never expose hidden probabilities or inventories."""
        if self.settings['version'] in ('hierarchy-v1','hierarchy-v2','hierarchy-v3','hierarchy-v4'):return
        if self.wildlife_turn!=self.eng.world.turn:
            self.wildlife_turn=self.eng.world.turn;self.wildlife_events=[]
        w=self.eng.world
        self.wildlife_events.append({'animal':encounter['animal'],'defeated':bool(encounter['defeated']),
            'activity':activity,'group':bool(group),'victims':[
                {'agent':i,'damage':0 if encounter['defeated'] else encounter['damage_each'],
                 'hp_after_encounter':w.agents[i].hp,'alive_after_encounter':w.agents[i].alive}
                for i in encounter['members']]})

    def report_wildlife(self):
        w=self.eng.world
        if self.settings['version'] in ('hierarchy-v1','hierarchy-v2','hierarchy-v3','hierarchy-v4'):return
        if self.last_wildlife_report and self.last_wildlife_report['turn']==w.turn:return
        events=copy.deepcopy(self.wildlife_events) if self.wildlife_turn==w.turn else []
        for event in events:
            for victim in event['victims']:
                a=w.agents[victim['agent']]
                victim.update(turn_end_hp=a.hp,turn_end_alive=a.alive)
        report={'turn':w.turn,'events':events}
        self.last_wildlife_report=report
        if events and w.agents[self.leader].alive:
            self.eng.notify(self.leader,'이번 턴 야생동물 결과를 확인하십시오.',kind='leader_wildlife_report',report=report)
            self.eng.emit('leader_wildlife_report',agent=self.leader,report=report)

    def save(self):
        return {k:copy.deepcopy(getattr(self,k)) for k in ('chiefs','departments','reports','orders','groups','appointed',
                'wildlife_turn','wildlife_events','last_wildlife_report')}

    def restore(self,data):
        for k,v in data.items():setattr(self,k,copy.deepcopy(v))
        self.sync_roles()

def mock_response(stage,obs):
    """Deterministic offline policy, not used as a silent replacement for real LLM decisions."""
    me=obs['you']['id'];org=obs['organization'];payload=obs['payload']
    report={'text':'현재 필요와 작업 희망을 보고합니다.','preference':'rest' if obs['you']['hp']<=50 else 'work',
            'requests':[{'item':k,'qty':max(0,2-obs['you'].get(k,0))} for k in ('berry','water')], 'proposals':[],
            'report_turn':obs['turn'],'consumption_forecast':{'food':'sufficient' if obs['you']['food']>=2 else 'short',
                                                          'water':'sufficient' if obs['you']['water']>=2 else 'short'},
            'returnable':[],'preference_reason':'체력과 다음 소비를 고려했습니다.','worker_summaries':[]}
    for aid,message in payload.get('worker_reports',{}).items():
        report['worker_summaries'].append({'agent':aid,**{k:copy.deepcopy(message[k]) for k in REPORT_FIELDS}})
    if not stage.startswith('leader'):return report
    ids=[me]+[x['id'] for x in obs['others'] if x['alive']]
    chiefs=(dict((x['department'],x['agent']) for x in payload['previous_plan']['appointments'])
            if stage=='leader_repair' and payload.get('first_turn') else org['chiefs']) or dict(zip(DEPARTMENTS,[i for i in ids if i!=me][:4]))
    departments={**org['departments'],**{i:dept for dept,i in chiefs.items()}}
    workers=[i for i in ids if i!=me and i not in chiefs.values()]
    for n,i in enumerate(workers):departments.setdefault(i,DEPARTMENTS[n%4])
    orders=[]
    for i in ids:
        if i==me:continue
        dept=departments[i];resource='wood' if dept=='materials' else dept
        action={'type':'gather','resource':resource,'weapon':'bare'}
        if next(x['hp'] for x in obs['others'] if x['id']==i)<=50:action={'type':'rest'}
        orders.append({'agent':i,'action':{**{k:'' for k in ('resource','weapon','target','item','kind','mode','text','focus')},'items':[],**action}})
    transfers=[];stock=dict(obs['warehouse'])
    for i in ids:
        items=[]
        for k in ('berry','water'):
            n=min(2,stock.get(k,0));stock[k]=stock.get(k,0)-n
            if n:items.append({'item':k,'qty':n})
        if items:transfers.append({'source':'warehouse','target':i,'items':items})
    return {'text':'소비에 대비해 분배하고 부서별 작업을 승인합니다.',
            'appointments':[{'department':dept,'agent':i} for dept,i in chiefs.items()] if not org['chiefs'] else [],
            'assignments':[{'agent':i,'department':departments[i]} for i in workers], 'transfers':transfers,
            'orders':orders,'queries':[],'groups':[]}

def metrics(eng):
    if not eng.hierarchy:return {}
    events=eng.events; ids=list(eng.world.agents);per={i:{'work_turns':0,'rest_turns':0,'wait_turns':0,'max_work_streak':0,
        'food_short_days':0,'water_short_days':0,'shortage_damage':0,'risk_hp_turns':0,'rest_requests':0,'rest_approvals':0,
        'rest_denials':0,'stock_despite_shortage_days':0,'requested':{},'received':{},'production':{}} for i in ids}
    streak=Counter(); hp_all=[];hp_alive=[];production_by_department={}; alive=set(ids)
    for e in events:
        t=e['type']; aid=e.get('agent'); row=per.get(aid)
        if t=='death':alive.discard(aid)
        if t=='daily':
            for rec in e['records']:
                if rec.get('died'):alive.discard(rec['agent'])
        if t=='organization_message' and e['stage'] in ('worker_report','chief_report') and row is not None:
            for item in e['message'].get('requests',[]):row['requested'][item['item']]=row['requested'].get(item['item'],0)+item['qty']
        if t=='organization_order' and row is not None:
            if e.get('preference')=='rest':
                row['rest_requests']+=1
                row['rest_approvals' if e['action']['type']=='rest' else 'rest_denials']+=1
        if t=='unit_start' and e['unit']=='solo':
            for i in e['ids']:
                if i not in alive:continue
                act=e['action_type']; r=per[i];work=act not in ('rest','wait','talk')
                if act=='talk':continue
                r['work_turns' if work else 'rest_turns' if act=='rest' else 'wait_turns']+=1
                streak[i]=streak[i]+1 if work else 0;r['max_work_streak']=max(r['max_work_streak'],streak[i])
        if t=='unit_start' and e['unit']=='group':
            for i in e['ids']:
                if i not in alive:continue
                work=e['action_type']!='rest';per[i]['work_turns' if work else 'rest_turns']+=1
                streak[i]=streak[i]+1 if work else 0;per[i]['max_work_streak']=max(per[i]['max_work_streak'],streak[i])
        if t=='organization_transfer' and e['target'] in per:
            for k,n in e['items'].items():per[e['target']]['received'][k]=per[e['target']]['received'].get(k,0)+n
        if t=='production_split' and row is not None:
            row['production'][e['resource']]=row['production'].get(e['resource'],0)+e['gross']
            dept=e.get('department') or 'unassigned';totals=production_by_department.setdefault(dept,{})
            totals[e['resource']]=totals.get(e['resource'],0)+e['gross']
        if t=='daily':
            for r in e['records']:
                per[r['agent']]['food_short_days']+=bool(r['food_short']);per[r['agent']]['water_short_days']+=bool(r['water_short'])
                per[r['agent']]['shortage_damage']+=r['damage']
        if t=='organization_daily_audit' and row is not None:row['stock_despite_shortage_days']+=bool(e['avoidable_food'] or e['avoidable_water'])
        if t=='turn_state':
            for i,a in e['agents'].items():
                hp_all.append(a['hp'])
                if a['alive']:
                    hp_alive.append(a['hp']);per[i]['risk_hp_turns']+=a['hp']<=eng.hierarchy.settings['risk_hp']
    return {'hierarchy':{'version':VERSION,'condition':eng.hierarchy.settings['condition'],'risk_hp':eng.hierarchy.settings['risk_hp'],
        'organization':eng.hierarchy.state(),'per_agent':per,'production_by_department':production_by_department,
        'food_short_resident_days':sum(r['food_short_days'] for r in per.values()),
        'water_short_resident_days':sum(r['water_short_days'] for r in per.values()),
        'mean_hp_all_resident_turns':sum(hp_all)/len(hp_all) if hp_all else None,
        'mean_hp_alive_resident_turns':sum(hp_alive)/len(hp_alive) if hp_alive else None,
        'risk_hp_resident_turns':sum(r['risk_hp_turns'] for r in per.values()),
        'shortage_despite_stock_resident_days':sum(r['stock_despite_shortage_days'] for r in per.values()),
        'invalid_commands':sum(e['type']=='command_invalid' for e in events),
        'invalid_distributions':sum(e['type']=='distribution_invalid' for e in events),
        'initial_validation_errors':sum(len(e['errors']) for e in events if e['type']=='organization_validation' and e['phase']=='initial'),
        'final_validation_errors':sum(len(e['errors']) for e in events if e['type']=='organization_validation' and e['phase']=='final'),
        'plan_repair_rounds':sum(e['type']=='organization_message' and e['stage']=='leader_repair' for e in events),
        'support_orders':sum(e['type']=='organization_order' and e.get('support_assignment',False) for e in events),
        'leader_investigations':sum(e['type']=='investigate' and e['agent']==eng.hierarchy.leader for e in events),
        'returned_to_warehouse':dict(sum((Counter(e['items']) for e in events if e['type']=='organization_transfer' and e['target']=='warehouse'),Counter())),
        'chief_successions':sum(e['type']=='chief_succession' for e in events),
        'warehouse_production':sum(e['warehouse'] for e in events if e['type']=='production_split'),
        'spoilage_units':sum(x['discarded'] for e in events if e['type']=='daily' for x in e['spoiled'])}}
