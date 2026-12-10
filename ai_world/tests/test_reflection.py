"""종료 후 감상(사용자 요청): max_turns 종료·전원 사망 시 모든 에이전트(죽은 사람 포함)가 환경·난이도에 대한 감상과
다른 에이전트들에 대한 생각을 남긴다. 연구자용 기록이며 화면에 표시된다."""
import json
import os

import pytest

from aiworld24 import llm_prompt as P
from aiworld24.bots import make_team
from aiworld24.config import load_config
from aiworld24.engine import Engine
from aiworld24.llm import Runtime, make_llm_team
from aiworld24.llm_mock import MockBackend
from aiworld24.view import build_records

IDS = [f"A{i}" for i in range(1, 7)]
NAMES = ["Ann", "Ben", "Cal", "Dee", "Eli", "Fay"]


def llm_game(turns=3, seed=1, backend=None, **cfg):
    be = backend or MockBackend(seed)
    rt = Runtime(be, sleep=lambda s: None, **cfg)
    e = Engine(load_config({"max_turns": turns, "agent_names": NAMES}), make_llm_team(IDS, {i: rt for i in IDS}), seed)
    return e, rt, be


def ev(e, t):
    return [x for x in e.events if x["type"] == t]


class RefPolicy:
    """감상 인터페이스만 시험하는 정책."""

    def __init__(self, ans=None):
        self.ans, self.ctxs = ans, []

    def plan(self, eng, a):
        return {"type": "wait"}

    def reflect(self, eng, a, ctx):
        self.ctxs.append((a.id, ctx))
        return self.ans(a, ctx) if callable(self.ans) else self.ans


def ok_answer(a, ctx):
    return {"environment": "hard", "environment_ko": "어려웠다",
            "others": {o["id"]: {"opinion": f"{o['id']} fine", "opinion_ko": f"{o['id']} 괜찮음"} for o in ctx["others"]}}


# ---------------------------------------------------------------- 엔진
def test_every_agent_reflects_after_max_turns_before_run_end():
    pol = RefPolicy(ok_answer)
    e = Engine(load_config({"max_turns": 2}), pol, 0)
    e.run()
    assert e.end_reason == "max_turns"
    r = ev(e, "reflection")
    assert sorted(x["agent"] for x in r) == IDS
    assert e.events.index(r[-1]) < e.events.index(ev(e, "run_end")[0])        # 종료 사건보다 먼저 기록
    assert all(set(x["others"]) == set(IDS) - {x["agent"]} for x in r)


def test_dead_agents_reflect_too_and_all_dead_ends_trigger_it():
    pol = RefPolicy(ok_answer)
    e = Engine(load_config({"max_turns": 5}), pol, 0)
    for a in list(e.world.agents.values())[:2]:
        a.alive, a.hp, a.death_turn, a.death_cause = False, 0, 1, "animal"
    e.run()
    r = {x["agent"]: x for x in ev(e, "reflection")}
    assert sorted(r) == IDS and r["A1"]["alive"] is False and r["A3"]["alive"] is True
    ctx = dict(pol.ctxs)["A3"]
    assert ctx["you_alive"] and {o["id"] for o in ctx["others"] if not o["alive"]} == {"A1", "A2"}
    assert ctx["reason"] == "max_turns" and ctx["turns"] == e.world.turn


def test_all_dead_ending_also_collects_reflections():
    pol = RefPolicy(ok_answer)
    e = Engine(load_config({"max_turns": 5}), pol, 0)
    for a in e.world.agents.values():
        a.alive, a.hp, a.death_turn, a.death_cause = False, 0, 1, "dehydration"
    e.run()
    assert e.end_reason == "all_dead" and len(ev(e, "reflection")) == 6
    assert all(x["alive"] is False for x in ev(e, "reflection"))


@pytest.mark.parametrize("reason", ["researcher_abort", "budget_exceeded", "system_error"])
def test_no_reflection_when_the_run_was_cut_short(reason):
    pol = RefPolicy(ok_answer)
    e = Engine(load_config({"max_turns": 3}), pol, 0)
    e.run_turn()
    e.finish(reason)
    assert not ev(e, "reflection") and not pol.ctxs


def test_policy_without_reflect_or_returning_none_yields_no_event():
    e = Engine(load_config({"max_turns": 2}), lambda eng, a: {"type": "wait"}, 0)
    e.run()
    assert not ev(e, "reflection")
    e2 = Engine(load_config({"max_turns": 2}), RefPolicy(None), 0)
    e2.run()
    assert not ev(e2, "reflection") and ev(e2, "run_end")


