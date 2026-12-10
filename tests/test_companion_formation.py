import random

import pytest

from aiworld24.companion import (BLOCKED, DEAD, INVALID, NOT_ALL, OTHER, run_formation,
                                 validate_proposal)
from aiworld24.config import load_config
from aiworld24.engine import Engine


class SP:
    """대본형 정책. proposals: {id: {...}}, picks: {id: 'proposer:A2' | 'own' | callable | 고정 값}."""

    def __init__(self, plans=None, proposals=None, picks=None):
        self.plans, self.proposals, self.picks = plans or {}, proposals or {}, picks or {}
        self.choose_calls = []

    def plan(self, eng, a):
        return self.plans.get(a.id, {"type": "wait"})

    def propose(self, eng, a):
        return self.proposals.get(a.id)

    def choose(self, eng, a, options):
        self.choose_calls.append(a.id)
        spec = self.picks.get(a.id, "own")
        if callable(spec):
            return spec(options)
        if spec == "own":
            spec = f"proposer:{a.id}"
        if isinstance(spec, str) and spec.startswith("proposer:"):
            who = spec.split(":")[1]
            for o in options:
                if o["proposer"] == who and not o["disabled"]:
                    return o["id"]
            return None
        return spec


def gather(res="berry"):
    return {"type": "gather", "resource": res}


def prop(*parts, action=None):
    return {"action": action or gather(), "participants": list(parts)}


def setup(policy, seed=0):
    e = Engine(load_config(), policy, seed)
    e.world.turn = 1
    e.rng.turn = 1
    plans = {a.id: e._call("plan", a) for a in e.world.alive_agents()}
    return e, plans


def last(e, t):
    return [x for x in e.events if x["type"] == t]


# ---------------------------------------------------------------- 성립
def test_unanimous_pair_forms_group():
    sp = SP(proposals={"A1": prop("A1", "A2")}, picks={"A1": "own", "A2": "proposer:A1"})
    e, plans = setup(sp)
    groups, members = run_formation(e, plans)
    assert members == {"A1", "A2"} and len(groups) == 1
    g = groups[0]
    assert g["status"] == "FORMED" and g["participants"] == ["A1", "A2"] and g["action"] == gather()


def test_proposer_has_no_extra_power_everyone_must_agree():
    sp = SP(proposals={"A1": prop("A1", "A2", "A3")}, picks={"A2": "proposer:A1", "A3": "proposer:A3"})
    e, plans = setup(sp)
    sp.picks["A3"] = lambda opts: "nonexistent"
    groups, members = run_formation(e, plans)
    assert groups == [] and members == set()


def test_six_player_group_allowed():
    ids = [f"A{i}" for i in range(1, 7)]
    sp = SP(proposals={"A1": prop(*ids)}, picks={i: "proposer:A1" for i in ids})
    e, plans = setup(sp)
    groups, members = run_formation(e, plans)
    assert len(groups[0]["participants"]) == 6 and members == set(ids)


def test_rest_group_allowed():
    sp = SP(proposals={"A1": prop("A1", "A2", action={"type": "rest"})},
            picks={"A2": "proposer:A1"})
    e, plans = setup(sp)
    groups, _ = run_formation(e, plans)
    assert groups[0]["action"] == {"type": "rest"}


def test_weapon_state_declared_at_selection():
    sp = SP(proposals={"A1": prop("A1", "A2")},
            picks={"A1": lambda o: {"proposal": o[0]["id"], "weapon": "wood"},
                   "A2": lambda o: o[0]["id"]})
    e, plans = setup(sp)
    groups, _ = run_formation(e, plans)
    assert groups[0]["weapons"] == {"A1": "wood", "A2": "bare"}


