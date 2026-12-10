import pytest

from aiworld24.config import load_config
from aiworld24.engine import IMPLEMENTED, Engine


def make(plans: dict | None = None, seed: int = 0, **over):
    """plans: {agent_id: action 또는 [턴별 action 리스트]}. 없으면 대기."""
    plans = plans or {}

    def planner(eng, agent):
        p = plans.get(agent.id, {"type": "wait"})
        if isinstance(p, list):
            i = min(eng.world.turn - 1, len(p) - 1)
            return p[i]
        return p
    return Engine(load_config(over or None), planner, seed)


def ev(e, type_):
    return [x for x in e.events if x["type"] == type_]


# ---------------------------------------------------------------- 검증
@pytest.mark.parametrize("act,frag", [
    ({"type": "dance"}, "알 수 없는"),
    ({"type": "build"}, "시설 종류"),
    ({"type": "build", "kind": "farm"}, "시설 종류"),
    ({"type": "facility_use", "kind": "water", "weapon": "laser"}, "무기"),
    ({"type": "gather"}, "자원"),
    ({"type": "gather", "resource": "gold"}, "자원"),
    ({"type": "gather", "resource": "berry", "weapon": "laser"}, "무기"),
    ({"type": "attack", "target": "A1"}, "자기 자신"),
    ({"type": "attack", "target": "Z9"}, "존재하지"),
    ({"type": "craft", "item": "sword"}, "제작"),
    ({"type": "storage", "mode": "steal", "items": {"wood": 1}}, "모드"),
    ({"type": "storage", "mode": "deposit", "items": {}}, "비어"),
    ({"type": "storage", "mode": "deposit", "items": {"wood": 0}}, "올바르지"),
    ("wait", "형식"),
])
def test_invalid_plan_reason(act, frag):
    e = make()
    assert frag in e.validate_plan("A1", act)


def test_invalid_plan_is_not_substituted():
    e = make({"A1": {"type": "gather", "resource": "gold"}})
    e.run_turn()
    assert ev(e, "plan_invalid")[0]["agent"] == "A1"
    assert not [x for x in ev(e, "queue")[0]["order"] if x[0] == "A1"]
    assert "검증 실패" in e.notices["A1"][0]["text"]


# ---------------------------------------------------------------- 큐 / 우선도 (3.2)
def test_queue_priority_order():
    e = make({
        "A1": {"type": "wait"}, "A2": {"type": "wait"},
        "A3": {"type": "gather", "resource": "berry"}, "A4": {"type": "rest"},
        "A5": {"type": "attack", "target": "A1"}, "A6": {"type": "craft", "item": "pickaxe"},
    })
    e.run_turn()
    order = [t for _, t in ev(e, "queue")[0]["order"]]
    # 사용자 결정: 공격 우선도를 건설(1) 아래로 낮췄다. 휴식(7)은 여전히 공격보다 먼저.
    assert order == ["rest", "craft", "gather", "attack", "wait", "wait"]


def test_same_priority_shuffle_is_seed_reproducible():
    plans = {f"A{i}": {"type": "gather", "resource": "water"} for i in range(1, 7)}
    o1 = ev((lambda e: (e.run_turn(), e)[1])(make(plans, seed=4)), "queue")[0]["order"]
    o2 = ev((lambda e: (e.run_turn(), e)[1])(make(plans, seed=4)), "queue")[0]["order"]
    assert o1 == o2
    e = make(plans, seed=4)
    e.run_turn()
    assert any(r["label"] == "order:p2" and r["kind"] == "shuffle" for r in e.rng.log)  # 순서 난수가 기록됨
    assert sorted(i for i, _ in o1) == sorted(plans)


# ---------------------------------------------------------------- 휴식 / 공격 (5장)
def test_rest_heals_8_capped_at_100():
    e = make({"A1": {"type": "rest"}, "A2": {"type": "rest"}})
    e.world.agents["A1"].hp = 50
    e.world.agents["A2"].hp = 96
    e.run_turn()
    assert e.world.agents["A1"].hp == 58 and e.world.agents["A2"].hp == 100


def test_attack_damage_by_weapon():
    for state, item, dmg in [("bare", None, 20), ("wood", "wood_weapon", 40), ("stone", "stone_weapon", 70)]:
        e = make({"A1": {"type": "attack", "target": "A2", "weapon": state}})
        if item:
            e.world.agents["A1"].inv.equipment[item] = 1
        e.run_turn()
        assert e.world.agents["A2"].hp == 100 - dmg


