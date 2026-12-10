"""라운드 협상(사용자 결정): 동행분배협상. 총 3제안, 1번째는 최초 제안자, 2·3번째는 매번 독립 랜덤 구성원."""
import pytest

from aiworld24.config import load_config
from aiworld24.engine import Engine
from aiworld24.negotiation import EXHAUSTED, NO_VALID, DEAD, floor_split, negotiate_rounds

M = ["A1", "A2", "A3"]


class RP:
    """offers: {agent: [분배표|None|callable,...]}. votes: {agent: bool|callable(alloc)}."""

    def __init__(self, offers=None, votes=None):
        self.offers = {k: list(v) for k, v in (offers or {}).items()}
        self.votes = votes or {}
        self.offer_calls, self.respond_calls = [], []

    def plan(self, eng, a):
        return {"type": "wait"}

    def offer(self, eng, a, ctx):
        self.offer_calls.append((a.id, ctx["round"], ctx))
        q = self.offers.get(a.id)
        if not q:
            return None
        x = q.pop(0)
        return x(ctx) if callable(x) else x

    def respond(self, eng, a, ctx, alloc, proposer):
        self.respond_calls.append((a.id, ctx["round"], proposer))
        v = self.votes.get(a.id, True)
        return v(alloc) if callable(v) else v


def mk(pol, seed=0, members=M):
    e = Engine(load_config(), pol, seed)
    e.world.turn = 1
    return e


def alloc(a, b, c):
    return {"A1": a, "A2": b, "A3": c}


def run(e, total=5, first="A1", members=M):
    return negotiate_rounds(e, members, total, first, {"kind": "shortage", "group": "G1-1", "resource": "wood"})


def ev(e, t):
    return [x for x in e.events if x["type"] == t]


# ---------------------------------------------------------------- 진행
def test_first_round_proposer_is_the_original_group_proposer_and_unanimous_accept_ends_it():
    pol = RP({"A2": [alloc(1, 3, 1)]})
    e = mk(pol)
    r = run(e, first="A2")
    assert r["ok"] and r["allocation"] == alloc(1, 3, 1) and r["rounds"] == 1 and r["proposals"] == 1
    assert pol.offer_calls[0][:2] == ("A2", 1)
    assert sorted(a for a, _, _ in pol.respond_calls) == M                 # 제안자 포함 전원이 응답


def test_rejection_moves_to_next_round_with_a_random_member_up_to_three_proposals():
    pol = RP(offers={m: [alloc(5, 0, 0), alloc(0, 5, 0), alloc(0, 0, 5)] for m in M}, votes={m: False for m in M})
    e = mk(pol)
    r = run(e)
    assert not r["ok"] and r["rounds"] == 3 and r["proposals"] == 3 and r["reason"] == EXHAUSTED
    assert [c[1] for c in pol.offer_calls] == [1, 2, 3] and pol.offer_calls[0][0] == "A1"
    votes = ev(e, "allocation_vote")
    assert [v["round"] for v in votes] == [1, 2, 3] and not any(v["ok"] for v in votes)
    assert not [x for x in e.events if x["type"] == "allocation_vote" and x["round"] > 3]


def test_success_in_round_two_or_three_stops_further_rounds():
    pol = RP(offers={m: [alloc(5, 0, 0), alloc(2, 2, 1), alloc(1, 1, 3)] for m in M},
             votes={"A2": lambda al: al["A2"] >= 2})
    e = mk(pol, seed=1)
    r = run(e)
    assert r["ok"] and r["rounds"] in (2, 3) and r["allocation"]["A2"] >= 2
    assert len(ev(e, "allocation_vote")) == r["rounds"]


def test_round_two_and_three_proposers_are_independent_random_draws_with_repeats_allowed():
    firsts, same, repeat_of_first = set(), 0, 0
    for seed in range(60):
        pol = RP(offers={m: [alloc(5, 0, 0)] * 3 for m in M}, votes={m: False for m in M})
        run(mk(pol, seed))
        who = [c[0] for c in pol.offer_calls]
        assert who[0] == "A1"
        firsts.add(who[1])
        same += who[1] == who[2]                    # 2·3라운드가 같은 사람일 수 있다
        repeat_of_first += who[1] == "A1"           # 최초 제안자가 다시 제안할 수도 있다
    assert firsts == set(M) and same > 0 and repeat_of_first > 0


