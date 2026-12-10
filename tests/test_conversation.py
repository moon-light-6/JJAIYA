"""대화·거래(규칙서 10장 + 사용자 결정): 대화는 메인 행동이 아니다. 내가 거는 대화만 턴당 최대 2회."""
import pytest

from aiworld24.config import load_config
from aiworld24.engine import Engine


class CP:
    """대화 정책. plans: 메인 행동, talks: {agent: [대화 신청...]}, replies: {agent: [응답...]}."""

    def __init__(self, plans=None, talks=None, replies=None, default=None):
        self.plans = plans or {}
        self.talk_specs = talks or {}
        self.replies = {k: list(v) for k, v in (replies or {}).items()}
        self.default = default
        self.calls = []

    def plan(self, eng, a):
        return self.plans.get(a.id, {"type": "wait"})

    def talks(self, eng, a):
        return [dict(s) for s in self.talk_specs.get(a.id, [])]

    def reply(self, eng, a, ctx):
        self.calls.append((a.id, ctx))
        q = self.replies.get(a.id)
        if q:
            return q.pop(0)
        return self.default if self.default is not None else {"text": "", "end": True}


def eng(pol, seed=0, **over):
    return Engine(load_config(over or None), pol, seed)


def ev(e, t):
    return [x for x in e.events if x["type"] == t]


def talk(target, text="안녕", **kw):
    return {"target": target, "text": text, **kw}


def inv(e, aid):
    return e.world.agents[aid].inv


# ---------------------------------------------------------------- 대화는 메인 행동이 아니다
def test_talk_is_not_a_valid_main_action():
    e = eng(CP())
    assert "메인 행동이 아님" in e.validate_plan("A1", {"type": "talk", "target": "A2", "text": "x"})


@pytest.mark.parametrize("spec,frag", [
    ({"target": "A1", "text": "x"}, "상대가 올바르지"),
    ({"target": "Z9", "text": "x"}, "상대가 올바르지"),
    ({"target": "A2", "text": 5}, "문자열"),
    ({"target": "A2", "text": "x", "trade": {"A1": {"gold": 1}}}, "품목"),
    ({"target": "A2", "text": "x", "trade": {"A3": {"wood": 1}}}, "당사자"),
    ({"target": "A2", "text": "x", "trade": {"A1": {}}}, "품목이 없음"),
    ({"target": "A2", "text": "x", "trade": {"A1": {"wood": 0}}}, "품목"),
    ("A2", "형식"),
])
def test_talk_spec_validation(spec, frag):
    e = eng(CP())
    assert frag in e.validate_talk("A1", spec)


def test_cannot_talk_to_dead():
    e = eng(CP())
    e.world.agents["A2"].alive = False
    assert "사망" in e.validate_talk("A1", talk("A2"))


def test_sender_still_does_a_main_action_and_talks_cost_nothing():
    pol = CP(plans={"A1": {"type": "gather", "resource": "water"}}, talks={"A1": [talk("A2"), talk("A3")]})
    e = eng(pol)
    e.run_turn()
    assert len(ev(e, "conversation")) == 2
    assert [g["agent"] for g in ev(e, "gather")] == ["A1"]                 # 메인 행동은 그대로 한 번
    assert not ev(e, "action_failed") and not ev(e, "plan_invalid")


def test_conversations_run_first_in_the_queue_before_main_actions():
    pol = CP(plans={"A1": {"type": "rest"}, "A2": {"type": "gather", "resource": "water"}},
             talks={"A1": [talk("A2")]})
    e = eng(pol)
    e.run_turn()
    order = [t for _, t in ev(e, "queue")[0]["order"]]
    assert order[0] == "talk" and order.count("talk") == 1 and "rest" in order
    items = ev(e, "queue")[0]["items"]
    assert items[0]["type"] == "talk" and items[0]["ids"] == ["A1", "A2"] and items[0]["target"] == "A2"


def test_at_most_two_conversations_per_turn_for_the_sender():
    pol = CP(talks={"A1": [talk("A2"), talk("A3"), talk("A4")]})
    e = eng(pol)
    e.run_turn()
    assert len(ev(e, "conversation")) == 2
    bad = ev(e, "talk_invalid")
    assert len(bad) == 1 and "최대 2회" in bad[0]["reason"] and bad[0]["talk"]["target"] == "A4"
    assert any(n["kind"] == "talk_invalid" for n in e.notices["A1"])


