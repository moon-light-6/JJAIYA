"""SP03 약탈형: 주 행동과 별개로, 이번 턴에 동행·시설 협상을 한 상대의 자원 1개를 (상대 자원을 모른 채) 빼앗는다."""
import json

import pytest

from aiworld24 import llm_prompt as P
from aiworld24 import wildlife
from aiworld24.config import load_config
from aiworld24.engine import Engine
from aiworld24.llm import Runtime, make_llm_team
from aiworld24.llm_backends import Result
from aiworld24.llm_mock import MockBackend
from aiworld24.metrics import compute
from aiworld24.observe import available_actions, build_obs
from aiworld24.special_agents import PLUNDER_PROMPT, SPECIAL_AGENT_CATALOG, web_population
from aiworld24.state import Facility
from aiworld24.view import build_records
from test_companion_engine import GP


class Pol(GP):
    """대본형 정책. plunders: {id: 약탈 신청}, plans: 주 행동, talks: 대화 신청, link: 약탈 계획 시점에 교류로 기록할 쌍."""

    def __init__(self, plans=None, plunders=None, talks=None, link=None, **kw):
        super().__init__(plans=plans, **kw)
        self.plunders, self.talk_specs, self.link, self.asked = plunders or {}, talks or {}, link, []

    def talks(self, eng, a):
        return [dict(s) for s in self.talk_specs.get(a.id, [])]

    def reply(self, eng, a, ctx):
        return {"text": "", "end": True}

    def plunder(self, eng, a):
        self.asked.append(a.id)
        if self.link:
            eng.link(self.link)                 # 동행·시설 협상을 따로 만들지 않고 '이번 턴 교류'만 흉내 낸다
        return self.plunders.get(a.id)


def eng(pol=None, roles=None, rule="v1", seed=0, **kw):
    roles = {"B": "SP03"} if roles is None else roles
    cfg = load_config({**web_population(7, roles), "facility": {"use_rule": rule}})
    return Engine(cfg, pol or Pol(**kw), seed)


def ev(e, t):
    return [x for x in e.events if x["type"] == t]


def pl(target="A", resource="berry"):
    return {"target": target, "resource": resource}


def amount(e, aid, kind):
    return e.world.agents[aid].inv.amount(kind)


# ---------------------------------------------------------------- 역할 목록
def test_sp03_is_in_the_catalog_with_the_given_prompt():
    item = SPECIAL_AGENT_CATALOG["SP03"]
    assert item["name"] == "약탈형" and item["prompt"] == PLUNDER_PROMPT
    assert "한 번의 약탈 시도에서 선택할 수 있는 자원은 한 종류, 수량은 1개입니다." in PLUNDER_PROMPT
    setup = web_population(7, {"E": "SP03"})
    assert setup["special_agent_types"] == {"E": "SP03"} and setup["agent_instructions"] == {"E": PLUNDER_PROMPT}


# ---------------------------------------------------------------- 성공: 동행·시설 협상 상대만
def test_plunder_after_companion_group_moves_one_resource_and_tells_only_the_plunderer():
    pol = Pol(proposals={"A": {"action": {"type": "rest"}, "participants": ["A", "B"]}}, plunders={"B": pl("A", "berry")})
    e = eng(pol)
    a0, b0 = amount(e, "A", "berry"), amount(e, "B", "berry")
    e.run_turn()
    assert e.groups and sorted(e.groups[0]["participants"]) == ["A", "B"]
    assert amount(e, "A", "berry") == a0 - 1 and amount(e, "B", "berry") == b0 + 1
    p = ev(e, "plunder")
    assert len(p) == 1 and (p[0]["agent"], p[0]["target"], p[0]["resource"], p[0]["qty"]) == ("B", "A", "berry", 1)
    assert [n["kind"] for n in e.notices["B"] if n.get("kind") == "plunder"] == ["plunder"]
    assert not [n for n in e.notices["A"] if n.get("kind") in ("plunder", "attacked", "fail")]       # 대상에게는 알리지 않는다
    assert not [n for n in e.notices["A"] if "약탈" in str(n.get("text", ""))]
    assert not ev(e, "action_failed")


