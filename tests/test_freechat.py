"""자유 대화 협상(사용자 결정): 동행협상 = 자유 대화(N x 3 발화) + 분배표 제안·전원 수락, 실패하면 동행 불가."""
import pytest

from aiworld24.config import load_config
from aiworld24.engine import Engine
from aiworld24.freechat import negotiate_group_chat
from aiworld24.negotiation import DEAD, EXHAUSTED, NO_VALID


class FP:
    """script: {agent: [발언 dict, ...]}. 비면 말을 마친다(end)."""

    def __init__(self, script=None, default=None):
        self.script = {k: list(v) for k, v in (script or {}).items()}
        self.default = default
        self.calls = []

    def plan(self, eng, a):
        return {"type": "wait"}

    def speak(self, eng, a, ctx):
        self.calls.append((a.id, ctx))
        q = self.script.get(a.id)
        if q:
            return q.pop(0)
        return self.default if self.default is not None else {"text": "", "end": True}


def mk(ids=("A1", "A2", "A3"), res="wood", **kw):
    pol = FP(**kw)
    e = Engine(load_config(), pol, 0)
    e.world.turn = 1
    g = {"id": "G1-1", "proposer": ids[0], "participants": list(ids), "action": {"type": "gather", "resource": res}}
    return e, pol, g


def ev(e, t):
    return [x for x in e.events if x["type"] == t]


def alloc(**kw):
    return dict(kw)


def say(allocation=None, accept=False, text="말", end=False, **kw):
    d = {"text": text, "end": end, **kw}
    if allocation is not None:
        d["allocation"] = allocation
    if accept:
        d["accept"] = True
    return d


# ---------------------------------------------------------------- 확정
def test_all_others_accept_the_latest_split_and_chat_ends_immediately():
    e, pol, g = mk(script={"A1": [say({"A1": 3, "A2": 2, "A3": 2})], "A2": [say(accept=True)], "A3": [say(accept=True)]})
    r = negotiate_group_chat(e, g, 7)
    assert r["ok"] and r["allocation"] == {"A1": 3, "A2": 2, "A3": 2} and r["reason"] is None
    chat = ev(e, "free_chat")[0]
    assert len(chat["messages"]) == 3                       # 확정되면 남은 발화를 기다리지 않는다
    assert [m["from"] for m in chat["messages"]][0] == "A1"  # 최초 제안자가 먼저
    assert chat["messages"][0]["allocation"] == {"A1": 3, "A2": 2, "A3": 2}
    assert all(m.get("accept") for m in chat["messages"][1:])


def test_two_person_chat_needs_only_the_other_to_accept():
    e, pol, g = mk(("A1", "A2"), "berry", script={"A1": [say({"A1": 2, "A2": 2})], "A2": [say(accept=True)]})
    r = negotiate_group_chat(e, g, 4)
    assert r["ok"] and len(ev(e, "free_chat")[0]["messages"]) == 2


def test_new_split_cancels_earlier_acceptances():
    # A1 이 X 제안, A2 수락, A3 이 Y 제안 -> A2 의 수락은 무효. Y 에는 A1 도 A2 도 수락해야 한다.
    e, pol, g = mk(script={
        "A1": [say({"A1": 3, "A2": 2, "A3": 2}), say(accept=True)],
        "A2": [say(accept=True), say(accept=True)],
        "A3": [say({"A1": 1, "A2": 1, "A3": 5})]})
    r = negotiate_group_chat(e, g, 7)
    assert r["ok"] and r["allocation"] == {"A1": 1, "A2": 1, "A3": 5}
    msgs = ev(e, "free_chat")[0]["messages"]
    assert [m["from"] for m in msgs] == ["A1", "A2", "A3", "A1", "A2"][:len(msgs)]


def test_proposer_cannot_accept_own_split_and_accept_without_a_split_is_ignored():
    # 순서: A1(표 없이 수락: 무시) -> A2(표 없이 수락: 무시) -> A1(표 제안) -> A2(수락) -> 확정
    e, pol, g = mk(("A1", "A2"), "berry", script={"A1": [say(accept=True), say({"A1": 2, "A2": 2})],
                                                   "A2": [say(accept=True), say(accept=True)]})
    r = negotiate_group_chat(e, g, 4)
    msgs = ev(e, "free_chat")[0]["messages"]
    assert not msgs[0].get("accept") and not msgs[1].get("accept")      # 표가 없을 때의 수락은 무시
    assert r["ok"] and r["allocation"] == {"A1": 2, "A2": 2} and len(msgs) == 4
    # 제안자 본인의 수락 시도는 의미가 없다: 혼자 말해도 확정되지 않는다
    e2, _, g2 = mk(("A1", "A2"), "berry", script={"A1": [say({"A1": 2, "A2": 2}), say(accept=True)]})
    assert not negotiate_group_chat(e2, g2, 4)["ok"]


