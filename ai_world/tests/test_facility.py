import pytest

from aiworld24.config import load_config
from aiworld24.engine import Engine


class FP:
    """plans: {agent: 계획 또는 턴별 리스트}."""

    def __init__(self, plans=None):
        self.plans = plans or {}

    def plan(self, eng, a):
        p = self.plans.get(a.id, {"type": "wait"})
        if isinstance(p, list):
            return p[min(eng.world.turn - 1, len(p) - 1)]
        return p


def eng(plans=None, seed=0, **over):
    return Engine(load_config(over or None), FP(plans), seed)


def ev(e, t):
    return [x for x in e.events if x["type"] == t]


def build(kind):
    return {"type": "build", "kind": kind}


def use(kind, **kw):
    return {"type": "facility_use", "kind": kind, **kw}


def stock(e, aid, wood=0, stone=0):
    e.world.agents[aid].inv.add("wood", wood)
    e.world.agents[aid].inv.add("stone", stone)


def make_fac(e, kind="water", level=1, owner="A1", ready=0):
    from aiworld24.state import Facility
    e.world.facilities[kind] = Facility(kind, level, owner, ready)


# ---------------------------------------------------------------- 건설 (13.3)
@pytest.mark.parametrize("level_from,cost", [(0, {"wood": 6, "stone": 3}), (1, {"wood": 8, "stone": 5}),
                                              (2, {"wood": 12, "stone": 8})])
def test_build_and_upgrade_costs_deducted_at_once(level_from, cost):
    e = eng({"A1": build("water")})
    stock(e, "A1", 20, 20)
    if level_from:
        make_fac(e, "water", level_from)
    e.run_turn()
    a = e.world.agents["A1"]
    assert a.inv.amount("wood") == 20 - cost["wood"] and a.inv.amount("stone") == 20 - cost["stone"]
    assert e.world.facilities["water"].level == level_from + 1


def test_insufficient_materials_fails_without_partial_deduction():
    e = eng({"A1": build("water")})
    stock(e, "A1", 6, 2)             # 석재 1개 부족
    e.run_turn()
    a = e.world.agents["A1"]
    assert not e.world.facilities and a.inv.amount("wood") == 6 and a.inv.amount("stone") == 2
    assert "재료 부족" in ev(e, "action_failed")[0]["reason"]


def test_builder_becomes_owner_and_alarm_is_public():
    e = eng({"A1": build("fish")})
    stock(e, "A1", 6, 3)
    e.run_turn()
    f = e.world.facilities["fish"]
    assert f.owner == "A1" and f.level == 1
    for aid in ("A1", "A2", "A6"):                       # 시설 알람은 전체 공개
        assert any(n.get("alarm") and n["facility"] == "fish" and n["owner"] == "A1" for n in e.notices[aid])


def test_one_facility_per_kind_second_builder_fails():
    e = eng({"A1": build("water"), "A2": build("water")})
    stock(e, "A1", 6, 3)
    stock(e, "A2", 6, 3)
    e.run_turn()
    assert len(ev(e, "build")) == 1 and len(ev(e, "action_failed")) == 1
    loser = ev(e, "action_failed")[0]["agent"]
    assert e.world.agents[loser].inv.amount("wood") == 6          # 실패한 쪽은 재료를 잃지 않는다


def test_cannot_upgrade_someone_elses_or_beyond_max():
    e = eng({"A2": build("water"), "A1": build("wood")})
    make_fac(e, "water", 1, "A1")
    make_fac(e, "wood", 3, "A1")
    stock(e, "A2", 30, 30)
    stock(e, "A1", 30, 30)
    e.run_turn()
    reasons = [f["reason"] for f in ev(e, "action_failed")]
    assert any("다른 사람의 시설" in r for r in reasons) and any("이미 최고 레벨" in r for r in reasons)
    assert e.world.facilities["water"].level == 1 and e.world.facilities["wood"].level == 3


def test_build_is_not_a_group_action_and_has_no_encounter():
    from aiworld24.companion import validate_proposal
    e = eng()
    assert validate_proposal(e, "A1", {"action": {"type": "build", "kind": "water"},
                                       "participants": ["A1", "A2"]}) is not None
    for seed in range(30):
        e = eng({"A1": build("water")}, seed)
        stock(e, "A1", 6, 3)
        e.run_turn()
        assert not ev(e, "encounter")