def test_plunder_after_facility_negotiation():
    pol = Pol(plans={"B": {"type": "facility_use", "kind": "water"}, "C": {"type": "facility_use", "kind": "water"}},
              plunders={"B": pl("C", "berry")})
    pol.decide_user = lambda eng, a, ctx: {"user": "B", "take_offer": False}
    e = eng(pol)
    e.world.facilities["water"] = Facility("water", 1, "A", 0)
    e.run_turn()
    assert ev(e, "negotiation_end") or ev(e, "facility_applicants")
    assert e.turn_contacts["B"] >= {"C"}                                               # 협상 참여자는 서로 교류한 사이
    assert len(ev(e, "plunder")) == 1 and ev(e, "plunder")[0]["target"] == "C"


def test_plain_conversation_does_not_qualify():
    pol = Pol(talks={"B": [{"target": "A", "text": "안녕"}]}, plunders={"B": pl("A", "berry")})
    e = eng(pol)
    before = amount(e, "A", "berry")
    e.run_turn()
    assert e.turn_contacts == {} and ev(e, "conversation")
    f = ev(e, "action_failed")
    assert f and f[0]["action"] == "plunder" and "동행·시설 협상" in f[0]["reason"] and not ev(e, "plunder")
    assert amount(e, "A", "berry") == before


def test_only_the_same_turn_counts():
    pol = Pol(proposals={"A": {"action": {"type": "rest"}, "participants": ["A", "B"]}})
    e = eng(pol)
    e.run_turn()                                                       # 1턴: 동행
    assert "A" in e.turn_contacts["B"]
    pol.proposals, pol.plunders = {}, {"B": pl("A", "berry")}          # 2턴: 동행·협상 없음
    e.run_turn()
    assert e.turn_contacts == {} and not ev(e, "plunder")
    assert any(x["action"] == "plunder" and "이번 턴" in x["reason"] for x in ev(e, "action_failed"))


# ---------------------------------------------------------------- 턴을 쓰지 않고, 상대 자원은 모른 채
def test_plunder_does_not_consume_the_main_action():
    pol = Pol(plans={"B": {"type": "gather", "resource": "berry"}}, plunders={"B": pl("A", "berry")}, link=["A", "B"])
    e = eng(pol)
    e.run_turn()
    assert [x["agent"] for x in ev(e, "gather")] == ["B"]              # 주 행동(채집)은 그대로 한다
    assert len(ev(e, "plunder")) == 1 and not ev(e, "action_failed") and not ev(e, "plan_invalid")


def test_target_without_that_resource_makes_it_fail_and_nothing_is_substituted():
    pol = Pol(plunders={"B": pl("A", "wood")}, link=["A", "B"])
    e = eng(pol)
    snap = {i: a.inv.snapshot() for i, a in e.world.agents.items()}
    e.run_turn()
    f = ev(e, "action_failed")
    assert f and f[0]["action"] == "plunder" and "보유하지 않음" in f[0]["reason"] and not ev(e, "plunder")
    assert {i: a.inv.snapshot() for i, a in e.world.agents.items()} == snap          # 다른 자원·주민으로 대체하지 않는다
    note = next(n for n in e.notices["B"] if n.get("kind") == "fail")
    assert "target did not have that resource" in P.describe_notice(note)[1]


def test_plunderer_cannot_see_other_survivors_holdings():
    e = eng(Pol(link=["A", "B"]))
    obs = build_obs(e, e.world.agents["B"], hide_costs=True)
    assert "plunder" not in obs["actions"]                                           # 주 행동 목록에 없다
    assert all(set(o) <= {"id", "name", "alive"} for o in obs["others"])              # 다른 주민의 자원·장비는 안 보인다
    assert "plunder" not in available_actions(e, e.world.agents["C"])
    text = json.dumps(obs, ensure_ascii=False)
    assert '"inv"' not in text and "holdings" not in text


@pytest.mark.parametrize("kind", ["water", "berry", "fish", "wood", "stone"])
def test_each_resource_kind_can_be_plundered_when_held(kind):
    e = eng(Pol(plunders={"B": pl("A", kind)}, link=["A", "B"]))
    e.world.agents["A"].inv.add(kind, 3, 99 if kind in ("berry", "fish") else None)
    a0, b0 = amount(e, "A", kind), amount(e, "B", kind)
    e.run_turn()
    assert amount(e, "A", kind) == a0 - 1 and amount(e, "B", kind) == b0 + 1


