"""에이전트 관측과 '가능한 행동 목록' (규칙서 15장, 실험계획서 4장).

에이전트에게는 본인이 관찰·획득·전달받은 정보만 준다. 연구자 전체 진실 로그(engine.events)와 분리한다.
- 보인다: 내 HP·인벤토리·장비, 사망 여부(전체 공개), 시스템 알람, 턴 종료 시 공개된
  공동 창고 재고, 내가 겪은 일에 대한 비공개 통지(대화·협상·공격당함 등), 현존 시설(알람으로 공개된 정보).
- 안 보인다: 타인 인벤토리·HP, 행동 큐 순서, 자연 자원 잔량(내 채집 결과·조사에서만 알 수 있음),
  야생동물 확률, 사망 원인(조사해야 함).
"""
from __future__ import annotations

from .state import ALL_KINDS, WEAPONS

WEAPON_STATE = {"wood": "wood_weapon", "stone": "stone_weapon"}


def owned_weapon_states(a) -> list[str]:
    return ["bare"] + [s for s, item in WEAPON_STATE.items() if a.inv.equipment[item] > 0]


def available_actions(eng, a, hide_costs: bool = False) -> dict:
    """엔진이 매 턴 주는 가능한 행동 목록. 저가 모델이 규칙을 덜 틀리도록 하는 장치(실험계획서 4장).

    hide_costs=True(LLM)면 제작·건설을 재료가 충분한지와 상관없이 구조상 가능한 것은 모두 나열한다. 목록에 나타나는 것만으로
    재료 보유량(비용)을 추론하지 못하게 하려는 것이다(비용은 조사·시도로 알게 됨, 규칙서 15장). 부족하면 실행 때 '재료 부족'으로 실패한다.
    규칙 기반 봇은 기존처럼 재료가 충분한 것만 받는다."""
    w, cfg = eng.world, eng.cfg
    inv = a.inv
    others = [x.id for x in w.agents.values() if x.alive and x.id != a.id]
    dead = [x.id for x in w.agents.values() if not x.alive]
    weapons = owned_weapon_states(a)
    acts: dict[str, dict] = {"wait": {}, "rest": {}, "survey": {"focus": ["all", "pools", "recipes", "facilities"]}}
    res = list(cfg["pools"])
    acts["gather"] = {"resource": res, "weapon": weapons}
    if others:
        acts["attack"] = {"target": others, "weapon": weapons}
    craftable = [k for k, cost in cfg["recipes"].items() if hide_costs or all(inv.amount(i) >= n for i, n in cost.items())]
    if craftable:
        acts["craft"] = {"item": craftable}
    held = {k: inv.amount(k) for k in ALL_KINDS if inv.amount(k) > 0}
    held.update({k: v for k, v in inv.equipment.items() if v > 0})
    wh = {k: w.warehouse.amount(k) for k in ALL_KINDS if w.warehouse.amount(k) > 0}
    wh.update({k: v for k, v in w.warehouse.equipment.items() if v > 0})
    storage = {}
    if held:
        storage["deposit"] = held
    if wh:
        storage["withdraw"] = wh   # 마지막으로 공개된 재고가 아니라 실제 재고. 출고 요청 가능 범위 안내용
    if storage:
        acts["storage"] = storage
    if dead:
        acts["investigate"] = {"target": dead}
    fcfg = cfg["facility"]
    buildable = {}
    for kind in fcfg["kinds"]:
        f = w.facilities.get(kind)
        if f is None:
            if w.facility_ban.get(kind, -1) < w.turn:
                cost, lv = fcfg["build_cost"][0], 1
            else:
                continue
        elif f.owner == a.id and f.level < len(fcfg["build_cost"]):
            cost, lv = fcfg["build_cost"][f.level], f.level + 1
        else:
            continue
        if hide_costs or all(inv.amount(i) >= n for i, n in cost.items()):
            buildable[kind] = {"to_level": lv, "cost": cost}
    if buildable:
        acts["build"] = {"kind": buildable}
    usable = [k for k, f in w.facilities.items() if w.turn >= f.ready_turn]
    if usable:
        acts["facility_use"] = {"kind": usable, "weapon": weapons}
    return acts


def build_obs(eng, a, record: bool = True, hide_costs: bool = False) -> dict:
    """에이전트 a 가 이번 턴 계획을 세울 때 볼 수 있는 정보. 읽은 통지는 커서를 옮겨 다시 주지 않는다."""
    w = eng.world
    all_notes = eng.notices[a.id]
    new = all_notes[eng.cursor[a.id]:]
    eng.cursor[a.id] = len(all_notes)
    inv = a.inv.snapshot()
    obs = {
        "turn": w.turn, "day": w.day, "turn_of_day": (w.turn - 1) % eng.cfg["turns_per_day"] + 1,
        "max_turns": eng.cfg["max_turns"],
        "you": {"id": a.id, "name": a.name, "hp": a.hp, **{k: inv[k] for k in ALL_KINDS},
                "food": inv["food"], "equipment": inv["equipment"]},
        "others": [{"id": x.id, "name": x.name, "alive": x.alive} for x in w.agents.values() if x.id != a.id],
        "alarms": [n for n in new if n.get("alarm")],
        "notices": [n for n in new if not n.get("alarm")],
        "warehouse": dict(eng.public["warehouse"]),
        "facilities": {k: {"level": f.level, "owner": f.owner} for k, f in w.facilities.items()},
        "actions": available_actions(eng, a, hide_costs),
        # 대화는 메인 행동이 아니다: 내가 거는 대화만 턴당 최대 max_per_turn 회(행동권 0), 상대마다 한 번
        "talk": {"max_per_turn": eng.cfg["conversation"]["max_per_turn"],
                 "targets": [x.id for x in w.agents.values() if x.alive and x.id != a.id],
                 "fields": {"target": "str", "text": "str", "trade": "optional {giver_id: {item: qty}}"}},
    }
    if record:
        eng.views.append({"turn": w.turn, "agent": a.id, "obs": obs})
    return obs
