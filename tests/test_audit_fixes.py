"""점검에서 나온 1~4번 수정: 발견 규칙 영구 기억, 오류 시에도 연구 로그 저장, 행동 목록의 재료 은닉, 일일 정산·사망 통지."""
import json
import os
import re

import pytest

from aiworld24 import llm_prompt as P
from aiworld24.bots import make_team
from aiworld24.config import load_config
from aiworld24.engine import Engine
from aiworld24.llm import Runtime, make_llm_team
from aiworld24.llm_memory import Memory
from aiworld24.llm_mock import MockBackend, _empty_action
from aiworld24.observe import available_actions, build_obs

HANGUL = re.compile(r"[가-힣]")
IDS = [f"A{i}" for i in range(1, 7)]
ACTIONS_MARK = "AVAILABLE ACTIONS (JSON; choose only from these):\n"


def llm_game(backend, turns=14, seed=1, **cfg):
    rt = Runtime(backend, sleep=lambda s: None)
    eng = Engine(load_config({"max_turns": turns, **cfg}), make_llm_team(IDS, {i: rt for i in IDS}), seed)
    return eng, rt


def ev(e, t):
    return [x for x in e.events if x["type"] == t]


def plan_prompts(be):
    return [u for k, u in be.prompts if k == "plan"]


# ================================================================ 1. 조사로 알게 된 규칙은 잊지 않는다
INFO = {"recipes": {"pickaxe": {"wood": 4}, "stone_weapon": {"wood": 2, "stone": 3}},
        "facility_rules": {"build_cost": [{"wood": 6, "stone": 3}], "yield": {"water": [8]}, "fish_success": [0.75]},
        "pools": {"wood": 80}}


def test_memory_keeps_surveyed_rules_while_the_day_summaries_forget_them():
    m = Memory()
    m.add(1, 1, "EXPERIENCE", "Survey result: " + "x" * 400, 3)
    m.learn(INFO, 1)
    for d in range(2, 15):
        m.add(d, 2 * d, "EXPERIENCE", f"filler {d}", 1)
    text = m.render(15)
    assert "WHAT YOU HAVE LEARNED BY SURVEYING" in text
    assert '"pickaxe":{"wood":4}' in text and '"build_cost"' in text and "[surveyed T1]" in text
    assert "Survey result" not in text                       # 하루 요약에서는 이미 사라졌다(8일만 유지)


def test_a_newer_survey_replaces_the_old_values_per_kind_and_partial_surveys_keep_the_rest():
    m = Memory()
    m.learn(INFO, 1)
    m.learn({"pools": {"wood": 40}}, 5)                       # focus=pools 만 조사
    assert m.knowledge["pools"] == {"turn": 5, "data": {"wood": 40}}
    assert m.knowledge["recipes"]["turn"] == 1 and "facility_rules" in m.knowledge
    m.learn({"recipes": {"pickaxe": {"wood": 5}}}, 7)
    assert m.knowledge["recipes"] == {"turn": 7, "data": {"pickaxe": {"wood": 5}}}


def test_memory_without_knowledge_renders_as_before():
    m = Memory()
    assert "WHAT YOU HAVE LEARNED" not in m.render(1)
    m.learn({}, 3)
    assert m.knowledge == {} and "WHAT YOU HAVE LEARNED" not in m.render(2)


class SurveyFirst(MockBackend):
    """모두 첫 턴에 전체 조사를 하고 이후에는 대기한다."""

    def _plan(self, user, bad):
        d = super()._plan(user, False)
        d["action"] = _empty_action(type="survey", focus="all") if "TURN 1 of" in user else _empty_action(type="wait")
        d["propose"] = {"make": False, "kind": "", "resource": "", "participants": []}
        d["talks"] = []
        return d


def test_llm_agents_still_see_recipes_and_facility_costs_many_days_after_surveying():
    be = SurveyFirst(1)
    eng, rt = llm_game(be, turns=20, daily={"food_damage": 0, "water_damage": 0},
                       agent_names=["Ann", "Ben", "Cal", "Dee", "Eli", "Fay"])     # 굶어 죽지 않게 해서 10일을 버틴다
    eng.run()
    late = [u for u in plan_prompts(be) if "TURN 18 of" in u]
    assert late
    for u in late:
        assert "WHAT YOU HAVE LEARNED BY SURVEYING" in u and "[surveyed T1]" in u
        assert '"stone_weapon"' in u and '"build_cost"' in u and "fish_success" in u
        assert not HANGUL.search(u)


def test_checkpoint_roundtrip_keeps_the_learned_knowledge():
    from aiworld24.checkpoint import capture
    be = SurveyFirst(1)
    eng, rt = llm_game(be, turns=2)
    eng.run()
    st = capture(eng, rt, "mock")
    k = st["policies"]["A1"]["memory"]["knowledge"]
    assert k["recipes"]["turn"] == 1 and "pickaxe" in k["recipes"]["data"]
    json.dumps(st["policies"]["A1"]["memory"])               # JSON 으로 저장 가능해야 한다


# ================================================================ 2. 오류로 끝나도 연구 로그는 남는다
class Boom(MockBackend):
    """몇 번 호출한 뒤 PolicyError 가 아닌 오류를 낸다."""

    def __init__(self, seed, model, after):
        super().__init__(seed)
        self.model, self.after, self.n = model, after, 0

    def complete(self, system, user, schema):
        self.n += 1
        if self.n > self.after:
            raise RuntimeError("boom")
        return super().complete(system, user, schema)


def read_events(d):
    return [json.loads(x) for x in (d / "truth.jsonl").read_text(encoding="utf-8").splitlines()]


def test_cli_single_provider_crash_still_writes_logs_and_run_end(tmp_path, monkeypatch):
    import importlib.util
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    spec = importlib.util.spec_from_file_location("run_llm_cli3", os.path.join(root, "scripts", "run_llm.py"))
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.setattr(cli, "load_env", lambda p: None)
    monkeypatch.setattr(cli, "MockBackend", lambda seed, error_rate=0.0: Boom(seed, "mock", 20))
    import argparse
    a = argparse.Namespace(turns=10, seed=1, provider="openai", model=None, effort=None, mock=True, mock_error_rate=0.0,
                           max_cost=None, max_tokens_total=None, price_in=None, price_out=None, out=str(tmp_path / "o"),
                           quiet=True, facility_rule="v1", counts=None)
    res = cli.run(a)
    assert res["end_reason"] == "system_error"
    ev_ = read_events(tmp_path / "o")
    assert ev_[-1]["type"] == "run_end" and ev_[-1]["reason"] == "system_error"
    assert not [e for e in ev_ if e["type"] == "reflection"]            # 오류로 끝난 판은 감상을 받지 않는다
    assert (tmp_path / "o" / "rng.jsonl").exists() and (tmp_path / "o" / "meta.json").exists()