# ---------------------------------------------------------------- 실패 / 동시 판정
def test_selecting_other_proposal_fails_first_and_other_may_succeed():
    # A1:{A1,A2}  A2:{A2,A3}  A3:{A2,A3}. A2 는 A2 의 제안을 선택, A3 도 선택 -> A2/A3 제안만 성립
    sp = SP(proposals={"A1": prop("A1", "A2"), "A2": prop("A2", "A3"), "A3": prop("A2", "A3", "A1")},
            picks={"A1": "own", "A2": "proposer:A2", "A3": "proposer:A2"})
    e, plans = setup(sp)
    groups, members = run_formation(e, plans)
    assert [g["participants"] for g in groups] == [["A2", "A3"]]
    assert "A1" not in members
    failed = {x["proposal"]: x["reasons"] for x in last(e, "group_failed")}
    assert OTHER in failed["P1-1"].values()


def test_mutual_proposals_both_fail_when_each_picks_own_no_engine_priority():
    sp = SP(proposals={"A1": prop("A1", "A2"), "A2": prop("A1", "A2")},
            picks={"A1": "own", "A2": "own"})
    e, plans = setup(sp)
    groups, members = run_formation(e, plans)
    assert groups == [] and members == set()          # 엔진이 순서로 한쪽을 살려주지 않는다
    assert len(last(e, "group_failed")) == 2


def test_failed_member_not_auto_moved_to_other_proposal():
    # A1 은 A2 제안을 골랐지만 A2 가 자기 제안 대신 A3 제안을 골라 A2 제안이 실패 -> A1 은 어디에도 없음
    sp = SP(proposals={"A2": prop("A1", "A2"), "A3": prop("A2", "A3"), "A1": prop("A1", "A4")},
            picks={"A1": "proposer:A2", "A2": "proposer:A3", "A3": "own", "A4": "own"})
    e, plans = setup(sp)
    groups, members = run_formation(e, plans)
    assert [g["participants"] for g in groups] == [["A2", "A3"]]
    assert "A1" not in members and "A4" not in members


def test_no_option_keeps_personal_plan_and_no_choose_call():
    sp = SP(plans={"A5": gather("wood")}, proposals={"A1": prop("A1", "A2")}, picks={"A2": "proposer:A1"})
    e, plans = setup(sp)
    run_formation(e, plans)
    assert "A5" not in sp.choose_calls and plans["A5"] == gather("wood")


def test_invalid_selection_is_not_auto_replaced():
    sp = SP(proposals={"A1": prop("A1", "A2")}, picks={"A1": "own", "A2": lambda o: "bogus"})
    e, plans = setup(sp)
    groups, _ = run_formation(e, plans)
    assert groups == []
    assert last(e, "group_failed")[0]["reasons"]["A2"] == INVALID
    assert last(e, "selection_invalid")[0]["agent"] == "A2"


# ---------------------------------------------------------------- 공격 대상 차단
def test_attack_target_proposal_is_visible_but_disabled_and_blocks_group():
    sp = SP(plans={"A1": {"type": "attack", "target": "A2"}},
            proposals={"A2": prop("A1", "A2")}, picks={"A2": "own"})
    e, plans = setup(sp)
    groups, _ = run_formation(e, plans)
    assert groups == []
    reasons = last(e, "group_failed")[0]["reasons"]
    assert reasons == {"A1": BLOCKED}
    assert "A1" not in sp.choose_calls          # 선택 가능한 제안이 없어 선택 호출 자체가 없다


def test_blocked_option_shown_with_disabled_flag():
    sp = SP(plans={"A1": {"type": "attack", "target": "A2"}},
            proposals={"A2": prop("A1", "A2"), "A3": prop("A1", "A3")}, picks={"A1": "proposer:A3", "A3": "own"})
    shown = {}
    orig = sp.choose

    def spy(eng, a, opts):
        shown[a.id] = opts
        return orig(eng, a, opts)
    sp.choose = spy
    e, plans = setup(sp)
    groups, _ = run_formation(e, plans)
    flags = {o["proposer"]: o["disabled"] for o in shown["A1"]}
    assert flags == {"A2": True, "A3": False}
    assert [g["participants"] for g in groups] == [["A1", "A3"]]   # 막히지 않은 제안은 정상 성립