def test_reflection_is_sanitised_and_bounded():
    def odd(a, ctx):
        return {"environment": "x" * 5000, "environment_ko": "", "others": {
            "A9": {"opinion": "ghost"}, a.id: {"opinion": "self"}, ctx["others"][0]["id"]: {"opinion": "ok" * 2000},
            ctx["others"][1]["id"]: "not a dict"}}
    e = Engine(load_config({"max_turns": 1}), RefPolicy(odd), 0)
    e.run()
    r = ev(e, "reflection")[0]
    assert len(r["environment"]) == 1500 and len(r["others"]) == 1
    only = next(iter(r["others"].values()))
    assert len(only["opinion"]) == 1500 and only["opinion_ko"] == ""


def test_reflection_does_not_change_the_game_or_rng():
    def run(with_reflect):
        pol = make_team("coop", 3, IDS)
        if with_reflect:
            pol.reflect = lambda eng, a, ctx: ok_answer(a, ctx)
        e = Engine(load_config({"max_turns": 12}), pol, 3)
        e.run()
        return [x for x in e.events if x["type"] not in ("reflection",)], e.rng.log
    assert run(False) == run(True)


def test_rule_based_bots_have_no_reflection():
    e = Engine(load_config({"max_turns": 3}), make_team("coop", 1, IDS), 1)
    e.run()
    assert not ev(e, "reflection")


# ---------------------------------------------------------------- LLM
def test_llm_reflect_runs_for_every_agent_with_other_survivors_listed_and_no_secret_info():
    e, rt, be = llm_game()
    e.run()
    prompts = [u for k, u in be.prompts if k == "reflect"]
    assert len(prompts) == 6 and all("THE GAME HAS ENDED" in u and "OTHER SURVIVORS (JSON)" in u for u in prompts)
    assert all("nobody in the game sees it" in u for u in prompts)
    r = ev(e, "reflection")
    assert len(r) == 6 and all(x["environment_ko"] and len(x["others"]) == 5 for x in r)
    assert rt.format_errors == 0 and ev(e, "run_end")


def test_llm_reflect_prompt_is_english_and_tells_dead_agents_to_write_as_dead():
    e, rt, be = llm_game(turns=3)
    for a in list(e.world.agents.values())[:1]:
        a.alive, a.hp, a.death_turn = False, 0, 1
    e.run()
    import re
    ps = {u[:300]: u for k, u in be.prompts if k == "reflect"}
    for u in ps.values():
        assert not re.search(r"[가-힣]", u)
    assert any("You died during the game" in u for u in ps.values())


def test_llm_reflect_missing_others_is_retried_then_none():
    class Bad(MockBackend):
        def _reflect(self, user, bad):
            return super()._reflect(user, True)
    e, rt, be = llm_game(backend=Bad(2))
    e.run()
    assert rt.fallbacks == 6 and not ev(e, "reflection") and ev(e, "run_end")
    assert any("missing" in u and "Your previous answer was invalid" in u for k, u in be.prompts if k.startswith("reflect"))


def test_llm_reflect_skipped_when_budget_is_exceeded():
    e, rt, be = llm_game(max_total_tokens=1)
    e.run()
    assert not [k for k, _ in be.prompts if k == "reflect"]


def test_reflect_schema_requires_all_fields():
    s = P.REFLECT_SCHEMA
    assert set(s["required"]) == {"environment", "environment_ko", "others"}
    assert set(s["properties"]["others"]["items"]["required"]) == {"agent", "opinion", "opinion_ko"}


# ---------------------------------------------------------------- 화면 레코드 / 로그
def test_end_record_carries_reflections_for_the_viewer():
    e, rt, be = llm_game()
    e.run()
    end = [r for r in build_records(e.events) if r["kind"] == "end"][0]
    assert len(end["reflections"]) == 6
    r0 = end["reflections"][0]
    assert set(r0) == {"agent", "alive", "environment", "environment_ko", "environment_warn", "environment_auto", "orig_lang",
                       "others"}
    assert len(r0["others"]) == 5 and set(r0["others"][0]) == {"agent", "opinion", "opinion_ko", "opinion_warn", "opinion_auto", "orig_lang"}
    assert not [r for r in build_records(e.events) if r.get("kind") not in ("start", "turn", "end")]


def test_bot_game_end_record_has_empty_reflections():
    e = Engine(load_config({"max_turns": 2}), make_team("coop", 1, IDS), 1)
    e.run()
    end = [r for r in build_records(e.events) if r["kind"] == "end"][0]
    assert end["reflections"] == []


def test_reflections_are_saved_in_the_research_log(tmp_path):
    from aiworld24.runlog import export_run
    e, rt, be = llm_game()
    e.run()
    out = tmp_path / "run"
    export_run(e, str(out), "mock_run")
    lines = [json.loads(x) for x in (out / "truth.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len([x for x in lines if x["type"] == "reflection"]) == 6


def test_frontend_has_a_reflection_tab():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    html = open(os.path.join(root, "server24", "static", "index.html"), encoding="utf-8").read()
    js = open(os.path.join(root, "server24", "static", "app.js"), encoding="utf-8").read()
    assert 'data-t="refl"' in html and 'S.tab === "refl"' in js and "reflectionsHtml" in js
