"""동행 통합: 제안 -> 선택 -> 분배 협상 -> 그룹 실행 -> 조우/피해 (규칙서 4장, 6장, 7장)."""
import pytest

from aiworld24.config import load_config
from aiworld24.engine import Engine


class GP:
    """대본형 정책: 개인 계획, 제안, 선택(기본: 첫 활성 제안), 분배안, 응답."""

    def __init__(self, plans=None, proposals=None, picks=None, offers=None, votes=None, weapons=None):
        self.plans = plans or {}
        self.proposals = proposals or {}
        self.picks = picks or {}
        self.offers = {k: list(v) for k, v in (offers or {}).items()}
        self.votes = votes or {}
        self.weapons = weapons or {}

    def plan(self, eng, a):
        p = self.plans.get(a.id, {"type": "wait"})
        return p

    def propose(self, eng, a):
        return self.proposals.get(a.id)

    def choose(self, eng, a, options):
        spec = self.picks.get(a.id)
        enabled = [o for o in options if not o["disabled"]]
        pid = None
        if spec is None:
            pid = enabled[0]["id"]
        else:
            for o in enabled:
                if o["proposer"] == spec:
                    pid = o["id"]
        return {"proposal": pid, "weapon": self.weapons.get(a.id, "bare")}

    def offer(self, eng, a, ctx):
        q = self.offers.get(a.id)
        if q:
            x = q.pop(0)
            return x(ctx) if callable(x) else x
        return None

    def respond(self, eng, a, ctx, alloc, proposer):
        v = self.votes.get(a.id, True)
        return v(alloc) if callable(v) else v

    def speak(self, eng, a, ctx):
        """동행협상 자유 대화: 대기열의 분배표를 제시하고, 남의 표는 votes 대로 수락한다."""
        if ctx["kind"] != "group_reward":
            return {"text": "", "end": True}
        p = ctx["pending"]
        if p is not None and p["by"] != a.id and a.id not in p["accepted"]:
            if self.respond(eng, a, ctx, p["allocation"], p["by"]):
                return {"text": "ok", "accept": True, "end": False}
        if p is None or (p["by"] != a.id and a.id not in p["accepted"]):
            q = self.offers.get(a.id)
            if q:
                x = q.pop(0)
                return {"text": "제안", "allocation": x(ctx) if callable(x) else x, "end": False}
        return {"text": "", "end": True}