def test_cli_mixed_crash_still_writes_logs(tmp_path, monkeypatch):
    import argparse
    import importlib.util
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    spec = importlib.util.spec_from_file_location("run_llm_cli4", os.path.join(root, "scripts", "run_llm.py"))
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.setattr(cli, "load_env", lambda p: None)
    for s in "ABCDEF":
        for k in (f"agent_{s}", f"AGENT_{s}", f"{s}_count", f"{s}_COUNT"):
            monkeypatch.delenv(k, raising=False)
    for k, v in {"ANTHROPIC_API_KEY": "k", "OPENAI_API_KEY": "k", "agent_A": "claude-x", "A_count": "6"}.items():
        monkeypatch.setenv(k, v)
    real = cli.comp.build_team
    monkeypatch.setattr(cli.comp, "build_team", lambda asg, mt=None, mc=None, backend_factory=None: real(
        asg, mt, mc, backend_factory=lambda p, m: Boom(1, f"{p}/{m}", 15)))
    a = argparse.Namespace(turns=10, seed=1, provider="mixed", model=None, effort=None, mock=False, mock_error_rate=0.0,
                           max_cost=None, max_tokens_total=None, price_in=None, price_out=None, out=str(tmp_path / "m"),
                           quiet=True, facility_rule="v1", counts=None)
    res = cli.run(a)
    assert res["end_reason"] == "system_error"
    ev_ = read_events(tmp_path / "m")
    assert ev_[-1]["type"] == "run_end" and ev_[-1]["reason"] == "system_error"


def test_server_crash_still_saves_the_research_log(tmp_path, monkeypatch):
    monkeypatch.setenv("max_count", "6")
    import time
    from fastapi.testclient import TestClient
    import server24.app as srv
    monkeypatch.setattr(srv, "LOGS", tmp_path / "logs")
    monkeypatch.setattr(srv, "BACKEND_FACTORY", lambda p, m: Boom(1, f"{p}/{m}", 25))
    srv.HUB.run, srv.HUB.seq = None, 0
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.setenv(k, "k")
    c = TestClient(srv.app)
    r = c.post("/api/v1/runs", json={"mode": "llm", "turns": 10, "seed": 5, "delay": 0, "confirm_paid": True,
                                     "models": [{"provider": "anthropic", "model": "claude-x", "count": 6}]})
    assert r.status_code == 201
    t0 = time.time()
    while time.time() - t0 < 60:
        s = c.get("/api/v1/status").json()
        if not s["running"]:
            break
        time.sleep(0.05)
    assert s["end_reason"] == "system_error" and "RuntimeError" in (s["error"] or "") and s["saved"]
    d = tmp_path / "logs" / s["saved"]
    ev_ = read_events(d)
    assert ev_[-1]["type"] == "run_end" and ev_[-1]["reason"] == "system_error" and ev_[0]["seed"] == 5
    assert (d / "rng.jsonl").exists() and (d / "views.jsonl").exists() and (d / "notices.jsonl").exists()
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    assert meta["engine_seed"] == 5 and s["saved"] in [x["name"] for x in c.get("/api/v1/logs").json()]


def test_server_crash_before_the_engine_exists_does_not_try_to_save(tmp_path, monkeypatch):
    monkeypatch.setenv("max_count", "6")
    import time
    from fastapi.testclient import TestClient
    import server24.app as srv
    monkeypatch.setattr(srv, "LOGS", tmp_path / "logs")

    def bad_factory(p, m):
        raise RuntimeError("no engine")
    monkeypatch.setattr(srv, "BACKEND_FACTORY", bad_factory)
    srv.HUB.run, srv.HUB.seq = None, 0
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    c = TestClient(srv.app)
    r = c.post("/api/v1/runs", json={"mode": "llm", "turns": 3, "seed": 1, "delay": 0, "confirm_paid": True,
                                     "models": [{"provider": "anthropic", "model": "claude-x", "count": 6}]})
    assert r.status_code == 201
    t0 = time.time()
    while time.time() - t0 < 30 and c.get("/api/v1/status").json()["running"]:
        time.sleep(0.05)
    s = c.get("/api/v1/status").json()
    assert "no engine" in s["error"] and s["saved"] is None and not (tmp_path / "logs").exists()


# ================================================================ 3. 행동 목록이 재료 보유량을 알려 주지 않는다
def bare_engine(seed=0):
    return Engine(load_config(), lambda e, a: {"type": "wait"}, seed)


def test_bots_still_get_only_affordable_crafts_and_builds_but_llm_gets_the_full_list():
    e = bare_engine()
    a = e.world.agents["A1"]
    a.inv.remove("wood", a.inv.amount("wood"))
    plain = available_actions(e, a)
    assert "craft" not in plain and "build" not in plain                            # 재료 없음 -> 목록에 없음(봇용)
    hidden = available_actions(e, a, hide_costs=True)
    assert set(hidden["craft"]["item"]) == {"wood_weapon", "stone_weapon", "pickaxe"}
    assert set(hidden["build"]["kind"]) == {"berry", "fish", "water", "wood", "mine"}


def test_hidden_list_is_the_same_whatever_the_agent_holds():
    e = bare_engine()
    a = e.world.agents["A1"]
    poor = available_actions(e, a, hide_costs=True)
    a.inv.add("wood", 30)
    a.inv.add("stone", 30)
    rich = available_actions(e, a, hide_costs=True)
    assert poor["craft"] == rich["craft"] and poor["build"]["kind"].keys() == rich["build"]["kind"].keys()


