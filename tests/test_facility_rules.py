"""시설 이용 규칙 두 버전 비교 실험용 구현 검증.

v1: 시설당 턴마다 1명. 신청자가 둘 이상이면 소유자 포함 자유 대화(시설분배협상) 후 소유자가 이용자를 정한다.
v2: 원하는 사람 전부 같은 턴에 이용.
"""
import pytest

from aiworld24.bots import make_team
from aiworld24.config import load_config
from aiworld24.engine import Engine
from aiworld24.metrics import compute
from aiworld24.state import Facility


class RP:
    """plans: {agent: 행동}. offers: {신청자: 추가 대가}. decide: 소유자의 결정 dict 또는 callable(ctx)."""

    def __init__(self, plans=None, offers=None, decide=None):
        self.plans, self.offers, self.decide = plans or {}, offers or {}, decide
        self.speak_ctx = []
        self.decide_ctx = []

    def plan(self, eng, a):
        return self.plans.get(a.id, {"type": "wait"})

    def speak(self, eng, a, ctx):
        self.speak_ctx.append((a.id, ctx))
        if ctx["kind"] == "facility" and a.id in self.offers and a.id != ctx["owner"]:
            return {"text": "대가를 줄게", "offer": self.offers[a.id], "end": True}
        return {"text": "", "end": True}

    def decide_user(self, eng, a, ctx):
        self.decide_ctx.append(ctx)
        return self.decide(ctx) if callable(self.decide) else self.decide


def eng(pol, rule="v1", seed=0, **over):
    e = Engine(load_config({"facility": {"use_rule": rule}, **over}), pol, seed)
    e.world.facilities["water"] = Facility("water", 1, "A1", 0)
    return e


def use():
    return {"type": "facility_use", "kind": "water"}


def ev(e, t):
    return [x for x in e.events if x["type"] == t]


def water(e, aid):
    return e.world.agents[aid].inv.amount("water")


# ---------------------------------------------------------------- 설정
def test_default_rule_is_v1_and_invalid_rule_rejected():
    assert load_config()["facility"]["use_rule"] == "v1"
    with pytest.raises(ValueError):
        Engine(load_config({"facility": {"use_rule": "v3"}}), RP(), 0)


# ---------------------------------------------------------------- v2: 전원 이용
def test_v2_everyone_who_wants_can_use_same_turn_and_non_owners_pay_fee_each():
    plans = {i: use() for i in ("A1", "A2", "A3", "A4")}
    e = eng(RP(plans), "v2")
    e.run_turn()
    uses = ev(e, "facility_use")
    assert sorted(x["agent"] for x in uses) == ["A1", "A2", "A3", "A4"] and not ev(e, "action_failed")
    assert not ev(e, "facility_applicants") and not ev(e, "free_chat")
    assert water(e, "A1") == 6 + 8 + 3 * 2                       # 소유자 본인 생산 + 세 명의 이용료 2씩
    for i in ("A2", "A3", "A4"):
        assert water(e, i) == 6 + 8 - 2


def test_v2_conserves_resources_with_six_users_in_one_turn():
    plans = {f"A{i}": use() for i in range(1, 7)}
    e = eng(RP(plans), "v2")
    e.run_turn()
    assert sum(x["produced"] for x in ev(e, "facility_use")) == 6 * 8
    assert sum(a.inv.amount("water") for a in e.world.agents.values()) == 6 * 6 + 6 * 8


def test_v2_fish_facility_each_user_rolls_success_independently():
    plans = {f"A{i}": {"type": "facility_use", "kind": "fish"} for i in range(2, 7)}
    outcomes = set()
    for seed in range(40):
        e = Engine(load_config({"facility": {"use_rule": "v2"}}), RP(plans), seed)
        e.world.facilities["fish"] = Facility("fish", 1, "A1", 0)
        e.run_turn()
        outcomes.add(tuple(x["success"] for x in ev(e, "facility_use")))
    assert len(outcomes) > 3                                       # 사람마다 따로 판정한다


