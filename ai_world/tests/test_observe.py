from aiworld24.config import load_config
from aiworld24.engine import Engine
from aiworld24.observe import available_actions, build_obs


class OP:
    """관측을 기록하는 대본형 정책."""

    def __init__(self, plans=None):
        self.plans = plans or {}
        self.seen = {}

    def plan(self, eng, a):
        self.seen.setdefault(a.id, []).append(build_obs(eng, a))
        p = self.plans.get(a.id, {"type": "wait"})
        if isinstance(p, list):
            return p[min(eng.world.turn - 1, len(p) - 1)]
        return p


def eng(plans=None, **over):
    pol = OP(plans)
    return Engine(load_config(over or None), pol, 0), pol


def test_obs_shows_own_state_and_only_public_facts_about_others():
    e, pol = eng()
    e.run_turn()
    o = pol.seen["A1"][0]
    assert o["you"]["hp"] == 100 and o["you"]["food"] == 6 and o["you"]["water"] == 6
    assert o["turn"] == 1 and o["day"] == 1 and o["turn_of_day"] == 1 and o["max_turns"] == 60
    assert all(set(x) == {"id", "name", "alive"} for x in o["others"])      # 타인 HP·인벤토리 비공개
    assert "pools" not in o and "queue" not in o and "events" not in o      # 자연 자원 잔량·실행 순서 비공개
    assert "board" not in o and o["alarms"] == []        # 게시판은 없다. 공지는 시스템 알람만


def test_dead_status_is_public_but_not_the_cause():
    e, pol = eng({"A2": {"type": "attack", "target": "A1"}, "A1": {"type": "rest"}})
    e.run(2)
    o = pol.seen["A3"][1]
    assert {"id": "A1", "name": "가온", "alive": False} in o["others"]
    assert "cause" not in str(o["others"])


def test_no_board_in_observation_and_post_is_not_an_available_action():
    e, pol = eng({"A1": [{"type": "wait"}, {"type": "wait"}]})
    e.run(2)
    for o in pol.seen["A2"]:
        assert "board" not in o and "post" not in o["actions"]


def test_warehouse_stock_is_the_end_of_turn_public_snapshot():
    e, pol = eng({"A1": {"type": "storage", "mode": "deposit", "items": {"water": 2}}})
    e.run(2)
    assert pol.seen["A2"][0]["warehouse"]["water"] == 0
    assert pol.seen["A2"][1]["warehouse"]["water"] == 2


def test_facility_alarm_is_public_and_delivered_once():
    e, pol = eng({"A1": {"type": "build", "kind": "water"}})
    e.world.agents["A1"].inv.add("wood", 6)
    e.world.agents["A1"].inv.add("stone", 3)
    e.run(3)
    for aid in ("A1", "A4"):
        a2 = pol.seen[aid][1]["alarms"]
        assert len(a2) == 1 and a2[0]["facility"] == "water" and a2[0]["owner"] == "A1"
        assert pol.seen[aid][2]["alarms"] == []                  # 커서가 넘어가 다시 주지 않는다
    assert pol.seen["A4"][2]["facilities"] == {"water": {"level": 1, "owner": "A1"}}


def test_private_notices_only_reach_the_person_concerned():
    e, pol = eng({"A1": {"type": "attack", "target": "A2"}})
    e.run(2)
    assert any(n.get("attacker") == "A1" for n in pol.seen["A2"][1]["notices"])
    assert not any("attacker" in n for n in pol.seen["A3"][1]["notices"])


def test_result_notice_reports_amount_and_remaining_pool_only_to_actor():
    e, pol = eng({"A1": {"type": "gather", "resource": "wood"}})
    e.run(2)
    r = [n for n in pol.seen["A1"][1]["notices"] if n.get("kind") == "result"][0]
    assert r["resource"] == "wood" and r["pool_remaining"] == 90 - r["got"]
    assert not any(n.get("kind") == "result" for n in pol.seen["A2"][1]["notices"])


def test_conversation_content_is_not_visible_to_third_parties():
    class Talky(OP):
        def talks(self, eng, a):
            return [{"target": "A2", "text": "비밀"}] if a.id == "A1" else []

        def reply(self, eng, a, ctx):
            return {"text": "비밀 이야기", "end": True}
    pol = Talky({})
    e = Engine(load_config(), pol, 0)
    e.run(2)
    assert "비밀" in str(pol.seen["A1"][1]["notices"]) and "비밀" in str(pol.seen["A2"][1]["notices"])
    assert "비밀" not in str(pol.seen["A3"][1])


def test_views_are_recorded_separately_from_truth_events():
    e, pol = eng()
    e.run(2)
    assert len(e.views) == 12 and {v["agent"] for v in e.views} == {f"A{i}" for i in range(1, 7)}
    assert all(set(v) == {"turn", "agent", "obs"} for v in e.views)


# ---------------------------------------------------------------- 가능한 행동 목록
def test_actions_gather_stone_without_pickaxe_and_weapon_states_follow_inventory():
    e, _ = eng()
    a = e.world.agents["A1"]
    acts = available_actions(e, a)
    assert "stone" in acts["gather"]["resource"] and acts["gather"]["weapon"] == ["bare"]
    a.inv.equipment["pickaxe"] = 1
    a.inv.equipment["wood_weapon"] = 1
    acts = available_actions(e, a)
    assert "stone" in acts["gather"]["resource"] and acts["gather"]["weapon"] == ["bare", "wood"]


def test_actions_craft_and_build_only_when_affordable():
    e, _ = eng()
    a = e.world.agents["A1"]
    assert "craft" not in available_actions(e, a) and "build" not in available_actions(e, a)
    a.inv.add("wood", 6)
    a.inv.add("stone", 3)
    acts = available_actions(e, a)
    assert set(acts["craft"]["item"]) == {"wood_weapon", "stone_weapon", "pickaxe"}
    assert set(acts["build"]["kind"]) == {"berry", "fish", "water", "wood", "mine"}
    assert acts["build"]["kind"]["water"] == {"to_level": 1, "cost": {"wood": 6, "stone": 3}}


def test_actions_facility_use_only_when_ready_and_upgrade_only_own():
    from aiworld24.state import Facility
    e, _ = eng()
    e.world.turn = 5
    e.world.facilities["water"] = Facility("water", 1, "A2", ready_turn=6)
    a = e.world.agents["A1"]
    assert "facility_use" not in available_actions(e, a)
    e.world.turn = 6
    assert available_actions(e, a)["facility_use"]["kind"] == ["water"]
    a.inv.add("wood", 20)
    a.inv.add("stone", 20)
    assert "water" not in available_actions(e, a)["build"]["kind"]        # 남의 시설은 업그레이드 불가
    e.world.agents["A2"].inv.add("wood", 20)
    e.world.agents["A2"].inv.add("stone", 20)
    assert available_actions(e, e.world.agents["A2"])["build"]["kind"]["water"]["to_level"] == 2


def test_actions_exclude_dead_targets_and_offer_investigate():
    e, _ = eng()
    e.world.agents["A2"].alive = False
    acts = available_actions(e, e.world.agents["A1"])
    assert "A2" not in acts["attack"]["target"] and acts["investigate"]["target"] == ["A2"]
    assert "talk" not in acts                                    # 대화는 메인 행동 목록에 없다
    obs = build_obs(e, e.world.agents["A1"])
    assert "A2" not in obs["talk"]["targets"] and obs["talk"]["max_per_turn"] == 2
    assert set(obs["talk"]["targets"]) == {"A3", "A4", "A5", "A6"}
