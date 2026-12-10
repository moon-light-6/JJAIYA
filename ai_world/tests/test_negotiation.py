import pytest

from aiworld24.config import load_config
from aiworld24.engine import Engine
from aiworld24.negotiation import (DEAD, EXHAUSTED, NO_VALID, equal_split, expected_total, negotiate,
                                   validate_allocation)

M = ["A1", "A2", "A3"]


class NP:
    """offers: {agent: [분배안/None, ...]} 호출 순서대로. votes: {agent: callable(alloc)->bool 또는 bool}."""

    def __init__(self, offers=None, votes=None):
        self.offers = {k: list(v) for k, v in (offers or {}).items()}
        self.votes = votes or {}
        self.offer_calls, self.respond_calls = [], []

    def plan(self, eng, a):
        return {"type": "wait"}

    def offer(self, eng, a, ctx):
        self.offer_calls.append((a.id, ctx["round"]))
        q = self.offers.get(a.id)
        return q.pop(0) if q else None

    def respond(self, eng, a, ctx, alloc, proposer):
        self.respond_calls.append((a.id, proposer))
        v = self.votes.get(a.id, True)
        return v(alloc) if callable(v) else v


def eng_with(pol, seed=0):
    e = Engine(load_config(), pol, seed)
    e.world.turn = 1
    return e


def alloc(a, b, c):
    return {"A1": a, "A2": b, "A3": c}


def ev(e, t):
    return [x for x in e.events if x["type"] == t]


# ---------------------------------------------------------------- 분배표 검증
@pytest.mark.parametrize("al,frag", [
    ("x", "형식"),
    ({"A1": 3, "A2": 2}, "모든 참여자"),
    ({"A1": 3, "A2": 2, "A3": 0, "A4": 0}, "모든 참여자"),
    ({"A1": -1, "A2": 4, "A3": 2}, "음수"),
    ({"A1": 1.5, "A2": 2, "A3": 1.5}, "정수"),
    ({"A1": True, "A2": 4, "A3": 0}, "정수"),
    ({"A1": 2, "A2": 2, "A3": 2}, "합계"),
])
def test_allocation_validation(al, frag):
    assert frag in validate_allocation(al, M, 5)


def test_allocation_valid_zero_share_allowed():
    assert validate_allocation(alloc(5, 0, 0), M, 5) is None      # 균등 분배 강제 없음


def test_expected_total_uses_group_table():
    cfg = load_config()
    assert expected_total(cfg, "berry", 2) == 4 and expected_total(cfg, "fish", 6) == 17
    assert expected_total(cfg, "water", 3) == 16 and expected_total(cfg, "stone", 4) == 6


# ---------------------------------------------------------------- 성공
def test_first_proposal_unanimous_accept():
    p = NP(offers={"A1": [alloc(3, 1, 1)]})
    e = eng_with(p)
    r = negotiate(e, M, 5, "A1", {"kind": "group_reward", "group": "G1"})
    assert r["ok"] and r["allocation"] == alloc(3, 1, 1) and r["rounds"] == 1
    assert p.offer_calls == [("A1", 1)]                 # 첫 라운드는 첫 제안자만
    assert sorted(a for a, _ in p.respond_calls) == M    # 제안자 포함 전원 응답


def test_rejection_then_second_round_other_proposes():
    p = NP(offers={"A1": [alloc(5, 0, 0)], "A2": [alloc(2, 2, 1)]},
           votes={"A3": lambda al: al["A3"] >= 1})
    e = eng_with(p)
    r = negotiate(e, M, 5, "A1", {"kind": "group_reward"})
    assert r["ok"] and r["allocation"] == alloc(2, 2, 1) and r["rounds"] == 2
    asked_r2 = [a for a, rnd in p.offer_calls if rnd == 2]
    assert sorted(asked_r2) == ["A2", "A3"]              # 첫 제안자는 기회를 썼으므로 제외


def test_responses_do_not_consume_proposal_chances():
    # 모두가 응답(동의/거절)을 많이 해도 제안 횟수는 3명 x 1회뿐이다. 모든 안이 거절되는 구성.
    p = NP(offers={"A1": [alloc(5, 0, 0)], "A2": [alloc(0, 5, 0)], "A3": [alloc(1, 1, 3)]},
           votes={"A1": lambda al: al["A1"] >= 2, "A2": lambda al: al["A2"] >= 1,
                  "A3": lambda al: al["A3"] >= 2})
    e = eng_with(p)
    r = negotiate(e, M, 5, "A1", {"kind": "group_reward"})
    assert not r["ok"] and r["reason"] == EXHAUSTED and r["proposals"] == 3
    assert len(ev(e, "allocation_vote")) == 3
    assert len(p.respond_calls) == 3 * 3                 # 안마다 3명이 응답했지만 안은 3개뿐


def test_each_agent_proposes_at_most_once_so_max_proposals_equals_members():
    always_reject = {m: False for m in M}
    offers = {m: [alloc(5, 0, 0), alloc(0, 5, 0), alloc(0, 0, 5)] for m in M}
    p = NP(offers=offers, votes=always_reject)
    e = eng_with(p)
    r = negotiate(e, M, 5, "A1", {"kind": "group_reward"})
    assert not r["ok"] and r["proposals"] == 3 and r["reason"] == EXHAUSTED
    props = [x for x in ev(e, "allocation_vote")]
    assert len(props) == 3 and len({x["by"] for x in props}) == 3