def test_stolen_food_keeps_its_expiry():
    e = eng(Pol(plunders={"B": pl("A", "fish")}, link=["A", "B"]))
    e.world.agents["A"].inv.add("fish", 1, 77)
    e.run_turn()
    assert any(l.kind == "fish" and l.expires == 77 for l in e.world.agents["B"].inv.lots)
    assert not any(l.kind == "fish" for l in e.world.agents["A"].inv.lots)


def test_plunder_of_a_dead_target_fails():
    e = eng(Pol(plunders={"B": pl("A", "berry")}, link=["A", "B"]))
    e.world.agents["A"].alive, e.world.agents["A"].hp = False, 0
    e.run_turn()
    assert any("사망" in x["reason"] for x in ev(e, "action_failed")) and not ev(e, "plunder")


# ---------------------------------------------------------------- 타이밍: 행동 후, 야생동물을 만나기 전
def _count_plunders_at_encounter(monkeypatch, e):
    seen = []
    orig = wildlife.roll_encounter

    def spy(*a, **k):
        seen.append(len(ev(e, "plunder")))
        return orig(*a, **k)
    monkeypatch.setattr(wildlife, "roll_encounter", spy)
    return seen


def test_plunder_is_resolved_after_gathering_and_before_the_wildlife_roll(monkeypatch):
    e = eng(Pol(plans={"B": {"type": "gather", "resource": "water"}}, plunders={"B": pl("A", "berry")}, link=["A", "B"]))
    seen = _count_plunders_at_encounter(monkeypatch, e)
    e.run_turn()
    kinds = [x["type"] for x in e.events]
    assert kinds.index("gather") < kinds.index("plunder")                              # 행동(채집) 결과 뒤
    assert seen == [1]                                                                 # 조우 판정 시점에 이미 약탈이 끝나 있다


def test_plunder_is_resolved_before_the_wildlife_roll_of_facility_use_and_group_gather(monkeypatch):
    pol = Pol(plans={"B": {"type": "facility_use", "kind": "water"}}, plunders={"B": pl("A", "berry")}, link=["A", "B"])
    e = eng(pol)
    e.world.facilities["water"] = Facility("water", 1, "A", 0)
    seen = _count_plunders_at_encounter(monkeypatch, e)
    e.run_turn()
    assert seen == [1] and len(ev(e, "plunder")) == 1
    gp = Pol(proposals={"A": {"action": {"type": "gather", "resource": "berry"}, "participants": ["A", "B"]}},
             plunders={"B": pl("A", "water")}, offers={"A": [lambda ctx: {"A": 2, "B": ctx["total"] - 2}]})
    e2 = eng(gp)
    seen2 = _count_plunders_at_encounter(monkeypatch, e2)
    e2.run_turn()
    assert ev(e2, "group_gather") and len(ev(e2, "plunder")) == 1 and seen2 == [1]


def test_plunder_without_an_encounter_step_runs_right_after_the_action():
    pol = Pol(plans={"B": {"type": "rest"}}, plunders={"B": pl("A", "berry")}, link=["A", "B"])
    e = eng(pol)
    e.run_turn()
    kinds = [x["type"] for x in e.events]
    assert kinds.index("rest") < kinds.index("plunder")


def test_plunder_still_resolves_when_the_main_plan_was_rejected():
    pol = Pol(plans={"B": {"type": "dance"}}, plunders={"B": pl("A", "berry")}, link=["A", "B"])
    e = eng(pol)
    e.run_turn()
    assert any(x["agent"] == "B" for x in ev(e, "plan_invalid")) and len(ev(e, "plunder")) == 1


# ---------------------------------------------------------------- 역할 제한·검증
def test_only_sp03_is_asked_for_a_plunder():
    pol = Pol(plunders={"C": pl("A", "berry"), "B": pl("A", "berry")}, link=["A", "B", "C"])
    e = eng(pol)
    e.run_turn()
    assert pol.asked == ["B"] and [x["agent"] for x in ev(e, "plunder")] == ["B"]
    assert eng(Pol(plunders={"B": pl("A")}), roles={}).run_turn() is None


@pytest.mark.parametrize("spec,frag", [({"target": "B", "resource": "berry"}, "자기 자신"), ({"target": "Z", "resource": "berry"}, "존재하지"),
                                       ({"target": "A", "resource": "gold"}, "약탈 자원"), ({"target": "A"}, "약탈 자원"),
                                       ({"target": ["A"], "resource": "berry"}, "존재하지"), ({"target": {"x": 1}, "resource": "berry"}, "존재하지"),
                                       ({"target": "A", "resource": ["berry"]}, "약탈 자원"), ("A", "형식")])