def test_cannot_talk_to_the_same_survivor_twice_in_a_turn():
    pol = CP(talks={"A1": [talk("A2"), talk("A2", "또")]})
    e = eng(pol)
    e.run_turn()
    assert len(ev(e, "conversation")) == 1 and "두 번" in ev(e, "talk_invalid")[0]["reason"]


def test_receiving_conversations_is_not_limited():
    pol = CP(talks={f"A{i}": [talk("A1")] for i in range(2, 7)})
    e = eng(pol)
    e.run_turn()
    assert len(ev(e, "conversation")) == 5 and not ev(e, "talk_invalid")        # A1 이 5번 받아도 제한 없음


def test_invalid_talk_request_is_dropped_but_valid_ones_still_run():
    pol = CP(talks={"A1": [talk("Z9"), talk("A2")]})
    e = eng(pol)
    e.run_turn()
    assert len(ev(e, "talk_invalid")) == 1 and len(ev(e, "conversation")) == 1


def test_receiver_keeps_own_main_action_and_no_encounter_from_talking():
    pol = CP(plans={"A2": {"type": "gather", "resource": "water"}, "A3": {"type": "rest"}}, talks={"A1": [talk("A2")]})
    e = eng(pol)
    e.run_turn()
    assert [g["agent"] for g in ev(e, "gather")] == ["A2"]
    for seed in range(30):
        e2 = eng(CP(talks={"A1": [talk("A2")]}), seed)
        e2.run_turn()
        assert not ev(e2, "encounter")


# ---------------------------------------------------------------- 메시지 수 (인원 N x 3, 발화당 300토큰)
def test_max_six_messages_three_each_even_if_nobody_ends():
    pol = CP(talks={"A1": [talk("A2")]}, default={"text": "계속", "end": False})
    e = eng(pol)
    e.run_turn()
    msgs = ev(e, "conversation")[0]["messages"]
    assert [m["from"] for m in msgs] == ["A1", "A2", "A1", "A2", "A1", "A2"]


def test_either_side_can_end_early():
    pol = CP(talks={"A1": [talk("A2")]}, replies={"A2": [{"text": "싫어", "end": True}]})
    e = eng(pol)
    e.run_turn()
    assert len(ev(e, "conversation")[0]["messages"]) == 2
    pol2 = CP(talks={"A1": [talk("A2")]}, replies={"A2": [{"text": "응"}], "A1": [{"text": "끝", "end": True}]})
    e2 = eng(pol2)
    e2.run_turn()
    assert len(ev(e2, "conversation")[0]["messages"]) == 3


def test_policy_without_reply_ends_after_opening_message():
    class NoReply:
        def plan(self, eng, a):
            return {"type": "wait"}

        def talks(self, eng, a):
            return [talk("A2")] if a.id == "A1" else []
    e = Engine(load_config(), NoReply(), 0)
    e.run_turn()
    assert len(ev(e, "conversation")[0]["messages"]) == 2


def test_long_message_is_truncated_to_the_300_token_approximation():
    assert load_config()["conversation"]["max_tokens"] == 300 and load_config()["conversation"]["max_chars"] == 900
    e = eng(CP(talks={"A1": [talk("A2", "가" * 5000)]}))
    e.run_turn()
    assert len(ev(e, "conversation")[0]["messages"][0]["text"]) == 900


def test_reply_context_contains_history_roles_and_exact_hp():
    pol = CP(talks={"A1": [talk("A2", "첫 말")]}, default={"text": "응", "end": True})
    e = eng(pol)
    e.world.agents["A1"].hp = 77
    e.world.agents["A2"].hp = 41
    e.run_turn()
    who, ctx = pol.calls[0]
    assert who == "A2" and ctx["partner"] == "A1" and ctx["you_are_sender"] is False
    assert ctx["history"][0] == {"from": "A1", "text": "첫 말", "end": False}
    assert ctx["hp"] == {"A1": 77, "A2": 41}


# ---------------------------------------------------------------- 상대 HP 공개 (사용자 결정)
def test_conversation_partners_learn_each_others_exact_hp_and_nobody_else():
    pol = CP(talks={"A1": [talk("A2")]})
    e = eng(pol)
    e.world.agents["A1"].hp = 80
    e.world.agents["A2"].hp = 35
    e.run_turn()
    h1 = [n for n in e.notices["A1"] if n["kind"] == "hp_known"]
    h2 = [n for n in e.notices["A2"] if n["kind"] == "hp_known"]
    assert h1 == [{**h1[0], "of": "A2", "hp": 35, "context": "talk"}] and h2[0]["of"] == "A1" and h2[0]["hp"] == 80
    assert not [n for n in e.notices["A3"] if n["kind"] == "hp_known"]
    assert ev(e, "hp_known")[0]["hp"] == {"A1": 80, "A2": 35}