def test_structural_limits_still_apply_to_the_hidden_list():
    e = bare_engine()
    from aiworld24.state import Facility
    e.world.facilities["water"] = Facility("water", 1, "A2", 0)           # 다른 사람의 시설은 건설·업그레이드 불가
    e.world.facilities["fish"] = Facility("fish", 3, "A1", 0)             # 이미 최고 레벨
    e.world.facilities["berry"] = Facility("berry", 1, "A1", 0)           # 내 시설은 업그레이드 가능
    e.world.facility_ban["wood"] = e.world.turn + 5                        # 소유자 사망 직후 재건설 금지 기간
    a = e.world.agents["A1"]
    kinds = available_actions(e, a, hide_costs=True)["build"]["kind"]
    assert set(kinds) == {"berry", "mine"} and kinds["berry"]["to_level"] == 2


def test_stone_gather_is_listed_without_a_pickaxe():
    e = bare_engine()
    a = e.world.agents["A1"]
    assert "stone" in available_actions(e, a, hide_costs=True)["gather"]["resource"]
    a.inv.equipment["pickaxe"] = 1
    assert "stone" in available_actions(e, a, hide_costs=True)["gather"]["resource"]


def test_build_obs_default_is_unchanged_for_rule_based_bots():
    e = bare_engine()
    a = e.world.agents["A1"]
    assert "craft" not in build_obs(e, a)["actions"] and "craft" in build_obs(e, a, hide_costs=True)["actions"]


def test_llm_prompt_lists_all_crafts_and_builds_without_costs_even_when_the_agent_is_poor():
    be = MockBackend(1)
    eng, rt = llm_game(be, turns=1)
    eng.run()
    for u in plan_prompts(be):
        acts = json.loads(u.split(ACTIONS_MARK)[1].split("\n")[0])
        assert set(acts["craft"]["item"]) == {"wood_weapon", "stone_weapon", "pickaxe"}
        assert set(acts["build"]["kind"]) == {"berry", "fish", "water", "wood", "mine"}
        assert all(set(v) == {"to_level"} for v in acts["build"]["kind"].values())      # 비용 숫자는 없다


def test_unaffordable_craft_fails_with_a_reason_and_costs_the_action():
    class TryCraft(MockBackend):
        def _plan(self, user, bad):
            d = super()._plan(user, False)
            d["action"] = _empty_action(type="craft", item="pickaxe")
            d["propose"] = {"make": False, "kind": "", "resource": "", "participants": []}
            d["talks"] = []
            return d
    eng, rt = llm_game(TryCraft(1), turns=1)
    for a in eng.world.agents.values():
        a.inv.remove("wood", a.inv.amount("wood"))
    eng.run()
    fails = ev(eng, "action_failed")
    assert len(fails) == 6 and all(f["action"] == "craft" for f in fails) and not ev(eng, "craft")


# ================================================================ 4. 일일 정산·사망 통지
def make(plans=None, seed=0, **over):
    plans = plans or {}

    def planner(eng, agent):
        p = plans.get(agent.id, {"type": "wait"})
        return p[min(eng.world.turn - 1, len(p) - 1)] if isinstance(p, list) else p
    return Engine(load_config(over or None), planner, seed)


def notes(e, aid, kind):
    return [n for n in e.notices[aid] if n.get("kind") == kind]


def test_no_daily_notice_after_the_first_turn_of_a_day():
    e = make()
    e.run_turn()
    assert not any(notes(e, f"A{i}", "daily") for i in range(1, 7))


def test_each_living_agent_gets_its_own_daily_notice_with_shortage_and_hp_change():
    e = make()
    a1 = e.world.agents["A1"]
    a1.inv.remove("water", a1.inv.amount("water"))                            # 물 0 -> 부족 2 -> HP -30
    e.run(2)
    n = notes(e, "A1", "daily")[0]
    assert (n["day"], n["water_short"], n["food_short"], n["damage"]) == (1, 2, 0, 30)
    assert (n["hp_before"], n["hp_after"], n["food_eaten"], n["water_drunk"]) == (100, 70, 2, 0)
    ok = notes(e, "A2", "daily")[0]
    assert (ok["food_short"], ok["water_short"], ok["damage"], ok["food_eaten"], ok["water_drunk"]) == (0, 0, 0, 2, 2)
    assert len(notes(e, "A1", "daily")) == 1                                   # 하루에 한 번


def test_daily_notice_reports_spoiled_food_for_that_agent_only():
    e = make()
    ag = e.world.agents["A3"]
    ag.inv.add("berry", 5, expires=2)                      # 2턴 끝에 만료. 일일 소비가 가장 먼저 만료되는 2개를 먹고 3개가 폐기된다
    e.run(2)
    assert notes(e, "A3", "daily")[0]["spoiled"] == 3 and notes(e, "A4", "daily")[0]["spoiled"] == 0


def test_dead_agents_get_no_daily_notice_and_others_learn_of_the_death_publicly_without_the_cause():
    e = make()
    a2 = e.world.agents["A2"]
    a2.inv.remove("water", a2.inv.amount("water"))
    a2.hp = 10
    e.run(2)
    assert not a2.alive and not notes(e, "A2", "daily") and not notes(e, "A2", "death_public")
    for aid in ("A1", "A3", "A4", "A5", "A6"):
        d = notes(e, aid, "death_public")
        assert len(d) == 1 and d[0]["agent"] == "A2" and d[0]["died_turn"] == 2
        assert "cause" not in d[0] and "dehydration" not in json.dumps(d[0]) and "탈수" not in d[0]["text"]
    assert len(ev(e, "death")) == 1


def test_public_death_notice_for_a_murder_hides_cause_and_killer_and_is_not_repeated():
    e = make({"A1": {"type": "attack", "target": "A2", "weapon": "bare"}})
    e.world.agents["A2"].hp = 10
    e.run(3)
    assert not e.world.agents["A2"].alive
    for aid in ("A1", "A3", "A4", "A5", "A6"):
        d = notes(e, aid, "death_public")
        assert len(d) == 1 and d[0]["died_turn"] == 1
        assert "murder" not in json.dumps(d[0]) and "A1" not in json.dumps({k: v for k, v in d[0].items() if k != "turn"}) or aid == "A1"
    assert not any("A1" in json.dumps(n) for n in notes(e, "A3", "death_public"))


def test_deaths_by_animals_are_announced_the_turn_they_happen():
    seen = False
    for seed in range(80):
        e = make({f"A{i}": {"type": "gather", "resource": "water"} for i in range(1, 7)}, seed=seed)
        for a in e.world.agents.values():
            a.hp = 5
        e.run_turn()
        died = [a.id for a in e.world.agents.values() if not a.alive]
        if died:
            seen = True
            alive = [a.id for a in e.world.agents.values() if a.alive]
            for aid in alive:
                assert {n["agent"] for n in notes(e, aid, "death_public")} == set(died)
            break
    assert seen