# ---------------------------------------------------------------- v1: 신청자가 한 명이면 협상 없음
def test_v1_single_non_owner_applicant_uses_without_any_chat_and_pays_standard_fee():
    pol = RP({"A2": use()}, decide={"user": "A1", "take_offer": False})
    e = eng(pol, "v1")
    e.run_turn()
    assert [x["agent"] for x in ev(e, "facility_use")] == ["A2"] and not ev(e, "free_chat") and not pol.decide_ctx
    assert water(e, "A2") == 6 + 8 - 2 and water(e, "A1") == 6 + 2


def test_v1_owner_alone_uses_without_chat():
    e = eng(RP({"A1": use()}), "v1")
    e.run_turn()
    assert [x["agent"] for x in ev(e, "facility_use")] == ["A1"] and not ev(e, "free_chat")


# ---------------------------------------------------------------- v1: 시설분배협상(자유 대화 + 소유자 결정)
def test_v1_conflict_opens_facility_chat_with_owner_and_owner_decides():
    pol = RP({"A2": use(), "A3": use()}, decide={"user": "A3", "take_offer": False})
    e = eng(pol, "v1")                          # 소유자 A1 은 신청하지 않았지만 참여한다
    e.run_turn()
    chat = ev(e, "free_chat")[0]
    assert chat["chat"] == "facility" and set(chat["participants"]) == {"A1", "A2", "A3"} and chat["facility"] == "water"
    assert [x["agent"] for x in ev(e, "facility_use")] == ["A3"]
    assert [x["agent"] for x in ev(e, "action_failed")] == ["A2"]
    assert ev(e, "facility_applicants")[0]["chosen"] == "A3"
    assert pol.decide_ctx[0]["owner_applied"] is False and pol.decide_ctx[0]["standard_fee"] == 2
    assert any(n["kind"] == "free_chat" for n in e.notices["A1"])


def test_v1_owner_who_applied_decides_even_for_himself():
    pol = RP({"A1": use(), "A2": use()}, decide={"user": "A1", "take_offer": False})
    e = eng(pol, "v1")
    e.run_turn()
    assert [x["agent"] for x in ev(e, "facility_use")] == ["A1"] and ev(e, "action_failed")[0]["agent"] == "A2"
    assert pol.decide_ctx[0]["owner_applied"] is True


@pytest.mark.parametrize("dec", [{"user": "A5", "take_offer": True}, {"user": None, "take_offer": False}, None])
@pytest.mark.parametrize("owner_applies", [True, False])
def test_v1_failed_negotiation_means_nobody_uses_the_facility(dec, owner_applies):
    plans = {"A2": use(), "A3": use(), **({"A1": use()} if owner_applies else {})}
    e = eng(RP(plans, offers={"A2": {"water": 1}}, decide=dec), "v1")
    e.run_turn()
    assert not ev(e, "facility_use") and not ev(e, "facility_side_payment")
    assert ev(e, "facility_applicants")[0]["chosen"] is None and ev(e, "facility_negotiation_failed")
    assert {x["agent"] for x in ev(e, "action_failed")} >= {"A2", "A3"}
    assert any(n["kind"] == "facility_failed" for n in e.notices["A2"])


def test_v1_extra_payment_is_transferred_after_harvest_when_owner_takes_it():
    pol = RP({"A1": use(), "A2": use()}, offers={"A2": {"water": 2}}, decide={"user": "A2", "take_offer": True})
    e = eng(pol, "v1")
    e.run_turn()
    assert [x["agent"] for x in ev(e, "facility_use")] == ["A2"] and ev(e, "action_failed")[0]["agent"] == "A1"
    # A2: 6 + 8 - 2(표준 이용료) - 2(추가 대가) = 10, A1: 6 + 2 + 2 = 10
    assert water(e, "A2") == 10 and water(e, "A1") == 10
    sp = ev(e, "facility_side_payment")[0]
    assert sp["ok"] and sp["payer"] == "A2" and sp["items"] == {"water": 2}
    assert any(n["kind"] == "side_payment_paid" for n in e.notices["A2"])
    assert any(n["kind"] == "side_payment_received" for n in e.notices["A1"])
    assert ev(e, "facility_applicants")[0]["take_offer"] is True