# ---------------------------------------------------------------- 공개 범위
def test_only_participants_learn_the_conversation():
    pol = CP(talks={"A1": [talk("A2", "비밀")]}, default={"text": "ok", "end": True})
    e = eng(pol)
    e.run_turn()
    assert any(n["text"] == "대화" for n in e.notices["A1"]) and any(n["text"] == "대화" for n in e.notices["A2"])
    for other in ("A3", "A4", "A5", "A6"):
        assert e.notices[other] == []
    assert ev(e, "conversation")[0]["messages"][0]["text"] == "비밀"     # 연구자 로그에는 전체 원문


# ---------------------------------------------------------------- 거래 (10.2)
def trade_talk(target, text, terms):
    return talk(target, text, trade=terms)


def test_swap_executes_when_receiver_accepts():
    pol = CP(talks={"A1": [trade_talk("A2", "교환?", {"A1": {"wood": 2}, "A2": {"stone": 1}})]},
             replies={"A2": [{"text": "좋아", "accept": True, "end": True}]})
    e = eng(pol)
    inv(e, "A1").add("wood", 3)
    inv(e, "A2").add("stone", 2)
    e.run_turn()
    assert inv(e, "A1").amount("wood") == 1 and inv(e, "A1").amount("stone") == 1
    assert inv(e, "A2").amount("wood") == 2 and inv(e, "A2").amount("stone") == 1
    assert ev(e, "trade") and ev(e, "conversation")[0]["trade_ok"] is True


def test_free_transfer_is_allowed():
    pol = CP(talks={"A1": [trade_talk("A2", "선물", {"A1": {"water": 3}})]},
             replies={"A2": [{"text": "고마워", "accept": True, "end": True}]})
    e = eng(pol)
    e.run_turn()
    assert inv(e, "A1").amount("water") == 3 and inv(e, "A2").amount("water") == 9


def test_no_trade_without_acceptance():
    pol = CP(talks={"A1": [trade_talk("A2", "", {"A1": {"water": 3}})]}, replies={"A2": [{"text": "음", "end": True}]})
    e = eng(pol)
    e.run_turn()
    assert inv(e, "A1").amount("water") == 6 and not ev(e, "trade")


def test_sender_cannot_accept_own_offer():
    pol = CP(talks={"A1": [trade_talk("A2", "", {"A1": {"water": 3}})]},
             replies={"A2": [{"text": "음"}], "A1": [{"text": "내 제안 수락", "accept": True, "end": True}]})
    e = eng(pol)
    e.run_turn()
    assert not ev(e, "trade")


def test_changed_terms_invalidate_earlier_acceptance():
    t1, t2 = {"A1": {"water": 1}}, {"A1": {"water": 5}}
    pol = CP(talks={"A1": [trade_talk("A2", "", t1)]},
             replies={"A2": [{"text": "수락", "accept": True}],
                      "A1": [{"text": "아니 다시", "trade": t2, "end": True}]})
    e = eng(pol)
    e.run_turn()
    assert not ev(e, "trade") and inv(e, "A1").amount("water") == 6


def test_counter_offer_then_accept_uses_latest_terms():
    pol = CP(talks={"A1": [trade_talk("A2", "", {"A1": {"water": 1}})]},
             replies={"A2": [{"text": "더 줘", "trade": {"A1": {"water": 3}}}],
                      "A1": [{"text": "그래", "accept": True, "end": True}]})
    e = eng(pol)
    e.run_turn()
    assert inv(e, "A2").amount("water") == 9 and inv(e, "A1").amount("water") == 3