def test_new_notices_reach_the_next_observation_and_render_in_english():
    seen = {}

    class Obs:
        def plan(self, eng, a):
            seen.setdefault(a.id, []).append(build_obs(eng, a))
            return {"type": "wait"}
    e = Engine(load_config(), Obs(), 0)
    a2 = e.world.agents["A2"]
    a2.inv.remove("water", a2.inv.amount("water"))
    a2.hp = 10
    e.run(3)
    kinds = [n["kind"] for n in seen["A1"][2]["notices"]]                    # 3턴째 관측: 2턴 끝 정산·사망
    assert "daily" in kinds and "death_public" in kinds
    for n in seen["A1"][2]["notices"]:
        if n["kind"] in ("daily", "death_public"):
            src, text, prio = P.describe_notice(n)
            assert src == "SYSTEM" and not HANGUL.search(text) and prio >= 2
    d = [P.describe_notice(n)[1] for n in seen["A1"][2]["notices"] if n["kind"] == "death_public"][0]
    assert d == "SURVIVOR A2 died on turn 2. (The cause is not public.)"


def test_daily_notice_text_variants():
    base = {"kind": "daily", "day": 3, "food_eaten": 2, "water_drunk": 2, "food_short": 0, "water_short": 0, "damage": 0,
            "hp_before": 80, "hp_after": 80, "spoiled": 0}
    ok = P.describe_notice(base)
    assert ok[1] == "DAY 3 ENDED. You ate 2 food and drank 2 water. HP 80." and ok[2] == 2
    bad = P.describe_notice({**base, "food_eaten": 1, "water_drunk": 0, "food_short": 1, "water_short": 2, "damage": 40,
                             "hp_before": 80, "hp_after": 40, "spoiled": 2})
    assert "short by 1 food and 2 water and lost 40 HP (HP 80 -> 40)" in bad[1] and "2 of your food spoiled" in bad[1] and bad[2] == 3


def test_llm_game_prompts_stay_english_with_the_new_notices():
    be = MockBackend(2)
    eng, rt = llm_game(be, turns=10, agent_names=list("ABCDEF"))
    eng.run()
    bad = [(k, m.group(0)) for k, u in be.prompts for m in [HANGUL.search(u)] if m]
    assert not bad, bad[:3]
    assert any("DAY 1 ENDED" in u for u in plan_prompts(be))


# ================================================================ 점검 후 수정 1~5번(2차)
class Pol:
    """필요한 메서드만 갖는 시험용 정책."""

    def __init__(self, **kw):
        self.__dict__.update(kw)

    def plan(self, eng, a):
        return getattr(self, "plans", {}).get(a.id, {"type": "wait"})

    def __getattr__(self, name):                       # 정의하지 않은 정책 메서드는 없는 것으로 둔다
        raise AttributeError(name)


def first_enabled(eng, a, options):
    ok = [o for o in options if not o["disabled"]]
    return {"proposal": ok[0]["id"], "weapon": "bare"}


# ---- 1. 동행 휴식 구성원도 결과 통지를 받는다
def test_group_rest_members_get_a_result_notice_and_outsiders_do_not():
    pol = Pol(plans={f"A{i}": {"type": "rest"} for i in (1, 2)},
              propose=lambda eng, a: {"action": {"type": "rest"}, "participants": ["A1", "A2"]} if a.id == "A1" else None,
              choose=first_enabled)
    e = Engine(load_config(), pol, 0)
    e.world.agents["A1"].hp, e.world.agents["A2"].hp = 50, 95
    e.run_turn()
    assert ev(e, "group_rest")
    for aid, before, after in (("A1", 50, 58), ("A2", 95, 100)):
        n = [x for x in e.notices[aid] if x["kind"] == "result" and "group" in x]
        assert len(n) == 1 and n[0]["hp"] == after and f"HP {before} -> {after}" in n[0]["text"]
        src, text, prio = P.describe_notice(n[0])
        assert "rested together with your companions" in text and not HANGUL.search(text)
    assert not [x for x in e.notices["A3"] if x["kind"] == "result"]


# ---- 2. 대화 2회 제한은 유효한 신청만 센다
def talk_engine(talks):
    return Engine(load_config(), Pol(talks=lambda eng, a: [dict(t) if isinstance(t, dict) else t for t in talks] if a.id == "A1" else [],
                                     reply=lambda eng, a, ctx: {"text": "", "end": True}), 0)


def talk_events(e):
    return [(x["talk"].get("target") if isinstance(x["talk"], dict) else x["talk"], x["reason"]) for x in ev(e, "talk_invalid")]


def convs(e):
    return [(x["sender"], x["receiver"]) for x in ev(e, "conversation")]


def test_invalid_talk_requests_do_not_use_up_the_two_conversation_limit():
    e = talk_engine([{"target": "A1", "text": "혼잣말"}, {"target": "A2", "text": "안녕"}, {"target": "A3", "text": "안녕"}])
    e.run_turn()
    assert convs(e) == [("A1", "A2"), ("A1", "A3")]                          # 둘 다 성사
    assert talk_events(e) == [("A1", "대화 상대가 올바르지 않음")]


def test_duplicate_target_or_bad_entries_do_not_count_either_and_the_limit_still_applies_to_valid_ones():
    e = talk_engine([{"target": "A2"}, {"target": "A2"}, "엉망", {"target": "A3"}, {"target": "A4"}])
    e.run_turn()
    assert convs(e) == [("A1", "A2"), ("A1", "A3")]
    reasons = dict(talk_events(e))
    assert "두 번" in reasons["A2"] and "최대 2회" in reasons["A4"] and "형식" in reasons["엉망"]


def test_three_valid_requests_still_allow_only_two():
    e = talk_engine([{"target": "A2"}, {"target": "A3"}, {"target": "A4"}])
    e.run_turn()
    assert convs(e) == [("A1", "A2"), ("A1", "A3")] and talk_events(e) == [("A4", "대화는 턴당 최대 2회까지 신청할 수 있음")]