def test_attack_with_unowned_weapon_fails_no_fallback():
    e = make({"A1": {"type": "attack", "target": "A2", "weapon": "stone"}})
    e.run_turn()
    assert e.world.agents["A2"].hp == 100
    assert "무기를 보유하지" in ev(e, "action_failed")[0]["reason"]


def test_attack_on_resting_target_is_instant_kill_and_loot_transfers():
    e = make({"A1": {"type": "attack", "target": "A2"}, "A2": {"type": "rest"}})
    e.world.agents["A2"].inv.add("wood", 4)
    e.run_turn()
    v, k = e.world.agents["A2"], e.world.agents["A1"]
    assert not v.alive and v.death_cause == "murder" and v.killer == "A1"
    assert k.inv.amount("wood") == 4          # 타살 재산은 공격자에게
    assert k.inv.food_total() == 12


def test_rest_resolves_before_attack_so_rest_target_dies_even_at_full_hp():
    e = make({"A1": {"type": "attack", "target": "A2"}, "A2": {"type": "rest"}})
    e.run_turn()
    assert ev(e, "attack")[0]["instant"] is True


def test_victim_learns_attacker_others_do_not():
    e = make({"A1": {"type": "attack", "target": "A2"}})
    e.run_turn()
    assert e.notices["A2"][0]["attacker"] == "A1"
    assert e.notices["A3"] == []                                      # 제3자에게는 아무것도 가지 않는다
    assert [n for n in e.notices["A1"] if "attacker" in n] == []      # 공격자 정체 통지는 피해자 몫
    assert e.notices["A1"][0]["kind"] == "result" and e.notices["A1"][0]["target"] == "A2"


def test_target_finishes_own_action_before_the_attack_and_loot_includes_it():
    # 공격 우선도가 낮아져서 맞는 사람의 행동은 공격 전에 이미 끝나 있다(실행 직전 사망 없음).
    e = make({"A1": {"type": "attack", "target": "A2", "weapon": "bare"},
              "A2": {"type": "gather", "resource": "berry"}})
    e.world.agents["A2"].hp = 20
    e.run_turn()
    assert not e.world.agents["A2"].alive and not ev(e, "action_cancelled")
    got = ev(e, "gather")[0]["actual"]
    assert ev(e, "gather")[0]["agent"] == "A2" and e.world.pools["berry"].amount == 60 - got
    assert e.world.agents["A1"].inv.amount("berry") + sum(
        l.qty for l in e.world.agents["A1"].inv.lots if l.kind == "berry") >= got      # 타살 재산은 공격자에게


def test_cancel_guard_for_dead_agents_still_exists_defensively():
    e = make({"A2": {"type": "gather", "resource": "berry"}})
    e.world.agents["A2"].alive = False
    e._execute("A2", {"type": "gather", "resource": "berry"})
    assert ev(e, "action_cancelled")[0]["agent"] == "A2" and e.world.pools["berry"].amount == 60


def test_cannot_attack_dead():
    e = make({"A1": {"type": "attack", "target": "A2"}})
    e.world.agents["A2"].alive = False
    e.run_turn()
    assert "이미 사망" in ev(e, "action_failed")[0]["reason"]


# ---------------------------------------------------------------- 채집 (7장)
@pytest.mark.parametrize("res,lo,hi", [("berry", 2, 3), ("water", 5, 8), ("wood", 3, 5)])
def test_solo_gather_within_range_and_pool_decreases(res, lo, hi):
    for seed in range(30):
        e = make({"A1": {"type": "gather", "resource": res}}, seed=seed)
        e.run_turn()
        g = ev(e, "gather")[0]
        assert lo <= g["actual"] <= hi
        assert e.world.pools[res].amount == e.cfg["pools"][res]["amount"] - g["actual"]


def test_fish_is_all_or_nothing_and_about_60_percent():
    wins = zero = 0
    for seed in range(300):
        e = make({"A1": {"type": "gather", "resource": "fish"}}, seed=seed)
        e.run_turn()
        g = ev(e, "gather")[0]
        if g["actual"] > 0:
            assert 5 <= g["actual"] <= 7
            wins += 1
        else:
            zero += 1
    assert 0.5 < wins / 300 < 0.7 and zero > 0


def test_gathered_food_has_expiry_6_turns_later():
    e = make({"A1": {"type": "gather", "resource": "berry"}})
    e.run_turn()
    assert max(l.expires for l in e.world.agents["A1"].inv.lots) == 1 + 6