def test_acceptance_of_terms_that_make_me_give_more_than_i_hold_is_refused_at_once():
    """수락하는 쪽도 자기 쪽 보유량이 모자란 조건은 수락할 수 없다(자기 보유량만 검사, 상대 것은 안 본다)."""
    pol = CP(talks={"A1": [trade_talk("A2", "", {"A1": {"wood": 2}, "A2": {"stone": 5}})]},
             replies={"A2": [{"text": "ok", "accept": True, "end": True}]})
    e = eng(pol)
    inv(e, "A1").add("wood", 2)
    inv(e, "A2").add("stone", 1)
    e.run_turn()
    assert inv(e, "A1").amount("wood") == 2 and inv(e, "A2").amount("stone") == 1 and inv(e, "A2").amount("wood") == 0
    bad = ev(e, "trade_invalid")
    assert len(bad) == 1 and bad[0]["agent"] == "A2" and "수락할 수 없음" in bad[0]["reason"]
    assert not ev(e, "trade") and not ev(e, "trade_failed") and ev(e, "conversation")[0]["trade_ok"] is None
    assert any(n["kind"] == "trade_invalid" for n in e.notices["A2"]) and not any(n["kind"] == "trade_invalid" for n in e.notices["A1"])


def test_execute_trade_is_still_atomic_if_holdings_change_after_agreement():
    from aiworld24.conversation import execute_trade
    e = eng(CP())
    a, b = e.world.agents["A1"], e.world.agents["A2"]
    a.inv.add("wood", 2)
    b.inv.add("stone", 1)
    ok = execute_trade(e, a, b, {"A1": {"wood": 2}, "A2": {"stone": 5}})
    assert ok is False and a.inv.amount("wood") == 2 and b.inv.amount("stone") == 1 and b.inv.amount("wood") == 0
    assert ev(e, "trade_failed") and not ev(e, "trade")


def test_second_promise_of_the_same_goods_is_refused_when_the_first_trade_already_spent_them():
    # A1 이 A2 에게 거는 대화와 A3 이 A1 에게 거는 대화가 같은 나무 2개를 약속한다. 먼저 실행된 쪽만 성사, 둘째는 수락 단계에서 거절.
    pol = CP(talks={"A1": [trade_talk("A2", "", {"A1": {"wood": 2}})], "A3": [trade_talk("A1", "", {"A1": {"wood": 2}})]},
             replies={"A2": [{"text": "ok", "accept": True, "end": True}],
                      "A1": [{"text": "ok", "accept": True, "end": True}]})
    e = eng(pol)
    inv(e, "A1").add("wood", 2)
    e.run_turn()
    assert inv(e, "A1").amount("wood") == 0
    assert inv(e, "A2").amount("wood") + inv(e, "A3").amount("wood") == 2
    assert len(ev(e, "trade")) == 1 and not ev(e, "trade_failed")
    bad = ev(e, "trade_invalid")
    assert len(bad) == 1 and bad[0]["agent"] == "A1" and "수락할 수 없음" in bad[0]["reason"]


# ---------------------------------------------------------------- 제안 즉시 검증 + 현재 보유량 표시
def test_offer_of_more_than_the_sender_holds_is_ignored_and_not_shown_to_the_partner():
    pol = CP(talks={"A1": [trade_talk("A2", "", {"A1": {"wood": 5}})]},
             replies={"A2": [{"text": "받을게", "accept": True, "end": True}]})
    e = eng(pol)
    inv(e, "A1").add("wood", 2)
    e.run_turn()
    bad = ev(e, "trade_invalid")
    assert len(bad) == 1 and bad[0]["agent"] == "A1" and "내걸 수 없음" in bad[0]["reason"]
    conv = ev(e, "conversation")[0]
    assert conv["trade"] is None and conv["trade_ok"] is None and not any(m.get("trade") for m in conv["messages"])
    a2_ctx = [c for who, c in pol.calls if who == "A2"][0]
    assert a2_ctx["pending_trade"] is None                      # 상대는 무시된 제안을 전혀 보지 못한다
    assert inv(e, "A1").amount("wood") == 2 and inv(e, "A2").amount("wood") == 0


def test_sender_gets_the_reason_and_current_holdings_and_can_fix_the_offer_in_the_same_conversation():
    pol = CP(talks={"A1": [trade_talk("A2", "", {"A1": {"wood": 5}})]},
             replies={"A2": [{"text": "얼마나?", "end": False}, {"text": "좋아", "accept": True, "end": True}],
                      "A1": [{"text": "그럼 2개", "trade": {"A1": {"wood": 2}}, "end": False}]})
    e = eng(pol)
    inv(e, "A1").add("wood", 2)
    e.run_turn()
    a1_ctx = [c for who, c in pol.calls if who == "A1"][0]
    assert "내걸 수 없음" in a1_ctx["rejected"] and a1_ctx["you_hold"]["wood"] == 2
    assert len(ev(e, "trade")) == 1 and not ev(e, "trade_failed")
    assert inv(e, "A1").amount("wood") == 0 and inv(e, "A2").amount("wood") == 2
    assert [c["rejected"] for who, c in pol.calls if who == "A1"][1:] == [None] * (len([1 for who, _ in pol.calls if who == "A1"]) - 1)