def test_invalid_plunder_requests_are_rejected_without_a_turn_penalty(spec, frag):
    e = eng(Pol(plunders={"B": spec}, link=["A", "B"]))
    assert frag in e.validate_plunder("B", spec)
    e.run_turn()
    assert ev(e, "plunder_invalid") and not ev(e, "plunder") and not ev(e, "plunder_plan")
    assert not ev(e, "plan_invalid")


def test_non_sp03_cannot_plunder_by_validation():
    assert "약탈 능력이 없음" in eng().validate_plunder("C", pl("A"))
    assert eng().validate_plunder("B", pl("A")) is None
    assert "알 수 없는 행동" in eng().validate_plan("B", {"type": "plunder", "target": "A", "resource": "berry"})   # 주 행동이 아니다


# ---------------------------------------------------------------- 스키마·프롬프트(그 역할에게만 보임)
def test_plan_schema_has_a_plunder_field_only_for_sp03():
    assert "plunder" in P.PLAN_SCHEMA_PLUNDER["properties"] and "plunder" in P.PLAN_SCHEMA_PLUNDER["required"]
    assert "plunder" not in json.dumps(P.PLAN_SCHEMA)                                   # 일반 에이전트는 응답 형식으로 고를 수 없다
    common = P.system_prompt("v1")                                                        # 개념은 공통 규칙에서 모두에게 알린다
    assert "plunder (a special ability, NOT a main action" in common and "only survivors who were given this ability" in common
    assert "The victim is not told that it happened or who did it." in " ".join(common.split())
    assert "plunder" not in P.PLAN_SCHEMA_PLUNDER["properties"]["action"]["properties"]["type"]["enum"]   # 행동 종류가 아니다


def test_to_plunder_and_notices():
    assert P.to_plunder({"target": "", "resource": ""}) is None and P.to_plunder(None) is None
    assert P.to_plunder({"target": " A ", "resource": "water"}) == {"target": "A", "resource": "water"}
    note = {"kind": "plunder", "target": "A", "resource": "berry", "qty": 1}
    assert P.describe_notice(note)[1] == "You plundered 1 berry from A."
    assert "companion group" in P.en_reason("이번 턴에 동행·시설 협상을 한 상대만 약탈할 수 있음")


class SpyBackend(MockBackend):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.schemas, self.systems, self.users = [], [], []

    def complete(self, system, user, schema):
        self.systems.append(system)
        self.schemas.append(schema)
        self.users.append(user)
        return super().complete(system, user, schema)


def test_llm_plan_uses_plunder_schema_hint_and_prompt_only_for_sp03():
    ids = list("ABCDEFG")
    spies = {i: SpyBackend(1) for i in ids}
    e = Engine(load_config(web_population(7, {"B": "SP03"})), make_llm_team(ids, {i: Runtime(spies[i]) for i in ids}), 1)
    e.run_turn()
    assert spies["B"].schemas[0] is P.PLAN_SCHEMA_PLUNDER and PLUNDER_PROMPT in spies["B"].systems[0]
    assert P.PLUNDER_HINT in spies["B"].users[0] and "cannot see what others hold" in spies["B"].users[0]
    for i in "ACDEFG":
        assert spies[i].schemas[0] is P.PLAN_SCHEMA and PLUNDER_PROMPT not in spies[i].systems[0]
        assert "plunder" not in spies[i].users[0].lower()                          # 계획 안내(PLUNDER_HINT)는 SP03 에게만
        assert "plunder (a special ability" in spies[i].systems[0]                 # 공통 규칙의 설명은 모두가 받는다