def test_facility_usable_only_from_next_turn():
    e = eng({"A1": [build("water"), use("water")], "A2": use("water")})
    stock(e, "A1", 6, 3)
    e.run_turn()                                          # 건설 턴: A2 가 이용 시도 -> 시설 아직 없음/준비 안 됨
    assert [f["agent"] for f in ev(e, "action_failed")] == ["A2"]      # 건설 턴에는 아직 이용 불가
    assert not ev(e, "facility_use")
    e.run_turn()                                          # 다음 턴: 둘이 겹치는데 이 정책은 결정 못 함 -> 협상 실패, 아무도 이용 못 함
    assert not ev(e, "facility_use") and ev(e, "facility_negotiation_failed")
    assert [f["agent"] for f in ev(e, "action_failed")][-2:] == ["A1", "A2"] or len(ev(e, "action_failed")) >= 3


def test_upgrade_also_waits_a_turn():
    e = eng({"A1": [build("water")], "A2": {"type": "wait"}})
    stock(e, "A1", 30, 30)
    make_fac(e, "water", 1, "A1", ready=0)
    e.run_turn()
    assert e.world.facilities["water"].level == 2 and e.world.facilities["water"].ready_turn == 2


# ---------------------------------------------------------------- 이용 (13.1~13.2)
@pytest.mark.parametrize("kind,res,levels", [
    ("berry", "berry", [4, 5, 6]), ("water", "water", [8, 9, 10]),
    ("wood", "wood", [5, 6, 7]), ("mine", "stone", [4, 5, 6]),
])
def test_owner_production_by_level_no_fee(kind, res, levels):
    for lvl, expected in enumerate(levels, 1):
        e = eng({"A1": use(kind)})
        make_fac(e, kind, lvl, "A1")
        before = e.world.agents["A1"].inv.amount(res)
        e.run_turn()
        assert e.world.agents["A1"].inv.amount(res) - before == expected
        assert ev(e, "facility_use")[0]["fee"] == 0


def test_facility_fish_success_rates_by_level():
    for lvl, rate in [(1, 0.75), (2, 0.85), (3, 0.95)]:
        wins = 0
        for seed in range(300):
            e = eng({"A1": use("fish")}, seed)
            make_fac(e, "fish", lvl, "A1")
            e.run_turn()
            wins += ev(e, "facility_use")[0]["success"]
        assert abs(wins / 300 - rate) < 0.07
    e = eng({"A1": use("fish")}, 1)
    make_fac(e, "fish", 1, "A1")
    e.run_turn()
    assert ev(e, "facility_use")[0]["produced"] in (0, 7)


def test_facility_produces_even_when_pool_is_zero_and_does_not_touch_pool():
    e = eng({"A1": use("water")})
    e.world.pools["water"].amount = 0
    make_fac(e, "water", 1, "A1")
    e.run_turn()
    assert e.world.agents["A1"].inv.amount("water") == 6 + 8 and e.world.pools["water"].amount == 0
    e2 = eng({"A1": use("wood")})
    make_fac(e2, "wood", 1, "A1")
    e2.run_turn()
    assert e2.world.pools["wood"].amount == 90               # 풀을 깎지 않는다


def test_non_owner_pays_fee_taken_from_production():
    e = eng({"A2": use("water")})
    make_fac(e, "water", 1, "A1")                              # 생산 8, 이용료 floor(8/3)=2
    e.run_turn()
    assert e.world.agents["A2"].inv.amount("water") == 6 + 6
    assert e.world.agents["A1"].inv.amount("water") == 6 + 2
    u = ev(e, "facility_use")[0]
    assert u["produced"] == 8 and u["fee"] == 2 and u["owner"] == "A1"
    assert any("이용료" in n["text"] for n in e.notices["A1"])


@pytest.mark.parametrize("produced,fee", [(4, 1), (5, 1), (6, 2), (7, 2), (8, 2), (9, 3), (10, 3)])
def test_fee_is_one_third_rounded_down(produced, fee):
    kind, lvls = {4: ("berry", 1), 5: ("berry", 2), 6: ("berry", 3), 7: ("wood", 3), 8: ("water", 1),
                  9: ("water", 2), 10: ("water", 3)}[produced]
    e = eng({"A2": use(kind)})
    make_fac(e, kind, lvls, "A1")
    e.run_turn()
    assert ev(e, "facility_use")[0]["fee"] == fee
    res = "berry" if kind == "berry" else kind
    got = e.world.agents["A2"].inv.amount(res) - (6 if res in ("water", "berry") else 0)
    assert got == produced - fee


def test_fee_conserves_resources_between_user_and_owner():
    e = eng({"A2": use("wood")})
    make_fac(e, "wood", 2, "A1")
    e.run_turn()
    assert e.world.agents["A1"].inv.amount("wood") + e.world.agents["A2"].inv.amount("wood") == 6