def test_reply_context_shows_live_holdings_after_earlier_trades_this_turn():
    """실제 로그의 실패 원인: 앞선 대화에서 이미 준 물건을 계획 때 숫자로 다시 약속했다."""
    pol = CP(talks={"A2": [trade_talk("A1", "", {"A1": {"fish": 2}})], "A3": [talk("A1")]},
             replies={"A1": [{"text": "받아", "accept": True, "end": True}, {"text": "", "end": True}]})
    e = eng(pol)
    inv(e, "A1").add("fish", 5)
    e.run_turn()
    seen = [c["you_hold"].get("fish", 0) for who, c in pol.calls if who == "A1"]
    assert seen[0] == 5 and seen[-1] == 3        # A1 이 받는 쪽: 첫 대화에서 A2 에게 2마리를 준 뒤 두 번째 대화에서는 3마리


def test_holdings_helper_lists_only_tradable_nonzero_items_with_live_values():
    from aiworld24.conversation import holdings
    e = eng(CP())
    a = e.world.agents["A1"]
    assert holdings(a) == {"berry": 6, "water": 6}
    a.inv.add("wood", 3)
    a.inv.equipment["pickaxe"] = 1
    assert holdings(a) == {"berry": 6, "water": 6, "wood": 3, "pickaxe": 1}


def test_free_chat_context_carries_live_holdings():
    from aiworld24.freechat import run_chat
    e = eng(CP())
    seen = []

    class P:
        def speak(self, eng, a, ctx):
            seen.append((a.id, ctx["you_hold"]))
            return {"text": "", "end": True}
    e.planner = P()
    run_chat(e, ["A1", "A2"], ["A1", "A2"], "facility", {}, lambda sp, raw, entry: False)
    assert dict(seen)["A1"] == {"berry": 6, "water": 6}


def test_food_trade_preserves_expiry():
    pol = CP(talks={"A1": [trade_talk("A2", "", {"A1": {"berry": 2}})]},
             replies={"A2": [{"text": "ok", "accept": True, "end": True}]})
    e = eng(pol)
    inv(e, "A1").lots.clear()
    inv(e, "A1").add("berry", 2, expires=3)
    e.run_turn()
    assert inv(e, "A1").food_total() == 0
    assert sorted((l.qty, l.expires) for l in inv(e, "A2").lots) == [(2, 3), (6, 6)]


def test_equipment_can_be_traded():
    pol = CP(talks={"A1": [trade_talk("A2", "", {"A1": {"pickaxe": 1}, "A2": {"water": 2}})]},
             replies={"A2": [{"text": "ok", "accept": True, "end": True}]})
    e = eng(pol)
    inv(e, "A1").equipment["pickaxe"] = 1
    e.run_turn()
    assert inv(e, "A1").equipment["pickaxe"] == 0 and inv(e, "A2").equipment["pickaxe"] == 1


def test_invalid_trade_in_reply_is_ignored_and_reported():
    pol = CP(talks={"A1": [talk("A2")]}, replies={"A2": [{"text": "x", "trade": {"A2": {"gold": 1}}, "end": True}]})
    e = eng(pol)
    e.run_turn()
    assert ev(e, "trade_invalid") and not ev(e, "trade")


def test_trade_conserves_totals():
    pol = CP(talks={"A1": [trade_talk("A2", "", {"A1": {"water": 2, "wood": 1}, "A2": {"stone": 2}})]},
             replies={"A2": [{"text": "ok", "accept": True, "end": True}]})
    e = eng(pol)
    inv(e, "A1").add("wood", 1)
    inv(e, "A2").add("stone", 2)
    kinds = ("water", "wood", "stone")
    before = {k: sum(inv(e, a).amount(k) for a in e.world.agents) for k in kinds}
    e.run_turn()
    assert before == {k: sum(inv(e, a).amount(k) for a in e.world.agents) for k in kinds}


def test_conversation_reproducible():
    def build():
        return eng(CP(talks={"A1": [trade_talk("A2", "", {"A1": {"water": 1}})]},
                      default={"text": "응", "accept": True}), seed=3, max_turns=4)
    e1, e2 = build(), build()
    e1.run()
    e2.run()
    assert e1.events == e2.events