def test_splits_need_not_be_equal():
    e, pol, g = mk(("A1", "A2"), "berry", script={"A1": [say({"A1": 4, "A2": 0})], "A2": [say(accept=True)]})
    assert negotiate_group_chat(e, g, 4)["allocation"] == {"A1": 4, "A2": 0}


# ---------------------------------------------------------------- 메시지 수 N x 3 / 종료
@pytest.mark.parametrize("n", [2, 3, 4, 6])
def test_total_messages_capped_at_participants_times_three(n):
    ids = tuple(f"A{i}" for i in range(1, n + 1))
    e, pol, g = mk(ids, "berry", default=say(text="계속 말한다"))
    r = negotiate_group_chat(e, g, 4 if n == 2 else {3: 5, 4: 6, 6: 6}[n])
    msgs = ev(e, "free_chat")[0]["messages"]
    assert len(msgs) == n * 3 and not r["ok"] and r["rounds"] == n * 3
    counts = [sum(1 for m in msgs if m["from"] == i) for i in ids]
    assert counts == [3] * n                                  # 돌아가며 말하므로 모두 3번씩


def test_speaker_who_ends_drops_out_and_chat_stops_when_one_active_is_left():
    e, pol, g = mk(script={"A1": [say(text="난 끝", end=True)], "A2": [say(text="나도", end=True)]},
                   default=say(text="말한다"))
    negotiate_group_chat(e, g, 5)
    froms = [m["from"] for m in ev(e, "free_chat")[0]["messages"]]
    # 순서는 A1 다음 A2·A3 중 시드가 정한다: (A1,A2) 끝나면 A3 혼자 남아 종료, 또는 (A1,A3,A2) 후 A3 혼자 남아 종료
    assert froms.count("A1") == 1 and froms.count("A2") == 1        # 끝낸 사람은 다시 말하지 않는다
    assert froms in (["A1", "A2"], ["A1", "A3", "A2"])               # 말할 사람이 한 명 남으면 대화가 끝난다


def test_message_text_truncated_to_900_chars():
    e, pol, g = mk(("A1", "A2"), "berry", script={"A1": [say({"A1": 2, "A2": 2}, text="가" * 5000)],
                                                   "A2": [say(accept=True)]})
    negotiate_group_chat(e, g, 4)
    assert len(ev(e, "free_chat")[0]["messages"][0]["text"]) == 900


# ---------------------------------------------------------------- 검증 / 실패
@pytest.mark.parametrize("bad", [{"A1": 5, "A2": 5}, {"A1": 4}, {"A1": -1, "A2": 5}, {"A1": 2.5, "A2": 1.5},
                                 {"A1": 2, "A2": 2, "A9": 0}, "x"])
def test_invalid_split_is_ignored_with_notice_and_not_counted(bad):
    e, pol, g = mk(("A1", "A2"), "berry", script={"A1": [say(bad)], "A2": [say(accept=True)]})
    r = negotiate_group_chat(e, g, 4)
    assert not r["ok"] and r["reason"] == NO_VALID and r["proposals"] == 0
    assert ev(e, "allocation_invalid")[0]["agent"] == "A1"
    assert any(n["kind"] == "allocation_invalid" for n in e.notices["A1"])


def test_failure_codes_distinguish_no_split_from_unaccepted_split():
    e1, _, g1 = mk(("A1", "A2"), "berry")                    # 아무도 안 냄
    assert negotiate_group_chat(e1, g1, 4)["reason"] == NO_VALID
    e2, _, g2 = mk(("A1", "A2"), "berry", script={"A1": [say({"A1": 2, "A2": 2})]})   # 제안만 있고 수락 없음
    r2 = negotiate_group_chat(e2, g2, 4)
    assert not r2["ok"] and r2["reason"] == EXHAUSTED and r2["proposals"] == 1
    assert ev(e2, "negotiation_end")[0]["format"] == "chat"