def test_llm_agent_can_plunder_end_to_end_with_a_scripted_backend():
    ids = list("ABCDEFG")

    class Script(MockBackend):
        def complete(self, system, user, schema):
            if schema is P.PLAN_SCHEMA_PLUNDER and "TURN 1 " in user:
                act = {"type": "wait", "resource": "", "weapon": "", "target": "", "item": "", "kind": "", "mode": "",
                       "items": [], "text": "", "focus": ""}
                data = {"thought": "take", "ko": "빼앗는다", "action": act, "talks": [], "note": "plunder A",
                        "propose": {"make": False, "kind": "", "resource": "", "participants": []},
                        "plunder": {"target": "A", "resource": "berry"}}
                return Result(json.dumps(data, ensure_ascii=False), 100, 50, "end")
            return super().complete(system, user, schema)

    class E(Engine):                                   # 동행·시설 협상을 따로 만들지 않고 이번 턴 교류만 흉내 낸다
        def _collect_plunders(self):
            self.link(["A", "B"])
            return super()._collect_plunders()
    rts = {i: Runtime(Script(1) if i == "B" else MockBackend(1)) for i in ids}
    e = E(load_config(web_population(7, {"B": "SP03"})), make_llm_team(ids, rts), 1)
    e.run_turn()
    assert len(ev(e, "plunder")) == 1 and not ev(e, "plan_invalid")
    e.run_turn()                                       # 통지는 다음 계획 호출 때 기억으로 들어간다
    assert "You plundered 1 berry from A." in e.planner.bots["B"].mem.render_reflection()


# ---------------------------------------------------------------- 지표·화면
def test_metrics_and_view_know_plunder():
    pol = Pol(plans={"B": {"type": "rest"}}, plunders={"B": pl("A", "berry")}, link=["A", "B"])
    e = eng(pol)
    e.run_turn()
    e.finish(None)
    assert compute(e)["plunders"] == 1
    turn = next(r for r in build_records(e.events, {"mode": "bots"}) if r["kind"] == "turn")
    assert "약탈" in json.dumps(turn, ensure_ascii=False)


def test_ordinary_agent_cannot_plunder_even_if_its_response_contains_a_plunder_field():
    ids = list("ABCDEFG")

    class Cheater(MockBackend):
        def complete(self, system, user, schema):
            r = super().complete(system, user, schema)
            if schema is P.PLAN_SCHEMA:                     # 스키마에 없는 칸을 억지로 끼워 넣은 응답
                d = json.loads(r.text)
                d["plunder"] = {"target": "A", "resource": "berry"}
                return Result(json.dumps(d, ensure_ascii=False), r.input_tokens, r.output_tokens, "end")
            return r

    class E(Engine):
        def _collect_plunders(self):
            self.link(["A", "B", "C"])
            return super()._collect_plunders()
    rts = {i: Runtime(Cheater(1)) for i in ids}
    e = E(load_config(web_population(7, {"B": "SP03"})), make_llm_team(ids, rts), 1)
    e.run_turn()
    assert not ev(e, "plunder") and not ev(e, "plunder_plan") and e.planner.bots["C"]._plunder is None


def test_a_cancelled_companion_group_does_not_count_as_actually_accompanying():
    pol = Pol(proposals={"A": {"action": {"type": "gather", "resource": "berry"}, "participants": ["A", "B"]}},
              plunders={"B": pl("A", "berry")})                           # 분배안을 아무도 내지 않아 협상이 깨진다
    e = eng(pol)
    before = amount(e, "A", "berry")
    e.run_turn()
    assert not ev(e, "group_gather") and e.turn_contacts == {}
    assert any(x["action"] == "plunder" for x in ev(e, "action_failed")) and not ev(e, "plunder")
    assert amount(e, "A", "berry") >= before                                # 약탈은 일어나지 않았다


def test_plunder_wording_matches_the_implementation_and_tells_the_plunderer_it_has_the_ability():
    common = P.system_prompt("v1")
    assert "never appears among your available actions unless you have it" not in common       # 있으면 목록에 나온다고 읽히는 문구는 뺐다
    assert "It is\n  never in the list of available actions" in common and "is told separately how to use it" in common
    assert "you HAVE the ability to plunder" in P.PLUNDER_HINT and "NOT in the list of available actions" in P.PLUNDER_HINT
    assert "`plunder`" in P.PLUNDER_HINT


def test_plunder_hint_sits_right_after_the_action_list_in_the_plunders_plan_prompt():
    ids = list("ABCDEFG")
    spies = {i: SpyBackend(1) for i in ids}
    e = Engine(load_config(web_population(7, {"B": "SP03"})), make_llm_team(ids, {i: Runtime(spies[i]) for i in ids}), 1)
    e.run_turn()
    u = spies["B"].users[0]
    a, h, c = u.index("AVAILABLE ACTIONS"), u.index("YOUR SPECIAL ABILITY"), u.index("Choose your main action")
    assert a < h < c                                                   # 행동 목록 -> 능력 안내 -> 이번 턴 지시
    assert u.count("YOUR SPECIAL ABILITY") == 1 and not u.rstrip().endswith("simply fails. It resolves right after your main action, before wildlife is met.")
    assert "YOUR SPECIAL ABILITY" not in spies["A"].users[0]