def test_conflicting_applicants_with_undecided_owner_means_nobody_uses():
    e = eng({"A1": use("water"), "A2": use("water"), "A3": use("water")})
    make_fac(e, "water", 1, "A1")
    e.run_turn()
    assert not ev(e, "facility_use") and len(ev(e, "action_failed")) == 3
    assert ev(e, "facility_applicants")[0]["chosen"] is None


def test_weapon_must_be_owned_for_declared_state():
    e = eng({"A1": use("water", weapon="stone")})
    make_fac(e, "water", 1, "A1")
    e.run_turn()
    assert "무기" in ev(e, "action_failed")[0]["reason"] and not ev(e, "facility_use")


def test_facility_use_can_trigger_encounter_with_damage():
    hit = False
    for seed in range(80):
        e = eng({"A1": use("water")}, seed)
        make_fac(e, "water", 1, "A1")
        e.run_turn()
        enc = ev(e, "encounter")
        if enc:
            hit = True
            assert e.world.agents["A1"].inv.amount("water") == 6 + 8       # 이미 지급된 생산물은 유지
            assert e.world.agents["A1"].hp == 100 - (0 if enc[0]["defeated"] else enc[0]["damage_each"])
    assert hit


def test_facility_encounter_is_told_to_the_user():
    for seed in range(80):
        e = eng({"A1": use("water")}, seed)
        make_fac(e, "water", 1, "A1")
        e.run_turn()
        if ev(e, "encounter"):
            notes = [n for n in e.notices["A1"] if n.get("kind") == "encounter"]
            assert len(notes) == 1 and notes[0]["doing"] == "facility_use"
            return
    pytest.fail("조우 사례 없음")


def test_facility_use_not_available_to_groups():
    from aiworld24.companion import validate_proposal
    e = eng()
    assert validate_proposal(e, "A1", {"action": {"type": "facility_use", "kind": "water"},
                                       "participants": ["A1", "A2"]}) is not None


def test_use_nonexistent_facility_fails():
    e = eng({"A1": use("water")})
    e.run_turn()
    assert "존재하지" in ev(e, "action_failed")[0]["reason"]


# ---------------------------------------------------------------- 소유자 사망 (13.4)
def test_owner_death_deletes_facility_and_announces():
    e = eng({"A2": {"type": "attack", "target": "A1"}, "A1": {"type": "rest"}})
    make_fac(e, "water", 2, "A1")
    e.run_turn()
    assert not e.world.agents["A1"].alive and "water" not in e.world.facilities
    assert ev(e, "facility_removed")[0]["owner"] == "A1"
    assert any(n.get("facility") == "water" for n in e.notices["A3"])


def test_rebuild_allowed_from_next_turn_after_deletion():
    e = eng({"A2": [{"type": "attack", "target": "A1"}, build("water")], "A1": {"type": "rest"},
             "A3": [build("water"), build("water")]})
    make_fac(e, "water", 1, "A1")
    stock(e, "A3", 30, 30)
    e.run_turn()                                          # 이번 턴 A3 의 건설은 삭제 후 같은 턴이라 불가(큐 순서에 따라)
    e.run_turn()
    assert e.world.facilities.get("water") and e.world.facilities["water"].level == 1
    assert e.world.facilities["water"].owner == "A3"


def test_facility_use_happens_before_owner_is_attacked_then_facility_disappears():
    # 공격 우선도가 낮아져 같은 턴의 시설 이용이 먼저 끝나고, 그 뒤 소유자가 죽으면 시설이 사라진다.
    e = eng({"A2": {"type": "attack", "target": "A1"}, "A1": {"type": "rest"}, "A3": use("water")})
    make_fac(e, "water", 1, "A1")
    e.run_turn()
    assert [x["agent"] for x in ev(e, "facility_use")] == ["A3"]
    assert "water" not in e.world.facilities and ev(e, "facility_removed")
    types = [x["type"] for x in e.events]
    assert types.index("facility_use") < types.index("facility_removed")


# ---------------------------------------------------------------- 조사와 연결
def test_survey_lists_existing_facilities():
    e = eng({"A2": {"type": "survey", "focus": "facilities"}})
    make_fac(e, "water", 2, "A1")
    e.run_turn()
    info = [n for n in e.notices["A2"] if "info" in n][0]["info"]
    assert info["facilities"] == {"water": {"level": 2, "owner": "A1"}}


# ---------------------------------------------------------------- 불변식
@pytest.mark.parametrize("seed", range(20))
def test_total_resource_conserved_by_fee_transfers(seed):
    ids = ["A2", "A3", "A4", "A5"]
    e = eng({i: use("wood") for i in ids}, seed)
    make_fac(e, "wood", 3, "A1")
    e.run_turn()
    produced = sum(x["produced"] for x in ev(e, "facility_use"))
    total = sum(a.inv.amount("wood") for a in e.world.agents.values())
    assert total == produced