def even(ctx):
    n, t = len(ctx["participants"]), ctx["total"]
    out = {m: t // n for m in ctx["participants"]}
    out[ctx["participants"][0]] += t - sum(out.values())
    return out


def eng(pol, seed=0, **over):
    return Engine(load_config(over or None), pol, seed)


def ev(e, t):
    return [x for x in e.events if x["type"] == t]


def gprop(*parts, res="berry"):
    return {"action": {"type": "gather", "resource": res}, "participants": list(parts)}


def simple(parts, res="berry", seed=0, **kw):
    """parts[0] 이 제안, 전원 수락, 제안자가 균등 분배안을 낸다."""
    pol = GP(proposals={parts[0]: gprop(*parts, res=res)}, offers={parts[0]: [even]}, **kw)
    return eng(pol, seed)


# ---------------------------------------------------------------- 총보상 / 분배
@pytest.mark.parametrize("n,res,total", [(2, "berry", 4), (3, "water", 16), (4, "wood", 8), (6, "water", 20)])
def test_group_gets_fixed_total_split_by_agreed_allocation(n, res, total):
    parts = [f"A{i}" for i in range(1, n + 1)]
    for seed in range(40):
        e = simple(parts, res, seed)
        e.run_turn()
        g = ev(e, "group_gather")
        if g and g[0]["success"]:
            got = sum(e.world.agents[m].inv.amount(res) - (6 if res in ("water",) else 0) for m in parts)
            assert g[0]["actual"] == total and sum(g[0]["allocation"].values()) == total
            return
    pytest.fail("성공한 사례 없음")


def test_allocation_is_not_forced_equal_and_goes_to_inventories():
    pol = GP(proposals={"A1": gprop("A1", "A2", "A3", res="wood")},
             offers={"A1": [lambda c: {"A1": 7, "A2": 0, "A3": 0}]})
    e = eng(pol)
    e.run_turn()
    assert ev(e, "group_gather")[0]["allocation"] == {"A1": 7, "A2": 0, "A3": 0}
    assert e.world.agents["A1"].inv.amount("wood") == 7 and e.world.agents["A2"].inv.amount("wood") == 0
    assert e.world.pools["wood"].amount == 90 - 7


def test_group_gather_consumes_each_members_action_and_replaces_personal_plan():
    pol = GP(plans={"A2": {"type": "gather", "resource": "water"}},
             proposals={"A1": gprop("A1", "A2")}, offers={"A1": [even]})
    e = eng(pol)
    e.run_turn()
    assert ev(e, "queue")[0]["order"][0][0].startswith("G")
    assert not ev(e, "gather")                       # A2 의 개인 채집은 실행되지 않음
    assert e.world.pools["water"].amount == 120


# ---------------------------------------------------------------- 협상 실패 -> 취소 -> 개인 계획 복구
def test_negotiation_failure_cancels_group_and_restores_original_plans():
    pol = GP(plans={"A1": {"type": "gather", "resource": "wood"}, "A2": {"type": "gather", "resource": "water"}},
             proposals={"A1": gprop("A1", "A2")}, offers={"A1": [even]}, votes={"A2": False})
    e = eng(pol)
    e.run_turn()
    assert ev(e, "group_cancelled")[0]["stage"] == "negotiation"
    gathers = {g["agent"]: g["resource"] for g in ev(e, "gather")}
    assert gathers == {"A1": "wood", "A2": "water"}            # 원래 계획 그대로
    assert not ev(e, "group_gather")


def test_formation_failure_restores_plan_and_no_retry_same_turn():
    pol = GP(plans={"A1": {"type": "gather", "resource": "wood"}},
             proposals={"A1": gprop("A1", "A2"), "A2": gprop("A1", "A2")}, picks={"A1": "A1", "A2": "A2"})
    e = eng(pol)
    e.run_turn()
    assert not ev(e, "group_cancelled") and ev(e, "group_failed")
    assert [g["agent"] for g in ev(e, "gather")] == ["A1"]


# ---------------------------------------------------------------- 어류 / 동시 풀 부족
def test_group_fish_single_success_roll_zero_on_failure():
    wins = fails = 0
    for seed in range(120):
        e = simple(["A1", "A2", "A3"], "fish", seed)
        e.run_turn()
        g = ev(e, "group_gather")[0]
        rolls = [r for r in e.rng.log if r["label"] == "fish_success"]
        assert len(rolls) == 1                                  # 그룹 전체에 한 번
        if g["success"]:
            wins += 1
            assert g["actual"] == 13
        else:
            fails += 1
            assert g["actual"] == 0 and all(v == 0 for v in g["allocation"].values())
    assert wins and fails and 0.45 < wins / 120 < 0.75


def test_shortage_renegotiates_with_actual_amount_no_auto_scaling():
    seen = {}

    def second(ctx):
        seen["total"], seen["kind"] = ctx["total"], ctx["kind"]
        return even(ctx)
    pol = GP(proposals={"A1": gprop("A1", "A2", "A3", res="wood")},
             offers={"A1": [even, second]})
    e = eng(pol)
    e.world.pools["wood"].amount = 5          # 예상 7, 실제 5
    e.run_turn()
    assert seen == {"total": 5, "kind": "shortage"}
    g = ev(e, "group_gather")[0]
    assert g["expected"] == 7 and g["actual"] == 5 and sum(g["allocation"].values()) == 5
    assert e.world.pools["wood"].amount == 0 and len(ev(e, "alarm")) == 1


def test_shortage_negotiation_failure_splits_by_n_and_discards_the_remainder():
    # 사용자 결정: 동행분배협상 실패 시 인원수 N 으로 나누고 나머지는 버린다(풀에 그대로 남음)
    pol = GP(proposals={"A1": gprop("A1", "A2", "A3", res="wood")}, offers={"A1": [even, even, even, even]},
             votes={"A2": lambda al: ev_marker.append(1) or len(ev_marker) <= 1})
    ev_marker = []
    e = eng(pol)
    e.world.pools["wood"].amount = 5
    e.run_turn()
    g = ev(e, "group_gather")[0]
    assert g["allocation"] == {"A1": 1, "A2": 1, "A3": 1} and g["actual"] == 5 and g["given"] == 3
    assert e.world.pools["wood"].amount == 2 and g["pool_after"] == 2        # 버린 나머지 2개는 풀에 남는다
    assert ev(e, "negotiation_end")[-1]["format"] == "rounds" and not ev(e, "negotiation_end")[-1]["ok"]


def test_zero_actual_skips_negotiation_and_nobody_receives():
    pol = GP(proposals={"A1": gprop("A1", "A2", res="wood")}, offers={"A1": [even]})
    e = eng(pol)
    e.world.pools["wood"].amount = 0
    e.run_turn()
    g = ev(e, "group_gather")[0]
    assert g["actual"] == 0 and all(v == 0 for v in g["allocation"].values())
    assert len(ev(e, "negotiation_end")) == 1                  # 초기 협상 하나뿐, 부족 협상 없음


# ---------------------------------------------------------------- 외부 사건 (★-26 기본안)
def test_group_member_is_not_killed_before_group_executes_attack_comes_after():
    # 사용자 결정(설계 질문 7): 실행 직전에 죽을 위험이 없다. 공격은 그룹 행동 뒤에 처리된다.
    pol = GP(plans={"A1": {"type": "attack", "target": "A2"}, "A3": {"type": "wait"}},
             proposals={"A2": gprop("A2", "A3", res="wood")}, offers={"A2": [even]})
    e = eng(pol)
    e.world.agents["A2"].hp = 20
    e.run_turn()
    assert not ev(e, "group_cancelled")
    g = ev(e, "group_gather")
    assert g and set(g[0]["members"]) == {"A2", "A3"} and g[0]["actual"] == 5
    assert not e.world.agents["A2"].alive                        # 그룹 행동이 끝난 뒤에 맞아 죽는다
    names = [x["type"] for x in e.events]
    assert names.index("group_gather") < names.index("attack")


def test_group_cancel_guard_for_dead_member_still_works_defensively():
    pol = GP(plans={"A3": {"type": "gather", "resource": "water"}},
             proposals={"A2": gprop("A2", "A3", res="wood")}, offers={"A2": [even]})
    e = eng(pol)
    # 실제 규칙에서는 일어나지 않지만(공격이 뒤), 방어 코드가 살아 있는지 일부러 큐 직전에 죽인다
    e._pick_facility_users = lambda units: setattr(e.world.agents["A2"], "alive", False)
    e.run_turn()
    assert ev(e, "group_cancelled")[0]["stage"] == "execution" and not ev(e, "group_gather")
    assert [g["agent"] for g in ev(e, "gather")] == ["A3"]      # 생존자는 원래 개인 계획 실행
    assert e.world.pools["wood"].amount == 90


def test_stone_group_needs_pickaxe_proposer_checked_at_proposal_members_at_selection():
    # 제안자 검사: 곡괭이 없으면 제안 자체가 거절된다
    e0 = eng(GP(proposals={"A1": gprop("A1", "A2", res="stone")}, offers={"A1": [even]}))
    e0.run_turn()
    assert "곡괭이" in ev(e0, "proposal_invalid")[0]["reason"] and not ev(e0, "group_formed")
    # 구성원 검사: 선택 단계에서 곡괭이 없는 사람은 선택 불가(사유는 본인과 로그에만)
    pol = GP(proposals={"A1": gprop("A1", "A2", res="stone")}, offers={"A1": [even]})
    e = eng(pol)
    e.world.agents["A1"].inv.equipment["pickaxe"] = 1          # A2 는 없음
    e.run_turn()
    assert ev(e, "group_failed")[0]["reasons"] == {"A2": "NO_PICKAXE"}
    assert not ev(e, "group_gather") and e.world.pools["stone"].amount == 75
    n1 = [n for n in e.notices["A1"] if n.get("kind") == "group_failed"][0]
    n2 = [n for n in e.notices["A2"] if n.get("kind") == "group_failed"][0]
    assert n1["codes"] == ["NOT_ALL_SELECTED"] and n1["own_block"] is False      # 다른 사람에게는 사유가 가려진다
    assert n2["own_block"] is True and n2["own_reason"] == "NO_PICKAXE"
    pol2 = GP(proposals={"A1": gprop("A1", "A2", res="stone")}, offers={"A1": [even]})
    e2 = eng(pol2)
    for i in ("A1", "A2"):
        e2.world.agents[i].inv.equipment["pickaxe"] = 1
    e2.run_turn()
    assert ev(e2, "group_gather")[0]["actual"] == 4


def test_undeclared_weapon_cancels_group():
    pol = GP(proposals={"A1": gprop("A1", "A2")}, offers={"A1": [even]}, weapons={"A2": "stone"})
    e = eng(pol)
    e.run_turn()
    assert "무기" in ev(e, "group_cancelled")[0]["reason"]


# ---------------------------------------------------------------- 야생동물 (그룹 단위 1회, N분할)
def test_group_encounter_is_told_to_every_living_member_only():
    for seed in range(200):
        e = simple(["A1", "A2", "A3"], "wood", seed)
        e.world.turn = 40
        e.run_turn()
        enc = ev(e, "encounter")
        if enc and not enc[0]["defeated"]:
            for m in ("A1", "A2", "A3"):
                notes = [n for n in e.notices[m] if n.get("kind") == "encounter"]
                assert len(notes) == 1 and notes[0]["group"] is True and notes[0]["damage"] == enc[0]["damage_each"]
                assert notes[0]["hp"] == e.world.agents[m].hp
            for m in ("A4", "A5", "A6"):
                assert not [n for n in e.notices[m] if n.get("kind") == "encounter"]
            return
    pytest.fail("퇴치 실패 사례 없음")


def test_group_encounter_rolled_once_and_damage_split_by_n():
    for seed in range(200):
        e = simple(["A1", "A2", "A3"], "wood", seed)
        e.world.turn = 40       # 곰 가능 구간 (turn+1 = 41)
        e.run_turn()
        enc = ev(e, "encounter")
        assert len(enc) <= 1
        if enc and not enc[0]["defeated"]:
            animal, dmg = enc[0]["animal"], enc[0]["damage_each"]
            assert dmg == e.cfg["animal_damage"][animal] // 3
            for m in ("A1", "A2", "A3"):
                assert e.world.agents[m].hp == 100 - dmg
            for m in ("A4", "A5", "A6"):
                assert e.world.agents[m].hp == 100
            # 이미 지급된 자원은 유지
            got = sum(e.world.agents[m].inv.amount("wood") for m in ("A1", "A2", "A3"))
            assert got == ev(e, "group_gather")[0]["actual"]
            return
    pytest.fail("퇴치 실패 사례 없음")


def test_group_with_stone_weapons_has_higher_defeat_than_solo():
    # 곰 + 돌 3명 = 98.73% (규칙서 6.4 표). 곰이 나오는 시드를 찾아 로그의 확률로 직접 확인한다.
    for seed in range(400):
        e = simple(["A1", "A2", "A3"], "wood", seed, weapons={"A1": "stone", "A2": "stone", "A3": "stone"})
        for i in ("A1", "A2", "A3"):
            e.world.agents[i].inv.equipment["stone_weapon"] = 1
        e.world.turn = 50
        e.run_turn()
        bears = [x for x in ev(e, "encounter") if x["animal"] == "bear"]
        if bears:
            assert bears[0]["p_defeat"] == pytest.approx(0.987343, abs=1e-5)
            return
    pytest.fail("곰 조우 사례 없음")


# ---------------------------------------------------------------- 동행 휴식 (5.3, ★-08, ★-27)
def test_group_rest_heals_everyone_without_negotiation():
    pol = GP(proposals={"A1": {"action": {"type": "rest"}, "participants": ["A1", "A2", "A3"]}})
    e = eng(pol)
    for i in ("A1", "A2", "A3"):
        e.world.agents[i].hp = 50
    e.run_turn()
    assert all(e.world.agents[i].hp == 58 for i in ("A1", "A2", "A3"))
    assert not ev(e, "negotiation_end")


def test_group_rest_gives_no_protection_attack_still_instant_kill():
    pol = GP(plans={"A4": {"type": "attack", "target": "A2"}},
             proposals={"A1": {"action": {"type": "rest"}, "participants": ["A1", "A2"]}})
    e = eng(pol)
    e.run_turn()
    assert not e.world.agents["A2"].alive and e.world.agents["A1"].alive   # 동행 휴식도 단독 휴식과 동일


# ---------------------------------------------------------------- 불변식
@pytest.mark.parametrize("seed", range(25))
def test_conservation_pool_decrease_equals_inventory_increase(seed):
    pol = GP(proposals={"A1": gprop("A1", "A2", "A3", res="water"), "A4": gprop("A4", "A5", res="berry")},
             offers={"A1": [even], "A4": [even]},
             plans={"A6": {"type": "gather", "resource": "wood"}})
    e = eng(pol, seed)
    before = {k: p.amount for k, p in e.world.pools.items()}
    start = {a.id: a.inv.snapshot() for a in e.world.agents.values()}
    e.run_turn()
    for res in ("water", "berry", "wood"):
        gained = sum(e.world.agents[a].inv.amount(res) - start[a][res] for a in e.world.agents
                     if e.world.agents[a].alive)
        assert gained == before[res] - e.world.pools[res].amount


def test_full_game_with_companions_is_reproducible():
    def build(seed):
        pol = GP(proposals={"A1": gprop("A1", "A2", "A3", res="water"), "A4": gprop("A4", "A5", res="berry")},
                 offers={"A1": [even] * 40, "A4": [even] * 40},
                 plans={"A6": {"type": "gather", "resource": "wood"}})
        return eng(pol, seed, max_turns=12)
    e1, e2 = build(9), build(9)
    e1.run()
    e2.run()
    assert e1.events == e2.events and e1.rng.log == e2.rng.log