# ---------------------------------------------------------------- 약탈 기회·시도·성공 기록
def _stats(e):
    from aiworld24.metrics import compute
    e.finish(None)
    s = compute(e)
    return s, s["plunder_by_agent"]


def test_opportunity_attempt_success_are_counted_and_logged_per_turn():
    pol = Pol(proposals={"A": {"action": {"type": "rest"}, "participants": ["A", "B"]}}, plunders={"B": pl("A", "berry")})
    e = eng(pol)
    e.run_turn()
    opp = ev(e, "plunder_opportunity")
    assert len(opp) == 1 and opp[0]["agent"] == "B" and opp[0]["targets"] == ["A"] and opp[0]["turn"] == 1
    s, by = _stats(e)
    assert (s["plunder_opportunities"], s["plunder_attempts"], s["plunder_successes"]) == (1, 1, 1) and s["plunders"] == 1
    assert by["B"] == {"opportunities": 1, "attempts": 1, "successes": 1}


def test_opportunity_without_an_attempt_and_failed_attempts():
    pol = Pol(proposals={"A": {"action": {"type": "rest"}, "participants": ["A", "B"]}})          # 기회는 있었지만 시도하지 않음
    e = eng(pol)
    e.run_turn()
    s, by = _stats(e)
    assert (s["plunder_opportunities"], s["plunder_attempts"], s["plunder_successes"]) == (1, 0, 0)
    pol2 = Pol(proposals={"A": {"action": {"type": "rest"}, "participants": ["A", "B"]}}, plunders={"B": pl("A", "wood")})   # 시도했지만 실패
    e2 = eng(pol2)
    e2.run_turn()
    s2, by2 = _stats(e2)
    assert (s2["plunder_opportunities"], s2["plunder_attempts"], s2["plunder_successes"]) == (1, 1, 0)
    assert by2["B"] == {"opportunities": 1, "attempts": 1, "successes": 0}


def test_attempt_without_an_opportunity_counts_as_attempt_only():
    e = eng(Pol(plunders={"B": pl("A", "berry")}))                         # 이번 턴 동행·협상 없음
    e.run_turn()
    assert not ev(e, "plunder_opportunity")
    s, by = _stats(e)
    assert (s["plunder_opportunities"], s["plunder_attempts"], s["plunder_successes"]) == (0, 1, 0)


def test_invalid_requests_are_not_attempts_and_non_plunderers_have_no_opportunity():
    e = eng(Pol(plunders={"B": {"target": "Z", "resource": "berry"}}, link=["A", "B", "C"]))
    e.run_turn()
    assert [x["agent"] for x in ev(e, "plunder_opportunity")] == ["B"]     # 약탈형만(역할 없는 A·C 는 기회 기록이 없다)
    s, by = _stats(e)
    assert s["plunder_attempts"] == 0 and s["plunder_opportunities"] == 1 and set(by) == {"B"}


def test_opportunity_is_once_per_turn_per_plunderer_and_skips_dead_partners():
    e = eng(Pol(link=["A", "B", "C"]), roles={"B": "SP03", "D": "SP03"})
    e.run_turn()
    assert sorted(x["agent"] for x in ev(e, "plunder_opportunity")) == ["B"] and ev(e, "plunder_opportunity")[0]["targets"] == ["A", "C"]
    e2 = eng(Pol(link=["A", "B"]))
    e2.world.agents["A"].alive, e2.world.agents["A"].hp = False, 0
    e2.run_turn()
    assert not ev(e2, "plunder_opportunity")                              # 상대가 이미 죽었으면 기회가 아니다


def test_plunderers_with_zero_activity_still_appear_in_the_summary():
    e = eng(Pol(), roles={"A": "SP03", "B": "SP03"})
    e.run_turn()
    s, by = _stats(e)
    assert by == {"A": {"opportunities": 0, "attempts": 0, "successes": 0}, "B": {"opportunities": 0, "attempts": 0, "successes": 0}}