def test_block_detail_hidden_from_others_but_shown_to_blocked_agent():
    sp = SP(plans={"A1": {"type": "attack", "target": "A2"}},
            proposals={"A2": prop("A1", "A2", "A3")}, picks={"A2": "own", "A3": "proposer:A2"})
    e, plans = setup(sp)
    run_formation(e, plans)
    for who in ("A2", "A3"):
        n = e.notices[who][0]
        assert n["codes"] == [NOT_ALL] and n["own_block"] is False
    n1 = e.notices["A1"][0]
    assert n1["own_block"] is True
    assert e.notices["A4"] == []                        # 무관한 에이전트에게는 공개하지 않는다


# ---------------------------------------------------------------- 사망 참여자
def test_dead_participant_fails_proposal_without_shrinking_group():
    sp = SP(proposals={"A1": prop("A1", "A2", "A3")}, picks={"A1": "own", "A3": "proposer:A1"})
    e, plans = setup(sp)
    e.world.agents["A2"].alive = False
    plans.pop("A2", None)
    groups, _ = run_formation(e, plans)
    assert groups == []
    assert last(e, "group_failed")[0]["reasons"]["A2"] == DEAD
    assert DEAD in e.notices["A1"][0]["codes"]


# ---------------------------------------------------------------- 제안 검증
@pytest.mark.parametrize("p,frag", [
    ("x", "형식"),
    ({"action": {"type": "build"}, "participants": ["A1", "A2"]}, "동행으로 제안할 수 없는"),
    ({"action": {"type": "attack", "target": "A2"}, "participants": ["A1", "A2"]}, "동행으로"),
    ({"action": {"type": "facility_use"}, "participants": ["A1", "A2"]}, "동행으로"),
    ({"action": {"type": "gather", "resource": "gold"}, "participants": ["A1", "A2"]}, "자원"),
    (prop("A1"), "2~6"),
    (prop("A1", "A2", "A3", "A4", "A5", "A6", "A7"), "참여자 목록"),
    (prop("A2", "A3"), "제안자는"),
    (prop("A1", "A1"), "중복"),
    (prop("A1", "Z9"), "참여자 목록"),
])
def test_proposal_validation(p, frag):
    e, _ = setup(SP())
    assert frag in validate_proposal(e, "A1", p)


def test_invalid_proposal_dropped_with_notice():
    sp = SP(proposals={"A1": prop("A1")})
    e, plans = setup(sp)
    groups, _ = run_formation(e, plans)
    assert groups == [] and last(e, "proposal_invalid")[0]["agent"] == "A1"
    assert "검증 실패" in e.notices["A1"][0]["text"]


# ---------------------------------------------------------------- 불변식: 한 턴에 하나의 그룹
@pytest.mark.parametrize("seed", range(40))
def test_agent_never_in_two_groups_random(seed):
    rng = random.Random(seed)
    ids = [f"A{i}" for i in range(1, 7)]
    proposals = {}
    for i in ids:
        if rng.random() < 0.8:
            others = rng.sample([x for x in ids if x != i], rng.randint(1, 5))
            proposals[i] = prop(i, *others)

    def pick(opts):
        enabled = [o for o in opts if not o["disabled"]]
        return rng.choice(enabled)["id"]
    sp = SP(proposals=proposals, picks={i: pick for i in ids})
    e, plans = setup(sp, seed)
    groups, members = run_formation(e, plans)
    flat = [x for g in groups for x in g["participants"]]
    assert len(flat) == len(set(flat)) and set(flat) == members
    for g in groups:   # 성립한 그룹은 구성원 전원이 그 제안을 골랐다
        chosen = [x for x in e.events if x["type"] == "selections"][0]["choices"]
        assert all(chosen[x] == g["proposal_id"] for x in g["participants"])


def test_researcher_log_has_all_proposals_and_selections():
    sp = SP(proposals={"A1": prop("A1", "A2"), "A3": prop("A3", "A4")}, picks={"A2": "proposer:A1"})
    e, plans = setup(sp)
    run_formation(e, plans)
    assert len(last(e, "proposals")[0]["proposals"]) == 2
    assert set(last(e, "selections")[0]["choices"]) == {"A1", "A2", "A3", "A4"}