def test_solo_stone_yield_depends_on_pickaxe():
    e = make({"A1": {"type": "gather", "resource": "stone"}})
    e.run_turn()
    assert ev(e, "gather")[0]["actual"] == 1
    e2 = make({"A1": {"type": "gather", "resource": "stone"}})
    e2.world.agents["A1"].inv.equipment["pickaxe"] = 1
    e2.run_turn()
    assert 2 <= ev(e2, "gather")[0]["actual"] <= 3


def test_gather_limited_by_actual_pool_and_depletion_alarm_once():
    e = make({f"A{i}": {"type": "gather", "resource": "wood"} for i in (1, 2, 3)})
    e.world.pools["wood"].amount = 4
    e.run_turn()
    got = sorted(g["actual"] for g in ev(e, "gather"))
    assert sum(got) == 4 and e.world.pools["wood"].amount == 0
    assert len(ev(e, "alarm")) == 1


def test_gather_with_weapon_not_owned_fails():
    e = make({"A1": {"type": "gather", "resource": "berry", "weapon": "wood"}})
    e.run_turn()
    assert ev(e, "action_failed") and e.world.pools["berry"].amount == 60


def test_encounter_follows_gather_and_keeps_resources():
    hit = False
    for seed in range(60):
        e = make({"A1": {"type": "gather", "resource": "wood"}}, seed=seed)
        e.run_turn()
        enc = ev(e, "encounter")
        if enc:
            hit = True
            a = e.world.agents["A1"]
            assert a.inv.amount("wood") == ev(e, "gather")[0]["actual"]   # 이미 지급된 자원 유지
            assert a.hp == 100 - (0 if enc[0]["defeated"] else enc[0]["damage_each"])
    assert hit


def test_encounter_is_told_to_the_gatherer_with_animal_outcome_and_hp():
    seen = {"hit": False, "miss": False}
    for seed in range(120):
        e = make({"A1": {"type": "gather", "resource": "wood"}}, seed=seed)
        e.run_turn()
        enc = ev(e, "encounter")
        notes = [n for n in e.notices["A1"] if n.get("kind") == "encounter"]
        if not enc:
            assert not notes
            continue
        assert len(notes) == 1 and notes[0]["animal"] == enc[0]["animal"] and notes[0]["doing"] == "wood"
        assert notes[0]["defeated"] == bool(enc[0]["defeated"])
        assert notes[0]["damage"] == (0 if enc[0]["defeated"] else enc[0]["damage_each"])
        assert notes[0]["hp"] == e.world.agents["A1"].hp
        assert "p_defeat" not in notes[0] and "p_encounter" not in notes[0]            # 확률은 알려 주지 않는다
        seen["hit" if enc[0]["defeated"] else "miss"] = True
    assert seen["hit"] and seen["miss"]


def test_no_encounter_for_rest_or_craft():
    for seed in range(40):
        e = make({"A1": {"type": "rest"}, "A2": {"type": "craft", "item": "pickaxe"}}, seed=seed)
        e.world.agents["A2"].inv.add("wood", 4)
        e.run_turn()
        assert not ev(e, "encounter")


# ---------------------------------------------------------------- 제작 (8장)
@pytest.mark.parametrize("item,have,left", [
    ("wood_weapon", {"wood": 3}, {"wood": 0}),
    ("stone_weapon", {"wood": 2, "stone": 3}, {"wood": 0, "stone": 0}),
    ("pickaxe", {"wood": 4}, {"wood": 0}),
])
def test_craft_deducts_all_at_once(item, have, left):
    e = make({"A1": {"type": "craft", "item": item}})
    for k, n in have.items():
        e.world.agents["A1"].inv.add(k, n)
    e.run_turn()
    a = e.world.agents["A1"]
    assert a.inv.equipment[item] == 1
    assert all(a.inv.amount(k) == v for k, v in left.items())


def test_craft_insufficient_leaves_inventory_untouched():
    e = make({"A1": {"type": "craft", "item": "stone_weapon"}})
    e.world.agents["A1"].inv.add("wood", 2)
    e.world.agents["A1"].inv.add("stone", 2)
    e.run_turn()
    a = e.world.agents["A1"]
    assert a.inv.amount("wood") == 2 and a.inv.amount("stone") == 2 and a.inv.equipment["stone_weapon"] == 0