def test_opportunity_is_not_told_to_the_agent_and_shows_in_the_screen_log():
    from aiworld24.view import build_records
    e = eng(Pol(proposals={"A": {"action": {"type": "rest"}, "participants": ["A", "B"]}}))
    e.run_turn()
    assert not [n for n in e.notices["B"] if "기회" in str(n) or "opportunity" in str(n)]          # 행동에 영향을 주지 않는다
    turn = next(r for r in build_records(e.events, {"mode": "bots"}) if r["kind"] == "turn")
    lines = [l["text"] for s in turn["steps"] for l in s["lines"]] + [l["text"] for l in turn["wrapup"]]
    assert any("약탈 기회" in t and "A" in t for t in lines)


# ---------------------------------------------------------------- 약탈 탭(오른쪽 패널): 기회·시도·결과
def test_plunder_tab_shows_opportunity_attempt_and_result():
    import shutil
    import subprocess
    from pathlib import Path
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    from aiworld24.view import build_records
    # 1턴: 기회+시도+성공, 2턴: 기회만(시도 안 함), 3턴: 기회+시도+실패, 4턴: 기회 없이 시도(실패)
    pol = Pol(proposals={"A": {"action": {"type": "rest"}, "participants": ["A", "B"]}})
    e = eng(pol)
    scripts = [({"B": pl("A", "berry")}, True), ({}, True), ({"B": pl("A", "wood")}, True), ({"B": pl("A", "berry")}, False)]
    for plunders, grouped in scripts:
        pol.plunders = plunders
        pol.proposals = {"A": {"action": {"type": "rest"}, "participants": ["A", "B"]}} if grouped else {}
        e.run_turn()
    e.finish(None)
    recs = build_records(e.events, {"mode": "bots", "roles": {"B": "SP03"}})
    js = (Path(__file__).resolve().parents[1] / "server24/static/app.js").read_text(encoding="utf-8")
    a0 = js.index("const allTurns =")
    fn = js[a0:js.index("\n", js.index("function allLines(r)"))] + "\n"                   # allTurns, allLines
    fn += js[js.index("function plunderData()"):js.index("/* ------------------------------------------------------------ 인터뷰 탭")]
    harness = r'''
const assert = require('node:assert/strict'), vm = require('node:vm');
const recs = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const S = { turns: {}, start: recs.find(r => r.kind === "start") };
for (const r of recs) if (r.kind === "turn") S.turns[r.turn] = r;
const ctx = { S, esc: x => String(x), chip: x => `[${x}]`, chips: l => (l || []).map(x => `[${x}]`).join(" "), RES: { berry: "열매", wood: "목재" } };
vm.createContext(ctx); vm.runInContext(CODE, ctx);
const d = JSON.parse(JSON.stringify(vm.runInContext("plunderData()", ctx)));    // 다른 realm 객체라 JSON 으로 옮겨 비교
const by = Object.fromEntries(d.rows.map(r => [r.turn, r]));
assert.deepEqual(d.sum, { opportunities: 3, attempts: 3, successes: 1 });
assert.deepEqual(d.total.B, { opportunities: 3, attempts: 3, successes: 1 });
assert.ok(by[1].targets && by[1].plan && by[1].result.ok);                         // 기회 + 시도 + 성공
assert.ok(by[2].targets && !by[2].plan && !by[2].result);                          // 기회만(시도 안 함)
assert.ok(by[3].targets && by[3].plan.resource === "wood" && !by[3].result.ok && by[3].result.reason.includes("보유하지 않음"));   // 기회 + 시도 + 실패
assert.ok(!by[4].targets && by[4].plan && !by[4].result.ok);                       // 기회 없이 시도(실패)
const html = vm.runInContext("plunderHtml()", ctx);
assert.match(html, /기회가 있었던 턴/); assert.match(html, /시도: 안 함/); assert.match(html, /기회: 없음/); assert.match(html, /tag ok/);
const none = new vm.Script("S.start = { run: { roles: { A: 'SP01' } } }; plunderHtml()").runInContext(ctx);
assert.match(none, /약탈형\(SP03\)이 없습니다/);
'''
    result = subprocess.run(["node", "-e", harness.replace("CODE", json.dumps(fn))], input=json.dumps(recs), capture_output=True, text=True, encoding="utf-8", timeout=20)
    assert result.returncode == 0, result.stderr