def test_proposer_sequence_is_seed_reproducible():
    def seq(seed):
        pol = RP(offers={m: [alloc(5, 0, 0)] * 3 for m in M}, votes={m: False for m in M})
        e = mk(pol, seed)
        run(e)
        return [c[0] for c in pol.offer_calls], e.rng.log
    assert seq(5) == seq(5)


# ---------------------------------------------------------------- 제안 소진
def test_passing_or_invalid_proposal_still_uses_up_the_round():
    pol = RP(offers={"A1": [None], "A2": [{"A1": 9, "A2": 9, "A3": 9}], "A3": [alloc(1, 1, 3)]})
    e = mk(pol, seed=2)
    r = run(e)
    assert r["rounds"] == 3 and r["proposals"] <= 1
    assert ev(e, "round_pass")[0]["agent"] == "A1" and ev(e, "round_pass")[0]["round"] == 1


def test_nobody_ever_proposes_is_no_valid_allocation():
    e = mk(RP())
    r = run(e)
    assert not r["ok"] and r["reason"] == NO_VALID and r["rounds"] == 3 and r["proposals"] == 0
    assert len(ev(e, "round_pass")) == 3


@pytest.mark.parametrize("bad", [{"A1": 6, "A2": 0, "A3": 0}, {"A1": 5}, {"A1": -1, "A2": 6, "A3": 0},
                                 {"A1": 2.5, "A2": 2.5, "A3": 0}])
def test_invalid_allocations_are_rejected_with_notice(bad):
    pol = RP(offers={m: [bad] for m in M})
    e = mk(pol)
    r = run(e)
    assert not r["ok"] and r["reason"] == NO_VALID
    assert ev(e, "allocation_invalid") and any(n["kind"] == "allocation_invalid" for n in e.notices["A1"])


def test_dead_member_fails_immediately_without_asking():
    pol = RP({"A1": [alloc(2, 2, 1)]})
    e = mk(pol)
    e.world.agents["A3"].alive = False
    r = run(e)
    assert r["reason"] == DEAD and pol.offer_calls == []


def test_missing_vote_counts_as_reject():
    pol = RP({"A1": [alloc(2, 2, 1)]}, votes={"A2": None})
    assert not run(mk(pol))["ok"]


# ---------------------------------------------------------------- 실패 시 N분할·나머지 버림
@pytest.mark.parametrize("total,n,each,left", [(5, 3, 1, 2), (7, 3, 2, 1), (4, 2, 2, 0), (5, 6, 0, 5), (1, 2, 0, 1)])
def test_floor_split_discards_remainder(total, n, each, left):
    members = [f"A{i}" for i in range(1, n + 1)]
    out = floor_split(members, total)
    assert set(out.values()) == {each} and total - sum(out.values()) == left


# ---------------------------------------------------------------- HP 공개 / 로그 / 공개 범위
def test_exact_hp_is_revealed_at_the_start_of_the_negotiation():
    pol = RP({"A1": [alloc(2, 2, 1)]})
    e = mk(pol)
    e.world.agents["A2"].hp = 12
    run(e)
    assert ev(e, "hp_known")[0]["hp"]["A2"] == 12 and ev(e, "hp_known")[0]["context"] == "shortage"
    assert [n["hp"] for n in e.notices["A1"] if n["kind"] == "hp_known" and n["of"] == "A2"] == [12]
    assert pol.offer_calls[0][2]["member_hp"]["A2"] == 12


def test_offer_context_describes_round_history_and_remaining_rounds():
    pol = RP(offers={m: [alloc(5, 0, 0), alloc(0, 5, 0), alloc(0, 0, 5)] for m in M}, votes={m: False for m in M})
    run(mk(pol))
    c1, c2, c3 = pol.offer_calls[0][2], pol.offer_calls[1][2], pol.offer_calls[2][2]
    assert (c1["round"], c1["rounds_left"], c1["rounds_total"]) == (1, 2, 3) and c1["history"] == []
    assert c3["rounds_left"] == 0 and len(c3["history"]) == 2 and c3["history"][0]["allocation"] == alloc(5, 0, 0)
    assert c2["total"] == 5 and c2["kind"] == "shortage" and c2["group"] == "G1-1"


def test_results_notified_only_to_members_and_logged_with_format():
    pol = RP({"A1": [alloc(2, 2, 1)]})
    e = mk(pol)
    run(e)
    end = ev(e, "negotiation_end")[0]
    assert end["format"] == "rounds" and end["ok"] and end["context"] == "shortage" and end["group"] == "G1-1"
    assert all(any(n["kind"] == "negotiation" for n in e.notices[m]) for m in M)
    assert not e.notices["A4"]