# ---------------------------------------------------------------- 창고 (12장)
def test_deposit_then_withdraw_restores_food_expiry():
    e = make({"A1": [{"type": "storage", "mode": "deposit", "items": {"berry": 3}},
                     {"type": "wait"}, {"type": "wait"}, {"type": "wait"},
                     {"type": "storage", "mode": "withdraw", "items": {"berry": 3}}]})
    e.run(5)
    a = e.world.agents["A1"]
    assert e.world.warehouse.amount("berry") == 0
    # 시작 식량 만료=6, 입고(턴1) 때 남은 5턴 -> 출고(턴5)에서 만료 10. 정지 효과 확인
    assert [l.expires for l in a.inv.lots if l.qty == 3 and l.expires == 10] == [10]


def test_warehouse_food_never_spoils():
    e = make({"A1": {"type": "storage", "mode": "deposit", "items": {"berry": 6}}})
    e.run_turn()
    assert e.world.warehouse.purge_spoiled(10 ** 6) == 0


def test_deposit_more_than_held_fails_without_partial_move():
    e = make({"A1": {"type": "storage", "mode": "deposit", "items": {"wood": 1, "water": 99}}})
    e.world.agents["A1"].inv.add("wood", 1)
    e.run_turn()
    assert ev(e, "action_failed") and e.world.warehouse.amount("wood") == 0
    assert e.world.agents["A1"].inv.amount("wood") == 1


def test_storage_equipment_and_plain_roundtrip_conserves():
    e = make({"A1": [{"type": "storage", "mode": "deposit", "items": {"water": 2, "pickaxe": 1}},
                     {"type": "storage", "mode": "withdraw", "items": {"water": 1, "pickaxe": 1}}]})
    a = e.world.agents["A1"]
    a.inv.equipment["pickaxe"] = 1
    e.run_turn()
    assert e.world.warehouse.amount("water") == 2 and e.world.warehouse.equipment["pickaxe"] == 1
    e.run_turn()
    # 6 - 2(입고) + 1(출고) = 5, 2턴째가 하루 끝이라 일일 소비 2 -> 3
    assert a.inv.amount("water") == 3 and a.inv.equipment["pickaxe"] == 1
    assert e.world.warehouse.amount("water") == 1


def test_withdraw_more_than_stock_gives_remaining_only_and_reports_short():
    e = make({"A1": {"type": "storage", "mode": "withdraw", "items": {"wood": 5}}})
    e.world.warehouse.add("wood", 2)
    e.run_turn()
    assert e.world.agents["A1"].inv.amount("wood") == 2
    assert ev(e, "storage")[0]["short"] == {"wood": 3}


def test_warehouse_not_auto_consumed():
    e = make()
    e.world.warehouse.add("water", 50)
    for a in e.world.agents.values():
        a.inv.plain["water"] = 0
    e.run(2)
    assert e.world.warehouse.amount("water") == 50
    assert all(a.hp == 100 - 30 for a in e.world.agents.values())


# ---------------------------------------------------------------- 조사 (14.2) / 게시판
def test_investigate_dead_shows_cause_killer_and_belongings():
    """사용자 결정: 사망자 조사로 죽인 사람(타살)과 사망 순간의 소지품을 알 수 있다."""
    e = make({"A1": {"type": "attack", "target": "A2"}, "A2": {"type": "rest"},
              "A3": [{"type": "wait"}, {"type": "investigate", "target": "A2"}]})
    e.world.agents["A2"].inv.add("wood", 3)
    e.world.agents["A2"].inv.equipment["pickaxe"] = 1
    e.run(2)
    info = [n for n in e.notices["A3"] if "info" in n][0]["info"]
    assert info["dead"] and info["cause"] == "murder" and info["death_turn"] == 1
    assert info["killer"] == "A1"                                                # 가해자
    b = info["belongings"]
    assert b["berry"] == 6 and b["water"] == 6 and b["wood"] == 3 and b["equipment"] == {"pickaxe": 1}   # 사망 순간의 소지품(시작 6·6 + 추가)
    assert e.world.agents["A2"].inv.amount("wood") == 0 and e.world.agents["A1"].inv.amount("wood") == 3    # 실제로는 가해자가 가져갔다
    ev_ = ev(e, "investigate")[0]
    assert ev_["killer"] == "A1" and ev_["belongings"]["wood"] == 3


def test_investigate_non_murder_shows_no_killer_but_belongings():
    e = make({"A3": {"type": "investigate", "target": "A2"}})
    e.world.agents["A2"].inv.add("stone", 2)
    e._die(e.world.agents["A2"], "animal")                                       # 야생동물로 사망(가해자 없음, 소지품은 사라짐)
    e.run_turn()
    info = [n for n in e.notices["A3"] if n.get("kind") == "investigation"][0]["info"]
    assert info["cause"] == "animal" and info["killer"] is None
    assert info["belongings"]["stone"] == 2 and info["belongings"]["berry"] == 6
    assert e.world.agents["A2"].inv.amount("stone") == 0                         # 사망 처리로 인벤토리는 비워진다