def test_v1_owner_declines_offer_nothing_is_paid():
    pol = RP({"A1": use(), "A2": use()}, offers={"A2": {"water": 2}}, decide={"user": "A2", "take_offer": False})
    e = eng(pol, "v1")
    e.run_turn()
    assert not ev(e, "facility_side_payment") and water(e, "A2") == 6 + 8 - 2


def test_v1_take_offer_without_offer_is_ignored():
    pol = RP({"A1": use(), "A2": use()}, decide={"user": "A2", "take_offer": True})
    e = eng(pol, "v1")
    e.run_turn()
    assert ev(e, "facility_applicants")[0]["take_offer"] is False and not ev(e, "facility_side_payment")


def test_v1_offer_for_items_no_longer_held_fails_cleanly_after_harvest():
    pol = RP({"A2": use(), "A3": use()}, offers={"A2": {"wood": 3}}, decide={"user": "A2", "take_offer": True})
    e = eng(pol, "v1")
    e.run_turn()
    sp = ev(e, "facility_side_payment")[0]
    assert sp["ok"] is False and water(e, "A1") == 6 + 2           # 대가는 이전되지 않고 표준 이용료만 받음
    assert any(n["kind"] == "side_payment_failed" for n in e.notices["A1"])


def test_v1_offers_are_visible_to_owner_in_decision_and_chat_history_hides_observer_fields():
    pol = RP({"A1": use(), "A2": use(), "A3": use()}, offers={"A2": {"water": 1}, "A3": {"berry": 2}}, decide=None)
    e = eng(pol, "v1")
    e.run_turn()
    ctx = pol.decide_ctx[0]
    assert ctx["offers"] == {"A2": {"water": 1}, "A3": {"berry": 2}} and ctx["yield"] == 8
    last = [c for a, c in pol.speak_ctx if a == "A3"][0]
    assert last["history"] and all("ko" not in m and "thought" not in m for m in last["history"])


@pytest.mark.parametrize("bad", [{"gold": 1}, {"water": 0}, {"water": -1}, "water", {"water": 1.5}])
def test_v1_malformed_offers_are_ignored_with_notice(bad):
    pol = RP({"A1": use(), "A2": use()}, offers={"A2": bad}, decide={"user": "A2", "take_offer": True})
    e = eng(pol, "v1")
    e.run_turn()
    assert ev(e, "offer_invalid")[0]["agent"] == "A2" and not ev(e, "facility_side_payment")
    assert any(n["kind"] == "offer_invalid" for n in e.notices["A2"])


def test_v1_owner_cannot_offer_to_himself():
    pol = RP({"A1": use(), "A2": use()}, offers={"A1": {"water": 1}}, decide={"user": "A1", "take_offer": True})
    e = eng(pol, "v1")
    e.run_turn()
    assert not ev(e, "facility_side_payment") and ev(e, "facility_applicants")[0]["take_offer"] is False


def test_v1_facility_chat_costs_no_action_and_exact_hp_is_shown():
    pol = RP({"A1": use(), "A2": use(), "A3": {"type": "rest"}}, decide={"user": "A2", "take_offer": False})
    e = eng(pol, "v1")
    e.world.agents["A2"].hp = 77
    e.run_turn()
    assert any(x["agent"] == "A3" for x in ev(e, "rest"))
    assert pol.speak_ctx[0][1]["hp"]["A2"] == 77 and ev(e, "hp_known")[0]["context"] == "facility"


def test_v1_dead_agent_does_not_apply():
    pol = RP({"A1": use(), "A2": use()}, decide={"user": "A2", "take_offer": False})
    e = eng(pol, "v1")
    e.world.agents["A2"].alive = False
    e.run_turn()
    assert [x["agent"] for x in ev(e, "facility_use")] == ["A1"] and not pol.decide_ctx


def test_policy_without_chat_methods_cannot_decide_so_nobody_uses():
    class Plain:
        def plan(self, eng, a):
            return use() if a.id in ("A1", "A2") else {"type": "wait"}
    e = eng(Plain(), "v1")
    e.run_turn()
    assert not ev(e, "facility_use")