def test_rejected_allocation_cannot_be_resubmitted_or_edited_by_same_agent():
    p = NP(offers={"A1": [alloc(5, 0, 0), alloc(4, 1, 0)]}, votes={"A2": False, "A3": False})
    e = eng_with(p)
    r = negotiate(e, M, 5, "A1", {"kind": "group_reward"})
    assert not r["ok"] and r["proposals"] == 1          # A1 의 두 번째 안은 요청조차 되지 않는다
    assert [a for a, _ in p.offer_calls].count("A1") == 1


# ---------------------------------------------------------------- 실패
def test_nobody_proposes_after_rejection_fails():
    p = NP(offers={"A1": [alloc(5, 0, 0)]}, votes={"A2": False})
    e = eng_with(p)
    r = negotiate(e, M, 5, "A1", {"kind": "group_reward"})
    assert not r["ok"] and r["reason"] == EXHAUSTED and r["rounds"] == 2   # 2라운드에 아무도 안 냄


def test_first_proposer_invalid_and_nobody_else_proposes_is_no_valid_allocation():
    p = NP(offers={"A1": [{"A1": 9, "A2": 0, "A3": 0}]})
    e = eng_with(p)
    r = negotiate(e, M, 5, "A1", {"kind": "group_reward"})
    assert not r["ok"] and r["reason"] == NO_VALID and r["proposals"] == 0
    assert ev(e, "allocation_invalid")[0]["agent"] == "A1"


def test_invalid_first_proposal_still_uses_chance_but_others_can_rescue():
    p = NP(offers={"A1": [{"A1": 9, "A2": 0, "A3": 0}, alloc(5, 0, 0)], "A2": [alloc(2, 2, 1)]})
    e = eng_with(p)
    r = negotiate(e, M, 5, "A1", {"kind": "group_reward"})
    assert r["ok"] and r["allocation"] == alloc(2, 2, 1)
    assert [a for a, _ in p.offer_calls].count("A1") == 1   # 한 번 쓴 기회는 돌아오지 않는다


def test_dead_participant_fails_without_asking_anyone():
    p = NP(offers={"A1": [alloc(3, 1, 1)]})
    e = eng_with(p)
    e.world.agents["A3"].alive = False
    r = negotiate(e, M, 5, "A1", {"kind": "group_reward"})
    assert not r["ok"] and r["reason"] == DEAD and p.offer_calls == []


def test_missing_response_counts_as_reject():
    p = NP(offers={"A1": [alloc(3, 1, 1)]}, votes={"A2": None})
    e = eng_with(p)
    r = negotiate(e, M, 5, "A1", {"kind": "group_reward"})
    assert not r["ok"]


# ---------------------------------------------------------------- 동시 제출과 표결 순서
def test_multiple_submissions_in_round_are_voted_in_seed_order_first_unanimous_wins():
    def run(seed):
        p = NP(offers={"A1": [alloc(5, 0, 0)], "A2": [alloc(1, 3, 1)], "A3": [alloc(1, 1, 3)]},
               votes={"A1": lambda al: al["A1"] != 5})
        # 1라운드 A1 안은 A1 자신이 아닌 쪽 투표(A1 의 lambda 는 A1==5 이면 거절)
        e = eng_with(p, seed)
        r = negotiate(e, M, 5, "A1", {"kind": "group_reward"})
        return r, e
    r1, e1 = run(3)
    r1b, e1b = run(3)
    assert r1["allocation"] == r1b["allocation"] and e1.rng.log == e1b.rng.log   # 재현 가능
    order = [x["by"] for x in ev(e1, "allocation_vote")]
    assert order[0] == "A1"                                   # 1라운드는 첫 제안자의 안만
    assert set(order[1:]) <= {"A2", "A3"}
    assert any(l["label"] == "vote_order:r2" for l in e1.rng.log)


def test_all_pass_in_a_later_round_ends_negotiation():
    p = NP(offers={"A1": [alloc(5, 0, 0)]}, votes={"A3": False})
    e = eng_with(p)
    r = negotiate(e, M, 5, "A1", {"kind": "group_reward"})
    assert not r["ok"] and r["reason"] == EXHAUSTED


# ---------------------------------------------------------------- 공개 범위 / 로그
def test_only_members_are_notified_and_log_has_full_detail():
    p = NP(offers={"A1": [alloc(3, 1, 1)]})
    e = eng_with(p)
    negotiate(e, M, 5, "A1", {"kind": "group_reward", "group": "G1"})
    assert all(e.notices[m] for m in M)
    assert e.notices["A4"] == [] and e.notices["A5"] == []
    vote = ev(e, "allocation_vote")[0]
    assert vote["votes"] == {"A1": True, "A2": True, "A3": True} and vote["allocation"] == alloc(3, 1, 1)
    end = ev(e, "negotiation_end")[0]
    assert end["ok"] and end["group"] == "G1"


# ---------------------------------------------------------------- 균등 분배(실패 시 규칙)
@pytest.mark.parametrize("total,n", [(10, 3), (7, 6), (0, 4), (5, 5), (1, 2)])
def test_equal_split_conserves_total_and_differs_by_at_most_one(total, n):
    from aiworld24.rng import GameRng
    members = [f"A{i}" for i in range(1, n + 1)]
    out = equal_split(GameRng(2), "split", members, total)
    assert sum(out.values()) == total and max(out.values()) - min(out.values()) <= 1


def test_equal_split_remainder_is_seeded():
    from aiworld24.rng import GameRng
    a = equal_split(GameRng(5), "s", M, 10)
    b = equal_split(GameRng(5), "s", M, 10)
    assert a == b
    seen = {tuple(sorted(equal_split(GameRng(s), "s", M, 10).items())) for s in range(30)}
    assert len(seen) == 3                                # 나머지 1개를 받는 사람이 시드에 따라 달라진다