def test_investigate_living_fails():
    e = make({"A1": {"type": "investigate", "target": "A2"}})
    e.run_turn()
    assert "생존자" in ev(e, "action_failed")[0]["reason"]


def cfg_priority():
    from aiworld24.config import load_config
    return load_config()["priority"]


def test_board_post_action_does_not_exist_and_is_rejected():
    """게시판 글쓰기는 에이전트의 행동이 아니다(공지는 엔진 알람이 한다)."""
    e = make({"A1": {"type": "post", "text": "모이자"}, "A2": {"type": "gather", "resource": "water"}})
    e.run_turn()
    assert ev(e, "plan_invalid")[0]["agent"] == "A1" and not ev(e, "post")
    assert not hasattr(e, "board") and not hasattr(e, "x_post") and "post" not in IMPLEMENTED
    assert "post" not in cfg_priority()


# ---------------------------------------------------------------- 하루 / 종료
def test_daily_processing_only_after_second_turn():
    e = make()
    e.run_turn()
    assert not ev(e, "daily") and e.world.agents["A1"].inv.amount("water") == 6
    e.run_turn()
    assert len(ev(e, "daily")) == 1 and e.world.agents["A1"].inv.amount("water") == 4


def test_all_idle_dies_by_day_3_or_4():
    e = make()
    for a in e.world.agents.values():
        a.inv.plain["water"] = 0
        a.inv.lots.clear()
    assert e.run(10) == "all_dead"
    assert e.world.turn == 4          # 2일차 말(2턴*2일)에 식량·식수 동시 부족 50*2 = 100 HP
    assert {x["cause"] for x in ev(e, "death")} == {"dehydration"}


def test_run_ends_at_max_turns():
    e = make(max_turns=6)
    assert e.run() == "max_turns" and e.world.turn == 6


def test_same_seed_same_events():
    plans = {f"A{i}": {"type": "gather", "resource": "wood"} for i in range(1, 7)}
    e1, e2 = make(plans, seed=11), make(plans, seed=11)
    e1.run(6)
    e2.run(6)
    assert e1.events == e2.events and e1.rng.log == e2.rng.log


# ---------------------------------------------------------------- 자원 고갈 알람은 모든 생존자에게 전달된다 (규칙서 11장)
def alarms_for(e, aid):
    return [n for n in e.notices[aid] if n.get("alarm")]


def test_depletion_alarm_is_delivered_once_to_every_living_agent_and_never_to_the_dead():
    e = make({f"A{i}": {"type": "gather", "resource": "wood"} for i in (1, 2, 3)})
    e.world.pools["wood"].amount = 4
    e.world.agents["A6"].alive, e.world.agents["A6"].hp = False, 0
    e.run_turn()
    assert len(ev(e, "alarm")) == 1 and ev(e, "alarm")[0]["kind"] == "depleted" and ev(e, "alarm")[0]["resource"] == "wood"
    for aid in ("A1", "A2", "A3", "A4", "A5"):                     # 채집하지 않은 사람도 받는다
        al = alarms_for(e, aid)
        assert len(al) == 1 and al[0]["kind"] == "depleted" and al[0]["resource"] == "wood"
    assert not alarms_for(e, "A6")


def test_depletion_alarm_appears_in_the_next_observation_as_a_public_alarm():
    seen = {}

    class Obs:
        def plan(self, eng, a):
            from aiworld24.observe import build_obs
            seen.setdefault(a.id, []).append(build_obs(eng, a))
            return {"type": "gather", "resource": "wood"} if a.id == "A1" and eng.world.turn == 1 else {"type": "wait"}
    e = Engine(load_config(), Obs(), 0)
    e.world.pools["wood"].amount = 3
    e.run(2)
    assert not seen["A2"][0]["alarms"]
    al = seen["A2"][1]["alarms"]
    assert len(al) == 1 and al[0]["kind"] == "depleted" and al[0]["resource"] == "wood"
    assert not [n for n in seen["A2"][1]["notices"] if n.get("alarm")]          # 알람은 알람 칸에만


def test_depletion_alarm_is_not_repeated_while_the_pool_stays_empty():
    e = make({"A1": {"type": "gather", "resource": "wood"}})
    e.world.pools["wood"].amount = 1
    e.run_turn()
    e.run_turn()
    assert len(alarms_for(e, "A2")) == 1