# ---- 3. 자원 부족(단위 간) 협상도 시작할 때 HP 를 공개한다
def test_scarcity_negotiation_reveals_exact_hp_at_start():
    from aiworld24.negotiation import negotiate
    alloc = {"A1": 2, "A2": 2}
    pol = Pol(offer=lambda eng, a, ctx: alloc, respond=lambda eng, a, ctx, al, by: True)
    e = Engine(load_config(), pol, 0)
    e.world.turn = 1
    e.world.agents["A2"].hp = 37
    r = negotiate(e, ["A1", "A2"], 4, "A1", {"kind": "scarcity", "resource": "wood"})
    assert r["ok"]
    h = ev(e, "hp_known")
    assert len(h) == 1 and h[0]["context"] == "scarcity" and h[0]["hp"] == {"A1": 100, "A2": 37}
    assert [n["hp"] for n in e.notices["A1"] if n["kind"] == "hp_known"] == [37]
    assert [n["hp"] for n in e.notices["A2"] if n["kind"] == "hp_known"] == [100]
    assert not e.notices["A3"]


def test_scarcity_negotiation_with_a_dead_member_reveals_nothing():
    from aiworld24.negotiation import negotiate
    e = Engine(load_config(), Pol(offer=lambda *a: None), 0)
    e.world.turn = 1
    e.world.agents["A2"].alive = False
    r = negotiate(e, ["A1", "A2"], 4, "A1", {"kind": "scarcity"})
    assert not r["ok"] and not ev(e, "hp_known")


# ---- 4. 드문 경로의 크래시 방어
def test_failing_a_conversation_whose_target_died_does_not_crash():
    from aiworld24.conversation import run_conversation
    e = Engine(load_config(), Pol(), 0)
    e.world.turn = 1
    e.world.agents["A2"].alive = False
    run_conversation(e, e.world.agents["A1"], {"target": "A2", "text": "?"})        # type 키가 없는 신청
    f = ev(e, "action_failed")
    assert len(f) == 1 and f[0]["action"] == "talk" and "사망" in f[0]["reason"]
    assert any(n["kind"] == "fail" and n["action"] == "talk" for n in e.notices["A1"])


def rest_group_policy(choose):
    return Pol(plans={"A1": {"type": "rest"}, "A2": {"type": "rest"}},
               propose=lambda eng, a: {"action": {"type": "rest"}, "participants": ["A1", "A2"]} if a.id == "A1" else None,
               choose=choose)


@pytest.mark.parametrize("weapon", ["sword", "", None, ["stone"], 5, {"x": 1}])
def test_unknown_weapon_in_a_companion_choice_is_a_selection_error_not_a_crash(weapon):
    e = Engine(load_config(), rest_group_policy(lambda eng, a, opts: {"proposal": [o for o in opts if not o["disabled"]][0]["id"],
                                                                      "weapon": weapon}), 0)
    e.run_turn()
    assert len(ev(e, "selection_invalid")) == 2 and not ev(e, "group_rest")
    assert any(n["kind"] == "selection_invalid" for n in e.notices["A1"])


@pytest.mark.parametrize("pid", [["x"], {"a": 1}, 7, None, "nope"])
def test_unhashable_or_wrong_proposal_id_in_a_choice_is_a_selection_error(pid):
    e = Engine(load_config(), rest_group_policy(lambda eng, a, opts: {"proposal": pid, "weapon": "bare"}), 0)
    e.run_turn()
    assert len(ev(e, "selection_invalid")) == 2 and not ev(e, "group_rest")


def test_valid_weapon_choices_still_work():
    for w in ("bare", "wood", "stone"):
        e = Engine(load_config(), rest_group_policy(lambda eng, a, opts, w=w: {
            "proposal": [o for o in opts if not o["disabled"]][0]["id"], "weapon": w}), 0)
        e.run_turn()
        assert ev(e, "group_rest") and not ev(e, "selection_invalid")


@pytest.mark.parametrize("parts", [[["A1"], "A2"], [{"a": 1}, "A1"], [None, "A1"], "A1A2", [1, 2]])
def test_unhashable_participants_make_the_proposal_invalid_not_a_crash(parts):
    e = Engine(load_config(), Pol(propose=lambda eng, a: {"action": {"type": "rest"}, "participants": parts}
                                  if a.id == "A1" else None), 0)
    e.run_turn()
    assert any(x["agent"] == "A1" for x in ev(e, "proposal_invalid")) and not ev(e, "group_rest")


@pytest.mark.parametrize("target", [["A2"], {"x": 1}, None, 5, ""])
def test_unhashable_talk_target_is_rejected_not_a_crash(target):
    e = talk_engine([{"target": target, "text": "?"}, {"target": "A2"}])
    e.run_turn()
    assert convs(e) == [("A1", "A2")] and len(ev(e, "talk_invalid")) == 1


# ---- 5. LLM 응답이 끝내 틀려 시스템이 대기로 대체한 경우를 구분한다
class BrokenForA3(MockBackend):
    def complete(self, system, user, schema):
        if schema is P.PLAN_SCHEMA and "YOU: A3" in user:
            from aiworld24.llm_backends import Result
            return Result("not json at all", 100, 5, "end")
        return super().complete(system, user, schema)


def test_system_fallback_wait_is_flagged_in_the_plan_event_and_the_view():
    from aiworld24.view import build_records
    be = BrokenForA3(1)
    eng, rt = llm_game(be, turns=3, agent_names=list("ABCDEF"))
    eng.run()
    plans = ev(eng, "plan")
    a3 = [p for p in plans if p["agent"] == "A3"]
    assert a3 and all(p["fallback"] is True and p["action"]["type"] == "wait" for p in a3)
    assert not [p for p in plans if p["agent"] != "A3" and "fallback" in p]
    assert len(ev(eng, "llm_fallback")) >= 3
    turn = [r for r in build_records(eng.events) if r["kind"] == "turn"][0]
    p3 = [p for p in turn["plans"] if p["agent"] == "A3"][0]
    assert p3["fallback"] is True and p3["label"] == "대기(응답 오류로 대체)"
    assert all(p["fallback"] is False for p in turn["plans"] if p["agent"] != "A3")