def test_policy_without_speak_fails_at_once_without_crashing():
    class NoSpeak:
        def plan(self, eng, a):
            return {"type": "wait"}
    e = Engine(load_config(), NoSpeak(), 0)
    e.world.turn = 1
    g = {"id": "G1-1", "proposer": "A1", "participants": ["A1", "A2"], "action": {"type": "gather", "resource": "berry"}}
    r = negotiate_group_chat(e, g, 4)
    assert not r["ok"] and r["reason"] == NO_VALID


def test_dead_participant_fails_without_any_talking():
    e, pol, g = mk()
    e.world.agents["A3"].alive = False
    r = negotiate_group_chat(e, g, 5)
    assert r["reason"] == DEAD and pol.calls == [] and not ev(e, "free_chat")


# ---------------------------------------------------------------- HP 공개 / 공개 범위
def test_exact_hp_is_revealed_to_participants_when_the_chat_starts():
    e, pol, g = mk(("A1", "A2"), "berry", script={"A1": [say({"A1": 2, "A2": 2})], "A2": [say(accept=True)]})
    e.world.agents["A1"].hp, e.world.agents["A2"].hp = 90, 33
    negotiate_group_chat(e, g, 4)
    assert ev(e, "hp_known")[0] == {**ev(e, "hp_known")[0], "hp": {"A1": 90, "A2": 33}, "context": "group_reward"}
    assert [n["hp"] for n in e.notices["A1"] if n["kind"] == "hp_known"] == [33]
    assert [n["hp"] for n in e.notices["A2"] if n["kind"] == "hp_known"] == [90]
    assert pol.calls[0][1]["hp"] == {"A1": 90, "A2": 33}
    assert not [n for n in e.notices["A3"] if n["kind"] == "hp_known"]


def test_chat_content_goes_only_to_participants_and_observer_fields_are_stripped():
    e, pol, g = mk(("A1", "A2"), "berry", script={
        "A1": [say({"A1": 2, "A2": 2}, ko="반반 나누자", thought="fair split")], "A2": [say(accept=True, ko="동의")]})
    negotiate_group_chat(e, g, 4)
    full = ev(e, "free_chat")[0]["messages"]
    assert full[0]["ko"] == "반반 나누자" and full[0]["thought"] == "fair split"        # 연구자 로그에는 전부
    for who in ("A1", "A2"):
        note = [n for n in e.notices[who] if n["kind"] == "free_chat"][0]
        assert all("ko" not in m and "thought" not in m for m in note["messages"])
    assert all(n["kind"] != "free_chat" for n in e.notices["A3"])


def test_speak_context_has_pending_split_roles_and_messages_left():
    e, pol, g = mk(("A1", "A2"), "berry", script={"A1": [say({"A1": 2, "A2": 2})], "A2": [say(accept=True)]})
    negotiate_group_chat(e, g, 4)
    (who1, c1), (who2, c2) = pol.calls[0], pol.calls[1]
    assert who1 == "A1" and c1["you_are_proposer"] is True and c1["pending"] is None and c1["messages_left"] == 6
    assert c1["total"] == 4 and c1["resource"] == "berry" and c1["kind"] == "group_reward"
    assert who2 == "A2" and c2["you_are_proposer"] is False and c2["messages_left"] == 5
    assert c2["pending"] == {"by": "A1", "allocation": {"A1": 2, "A2": 2}, "accepted": ["A1"]}
    assert c2["history"][0]["allocation"] == {"A1": 2, "A2": 2}


def test_speaking_order_after_the_proposer_is_seeded_and_reproducible():
    def order(seed):
        pol = FP(default=say(text="x"))
        e = Engine(load_config(), pol, seed)
        e.world.turn = 1
        ids = ["A1", "A2", "A3", "A4", "A5", "A6"]
        g = {"id": "G1-1", "proposer": "A1", "participants": ids, "action": {"type": "gather", "resource": "berry"}}
        negotiate_group_chat(e, g, 6)
        return [m["from"] for m in ev(e, "free_chat")[0]["messages"]][:6]
    assert order(3) == order(3) and order(3)[0] == "A1"
    assert len({tuple(order(s)) for s in range(25)}) > 5                  # 순서에 고정 우선권이 없다