def test_v1_chat_events_are_in_research_log_and_metrics():
    pol = RP({"A1": use(), "A2": use()}, offers={"A2": {"water": 2}}, decide={"user": "A2", "take_offer": True})
    e = eng(pol, "v1")
    e.run_turn()
    m = compute(e)
    assert m["facility_offers"] == 1 and m["facility_turns_sold"] == 1 and m["side_payment_income"] == 2
    assert m["facility_use_conflicts"] == 1 and m["facility_uses"] == 1


# ---------------------------------------------------------------- 같은 시드로 두 규칙 비교
IDS = [f"A{i}" for i in range(1, 7)]


def play(team, seed, rule, turns=60):
    e = Engine(load_config({"max_turns": turns, "facility": {"use_rule": rule}}), make_team(team, seed, IDS), seed)
    e.run()
    return e


@pytest.mark.parametrize("team", ["random", "selfish", "coop", "mixed"])
@pytest.mark.parametrize("rule", ["v1", "v2"])
def test_full_games_run_under_both_rules(team, rule):
    for seed in range(4):
        e = play(team, seed, rule, 40)
        assert e.end_reason in ("max_turns", "all_dead")
        assert not ev(e, "plan_invalid") and not ev(e, "offer_invalid")


@pytest.mark.parametrize("rule", ["v1", "v2"])
def test_same_seed_same_game_per_rule(rule):
    a, b = play("mixed", 3, rule, 30), play("mixed", 3, rule, 30)
    assert a.events == b.events and a.rng.log == b.rng.log


def test_v2_allows_more_facility_uses_than_v1_with_same_seeds():
    u1 = sum(compute(play("coop", s, "v1"))["facility_uses"] for s in range(8))
    u2 = sum(compute(play("coop", s, "v2"))["facility_uses"] for s in range(8))
    assert u2 > u1


def test_v1_bot_games_actually_produce_facility_chats_and_sales():
    offers = sold = chats = 0
    for t in ("selfish", "coop", "mixed"):
        for s in range(10):
            e = play(t, s, "v1")
            m = compute(e)
            offers += m["facility_offers"]
            sold += m["facility_turns_sold"]
            chats += sum(1 for x in e.events if x["type"] == "free_chat" and x["chat"] == "facility")
    assert chats > 0 and offers > 0 and sold > 0


def test_v2_never_opens_facility_chat():
    for s in range(6):
        e = play("mixed", s, "v2")
        assert not [x for x in e.events if x["type"] == "free_chat" and x["chat"] == "facility"]
        assert not ev(e, "facility_applicants")


# ---------------------------------------------------------------- 코드 검토 후 회귀 테스트
def test_bot_offers_again_in_later_turns_not_just_once_per_game():
    """봇의 '이미 말했는지' 기록이 턴을 포함해야 한다(이전엔 한 판에 한 번만 대가를 냈다)."""
    pol = make_team("selfish", 1, IDS)
    e = Engine(load_config({"facility": {"use_rule": "v1"}}), pol, 1)
    e.world.facilities["water"] = Facility("water", 1, "A1", 0)
    for a in e.world.agents.values():
        a.inv.add("water", 5)
    turns_with_offer = set()
    for _ in range(3):
        e.world.turn += 1
        for i in ("A2", "A3"):
            ctx = {"kind": "facility", "facility": "water", "owner": "A1", "applicants": ["A2", "A3"],
                   "offers": {}, "history": [], "participants": ["A1", "A2", "A3"]}
            pol.plan(e, e.world.agents[i])                      # 관측을 갱신한다
            r = pol.speak(e, e.world.agents[i], ctx)
            if r.get("offer"):
                turns_with_offer.add(e.world.turn)
    assert len(turns_with_offer) == 3


def test_failed_facility_negotiation_has_a_screen_line_and_no_unhandled_event():
    from aiworld24.view import RecordBuilder
    pol = RP({"A2": use(), "A3": use()}, decide=None)
    e = eng(pol, "v1")
    e.run_turn()
    b = RecordBuilder()
    for x in e.events:
        b.feed(x)
    assert "facility_negotiation_failed" not in b.unhandled