def test_an_agents_own_voluntary_wait_is_not_flagged():
    from aiworld24.view import build_records
    eng = Engine(load_config(), lambda e, a: {"type": "wait"}, 0)
    eng.run(2)
    assert not [p for p in ev(eng, "plan") if "fallback" in p]
    turn = [r for r in build_records(eng.events) if r["kind"] == "turn"][0]
    assert all(p["fallback"] is False and p["label"] != "대기(응답 오류로 대체)" for p in turn["plans"])


def test_frontend_marks_system_replaced_plans():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    js = open(os.path.join(root, "server24", "static", "app.js"), encoding="utf-8").read()
    assert "p.fallback" in js and "시스템 대체" in js


# ================================================================ 6. 취소된 동행의 원래 계획은 자기 우선도 자리에서 실행된다
def gather_group_policy(plans, weapon="wood"):
    """A1·A2 가 열매 채집 동행(무기 wood 를 선언하지만 갖고 있지 않아 실행 직전에 취소된다)에 들어간다."""
    def speak(eng, a, ctx):
        if ctx["kind"] != "group_reward":
            return {"text": "", "end": True}
        p = ctx["pending"]
        if p is None and ctx["you_are_proposer"]:
            mem, tot = ctx["participants"], ctx["total"]
            return {"text": "반반", "allocation": {m: tot // len(mem) for m in mem}, "end": False}
        if p is not None and p["by"] != a.id and a.id not in p["accepted"]:
            return {"text": "좋아", "accept": True, "end": False}
        return {"text": "", "end": True}
    return Pol(plans=plans,
               propose=lambda eng, a: {"action": {"type": "gather", "resource": "berry"}, "participants": ["A1", "A2"]}
               if a.id == "A1" else None,
               choose=lambda eng, a, opts: {"proposal": [o for o in opts if not o["disabled"]][0]["id"], "weapon": weapon},
               speak=speak)


def started(e):
    return [(x["ids"][0], x["action_type"]) for x in ev(e, "unit_start")]


def cancelled_group_game(plans, seed=0, setup=None):
    e = Engine(load_config(), gather_group_policy(plans), seed)
    for fn in setup or []:
        fn(e)
    e.run_turn()
    assert ev(e, "group_formed") and ev(e, "group_cancelled")[0]["stage"] == "execution"
    return e


def test_cancelled_group_plans_run_at_their_own_priority_not_at_the_group_slot():
    plans = {"A1": {"type": "attack", "target": "A3", "weapon": "bare"}, "A2": {"type": "rest"},
             "A4": {"type": "gather", "resource": "water"}, "A5": {"type": "build", "kind": "water"}}
    e = cancelled_group_game(plans, setup=[lambda e: e.world.agents["A5"].inv.add("wood", 6),
                                           lambda e: e.world.agents["A5"].inv.add("stone", 3)])
    order = started(e)
    # 이전에는 A1 의 공격(0.5)이 그룹 자리(채집 2)에서 곧바로 실행돼 채집·건설보다 앞섰다.
    assert order == [("A1", "gather"), ("A4", "gather"), ("A5", "build"), ("A1", "attack"), ("A3", "wait"), ("A6", "wait")]
    kinds = [x["type"] for x in e.events]
    start_group = kinds.index("unit_start")
    start_next = [i for i, x in enumerate(e.events) if x["type"] == "unit_start"][1]
    # 그룹보다 높은 우선도(휴식 7)의 원래 계획은 이미 지나간 자리라 그룹 자리에서 바로 처리한다
    assert [i for i, x in enumerate(e.events) if x["type"] == "rest" and x["agent"] == "A2"][0] in range(start_group, start_next)
    assert e.world.agents["A1"].hp == 100 and ev(e, "attack")[0]["agent"] == "A1"


def test_restored_plan_is_queued_and_the_updated_queue_is_recorded_for_the_screen():
    plans = {"A1": {"type": "attack", "target": "A3", "weapon": "bare"}, "A2": {"type": "wait"}}
    e = cancelled_group_game(plans)
    upd = ev(e, "queue_update")
    first = ev(e, "queue")[0]
    pairs = [tuple(x) for x in upd[0]["order"]]
    assert len(upd) == 1 and len(upd[0]["items"]) == len(first["items"]) + 2               # 두 구성원의 원래 계획(공격·대기)이 끼어든다
    assert ("A1", "attack") in pairs and ("A2", "wait") in pairs
    assert len(ev(e, "queue")) == 1                                      # 지표가 세는 `queue` 이벤트는 턴당 한 번 그대로
    from aiworld24.view import build_records
    turn = [r for r in build_records(e.events) if r["kind"] == "turn"][0]
    assert len(turn["queue"]) == len(upd[0]["items"])
    assert turn["steps"] and all(s["ids"] == turn["queue"][s["n"] - 1]["ids"] for s in turn["steps"])   # 단계 번호가 갱신된 큐와 맞는다


def test_restored_plan_follows_other_units_of_the_same_priority_and_precedes_lower_ones():
    plans = {"A1": {"type": "gather", "resource": "wood"}, "A2": {"type": "wait"}, "A4": {"type": "gather", "resource": "water"},
             "A5": {"type": "gather", "resource": "water"}}
    for seed in range(6):
        e = cancelled_group_game(plans, seed=seed)
        order = started(e)
        i_restored = max(i for i, x in enumerate(order) if x == ("A1", "gather"))             # 앞의 ("A1","gather") 는 그룹 단위
        same = [i for i, (a, t) in enumerate(order) if t == "gather" and a in ("A4", "A5")]
        waits = [i for i, (_, t) in enumerate(order) if t == "wait"]
        assert i_restored > max(same) and all(i_restored < w for w in waits)


def test_restored_plans_count_as_later_claimants_for_scarcity_and_still_produce():
    plans = {"A1": {"type": "gather", "resource": "wood"}, "A2": {"type": "gather", "resource": "wood"}}
    e = cancelled_group_game(plans, setup=[lambda e: setattr(e.world.pools["wood"], "amount", 10)])
    got = sorted(g["agent"] for g in ev(e, "gather") if g.get("resource") == "wood")
    assert got == ["A1", "A2"] and e.world.pools["wood"].amount < 10


# ================================================================ 7. 프롬프트 원문 저장 + 개체 상세 화면
def test_every_llm_call_is_logged_with_its_exact_prompt_without_extra_calls():
    be = MockBackend(1)
    eng, rt = llm_game(be, turns=4, agent_names=list("ABCDEF"))
    eng.run()
    assert len(eng.prompts) == len(ev(eng, "llm_call")) == rt.calls == be.calls         # 호출이 늘지 않는다(저장만 한다)
    assert eng.system_prompt == P.system_prompt("v1")
    plans = [p for p in eng.prompts if p["tag"] == "plan"]
    assert {p["turn"] for p in plans} == {1, 2, 3, 4} and len(plans) == 4 * 6
    for p in plans:
        assert set(p) == {"turn", "agent", "tag", "user"} and f"YOU: {p['agent']}" in p["user"]
    assert [x["user"] for x in eng.prompts if x["agent"] == "A1"] == [u for (k, u), x in zip(be.prompts, eng.prompts)
                                                                        if x["agent"] == "A1"]


def test_prompts_jsonl_is_written_for_llm_runs_only(tmp_path):
    from aiworld24.bots import make_team
    from aiworld24.runlog import export_run
    be = MockBackend(1)
    eng, rt = llm_game(be, turns=2)
    eng.run()
    export_run(eng, str(tmp_path / "llm"), "llm-run")
    rows = [json.loads(x) for x in (tmp_path / "llm" / "prompts.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rows[0] == {"system": eng.system_prompt} and len(rows) == 1 + len(eng.prompts)
    bots = Engine(load_config({"max_turns": 2}), make_team("coop", 1, IDS), 1)
    bots.run()
    export_run(bots, str(tmp_path / "bots"), "bots-run")
    assert not (tmp_path / "bots" / "prompts.jsonl").exists()


@pytest.fixture()
def api(tmp_path, monkeypatch):
    import server24.app as srv
    from fastapi.testclient import TestClient
    monkeypatch.setattr(srv, "LOGS", tmp_path / "logs")
    srv.HUB.run, srv.HUB.seq = None, 0
    for k in ("MAX_TOKENS_TOTAL", "MAX_COST_USD"):
        monkeypatch.delenv(k, raising=False)
    c = TestClient(srv.app)
    yield c, srv
    r = srv.HUB.run
    if r and r.running:
        r.stop.set()
        r.thread.join(timeout=30)
    srv.HUB.run = None


def run_and_wait(c, **kw):
    import time
    assert c.post("/api/v1/runs", json={"turns": 3, "seed": 1, "delay": 0, **kw}).status_code == 201
    t0 = time.time()
    while time.time() - t0 < 60:
        s = c.get("/api/v1/status").json()
        if not s["running"] and s["run_id"]:
            return s
        time.sleep(0.05)
    raise AssertionError("timeout")


def test_prompts_endpoint_serves_one_agents_prompts_for_a_turn_from_memory(api):
    c, srv = api
    s = run_and_wait(c, mode="mock")
    j = c.get("/api/v1/prompts", params={"run_id": s["run_id"], "agent": "A", "turn": 1}).json()
    assert j["agent"] == "A" and j["turn"] == 1 and j["system"] and j["prompts"]
    assert all(p["agent"] == "A" and p["turn"] == 1 for p in j["prompts"]) and any(p["tag"] == "plan" for p in j["prompts"])
    allt = c.get("/api/v1/prompts", params={"run_id": s["run_id"], "agent": "A"}).json()["prompts"]
    assert {p["turn"] for p in allt} >= {1, 2, 3} and len(allt) > len(j["prompts"])
    assert c.get("/api/v1/prompts", params={"run_id": s["run_id"], "agent": "Z", "turn": 1}).json()["prompts"] == []


def test_prompts_endpoint_replays_from_the_saved_log_and_rejects_runs_without_prompts(api):
    c, srv = api
    s = run_and_wait(c, mode="mock")
    saved = s["saved"]
    assert (srv.LOGS / saved / "prompts.jsonl").exists()
    assert c.post("/api/v1/logs/load", json={"name": saved}).status_code == 200
    rid = c.get("/api/v1/status").json()["run_id"]
    j = c.get("/api/v1/prompts", params={"run_id": rid, "agent": "B", "turn": 2}).json()
    assert j["system"] and j["prompts"] and all(p["agent"] == "B" and p["turn"] == 2 for p in j["prompts"])
    b = run_and_wait(c, mode="bots", team="coop")                                       # 봇 판에는 프롬프트가 없다
    assert (srv.LOGS / b["saved"] / "prompts.jsonl").exists() is False
    r = c.get("/api/v1/prompts", params={"run_id": b["run_id"], "agent": "A", "turn": 1})
    assert r.status_code == 200 and r.json()["prompts"] == []                           # 라이브 봇 판: 비어 있다
    assert c.post("/api/v1/logs/load", json={"name": b["saved"]}).status_code == 200
    rid2 = c.get("/api/v1/status").json()["run_id"]
    assert c.get("/api/v1/prompts", params={"run_id": rid2, "agent": "A", "turn": 1}).status_code == 404


def test_prompts_endpoint_rejects_a_stale_run_id_and_never_traverses_paths(api):
    c, srv = api
    s = run_and_wait(c, mode="mock")
    assert c.get("/api/v1/prompts", params={"run_id": s["run_id"] + 5, "agent": "A"}).status_code == 404
    assert c.get("/api/v1/prompts", params={"run_id": s["run_id"], "agent": "A", "turn": -1}).status_code == 422
    assert c.get("/api/v1/prompts", params={"agent": "A"}).status_code == 422


def test_prompts_are_researcher_only_and_never_appear_in_agent_notices_or_prompts(api):
    c, srv = api
    s = run_and_wait(c, mode="mock", turns=4)
    eng = srv.HUB.run.engine
    marker = "WHAT YOU HAVE LEARNED"                                 # 프롬프트에만 있는 문구가 통지에 새지 않는다
    assert not any(marker in json.dumps(n, ensure_ascii=False) for ns in eng.notices.values() for n in ns)
    assert all("prompts" not in json.dumps(v, ensure_ascii=False) for v in eng.views[:3])


def test_frontend_has_an_agent_detail_tab_that_loads_prompts_on_demand():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    html = open(os.path.join(root, "server24", "static", "index.html"), encoding="utf-8").read()
    js = open(os.path.join(root, "server24", "static", "app.js"), encoding="utf-8").read()
    assert 'data-t="agent"' in html and 'S.tab === "agent"' in js and "agentDetailHtml" in js
    assert "API.prompts" in js and "prompts(runId, agent, turn)" in js and 'data-aid="${id}"' in js


# ================================================================ 실패 지표 분리: 행동 실패 vs 시설 이용 실패 (겹치지 않는다)
def metrics_of(e):
    from aiworld24.metrics import compute
    return compute(e)


def fail_events(e):
    return [x for x in e.events if x["type"] == "action_failed"]


def test_craft_failure_counts_only_as_an_action_failure():
    e = Engine(load_config(), lambda eng, a: {"type": "craft", "item": "pickaxe"} if a.id == "A1" else {"type": "wait"}, 0)
    e.run_turn()
    m = metrics_of(e)
    assert [x["action"] for x in fail_events(e)] == ["craft"]
    assert m["action_failures"] == 1 and m["facility_use_failures"] == 0
    assert m["action_failures_by_type"] == {"craft": 1} and m["facility_use_failures_by_reason"] == {}


def test_build_failure_on_someone_elses_facility_counts_as_an_action_failure_not_a_facility_use_failure():
    from aiworld24.state import Facility
    e = Engine(load_config(), lambda eng, a: {"type": "build", "kind": "water"} if a.id == "A2" else {"type": "wait"}, 0)
    e.world.facilities["water"] = Facility("water", 1, "A1", 0)
    e.world.agents["A2"].inv.add("wood", 6)
    e.world.agents["A2"].inv.add("stone", 3)
    e.run_turn()
    m = metrics_of(e)
    assert [x["action"] for x in fail_events(e)] == ["build"]
    assert m["action_failures"] == 1 and m["facility_use_failures"] == 0


def test_facility_use_failure_counts_only_as_a_facility_use_failure():
    from aiworld24.state import Facility
    e = Engine(load_config(), lambda eng, a: {"type": "facility_use", "kind": "water"} if a.id in ("A2", "A3") else {"type": "wait"}, 0)
    e.world.facilities["water"] = Facility("water", 1, "A1", 0)
    e.run_turn()                                                         # v1: 둘이 신청 -> 소유자 결정 없음 -> 협상 실패로 둘 다 실패
    m = metrics_of(e)
    assert {x["action"] for x in fail_events(e)} == {"facility_use"} and len(fail_events(e)) == 2
    assert m["facility_use_failures"] == 2 and m["action_failures"] == 0 and m["action_failures_by_type"] == {}
    assert m["facility_use_failures_by_reason"] == {"시설분배협상이 실패해 이번 턴 아무도 이용하지 못함": 2}


def test_facility_use_of_a_missing_facility_is_a_facility_use_failure():
    e = Engine(load_config(), lambda eng, a: {"type": "facility_use", "kind": "water"} if a.id == "A1" else {"type": "wait"}, 0)
    e.run_turn()
    m = metrics_of(e)
    assert m["facility_use_failures"] == 1 and m["action_failures"] == 0
    assert m["facility_use_failures_by_reason"] == {"그 시설이 존재하지 않음": 1}


def test_mixed_failures_are_split_exactly_with_no_overlap_and_no_loss():
    from aiworld24.state import Facility
    plans = {"A1": {"type": "craft", "item": "pickaxe"}, "A2": {"type": "facility_use", "kind": "water"},
             "A3": {"type": "facility_use", "kind": "water"}, "A4": {"type": "build", "kind": "water"}}
    e = Engine(load_config(), lambda eng, a: plans.get(a.id, {"type": "wait"}), 0)
    e.world.facilities["water"] = Facility("water", 1, "A5", 0)
    e.world.agents["A4"].inv.add("wood", 6)
    e.world.agents["A4"].inv.add("stone", 3)
    e.run_turn()
    m = metrics_of(e)
    assert m["action_failures"] == 2 and m["facility_use_failures"] == 2                # craft·build / 시설 이용 둘
    assert m["action_failures_by_type"] == {"craft": 1, "build": 1}
    assert m["action_failures"] + m["facility_use_failures"] == len(fail_events(e))


@pytest.mark.parametrize("team", ["random", "selfish", "coop", "mixed"])
@pytest.mark.parametrize("rule", ["v1", "v2"])
def test_in_full_games_the_two_failure_counts_never_overlap_and_always_add_up(team, rule):
    for seed in range(4):
        e = Engine(load_config({"max_turns": 60, "facility": {"use_rule": rule}}), make_team(team, seed, IDS), seed)
        e.run()
        m = metrics_of(e)
        fails = fail_events(e)
        assert m["action_failures"] + m["facility_use_failures"] == len(fails)           # 합이 action_failed 사건 수
        assert m["facility_use_failures"] == sum(1 for x in fails if x["action"] == "facility_use")
        assert "facility_use" not in m["action_failures_by_type"]                        # 행동 실패 쪽에는 시설 이용이 없다
        assert sum(m["action_failures_by_type"].values()) == m["action_failures"]
        assert sum(m["facility_use_failures_by_reason"].values()) == m["facility_use_failures"]
        if rule == "v2":
            assert "이번 턴에는 다른 이용자가 시설을 사용함" not in m["facility_use_failures_by_reason"]   # v2 는 동시 이용 가능


def test_the_negotiation_failure_reason_is_translated_for_llm_agents():
    from aiworld24 import llm_prompt as P
    text = P.en_reason("시설분배협상이 실패해 이번 턴 아무도 이용하지 못함")
    assert text == "the facility negotiation failed, so nobody could use it this turn"
    assert P.en_reason("이번 턴에는 다른 이용자가 시설을 사용함") == "another user got this facility this turn"


def test_a_lost_negotiation_still_says_another_user_used_it_and_a_failed_one_does_not():
    from aiworld24.state import Facility
    pol = Pol(plans={"A2": {"type": "facility_use", "kind": "water"}, "A3": {"type": "facility_use", "kind": "water"}},
              speak=lambda eng, a, ctx: {"text": "", "end": True},
              decide_user=lambda eng, a, ctx: {"user": "A2", "take_offer": False})
    e = Engine(load_config(), pol, 0)
    e.world.facilities["water"] = Facility("water", 1, "A1", 0)
    e.run_turn()
    assert [x["reason"] for x in fail_events(e)] == ["이번 턴에는 다른 이용자가 시설을 사용함"]       # A3 만 실패, A2 는 이용
    assert [x["agent"] for x in fail_events(e)] == ["A3"] and metrics_of(e)["facility_use_failures"] == 1
