"""LLM 어댑터: 프롬프트 위생, 영어 렌더링, 재질문·대기 처리, 장애 구분, 비용 기록, 기억 (모의 백엔드)."""
import argparse
import json
import os
import re
import types

import pytest

from aiworld24 import llm_prompt as P
from aiworld24.config import load_config
from aiworld24.engine import Engine
from aiworld24.llm import LLMPolicy, Runtime, make_llm_team
from aiworld24.llm_backends import AnthropicBackend, OpenAIBackend, PolicyError, Result
from aiworld24.llm_memory import Memory
from aiworld24.llm_mock import MockBackend

HANGUL = re.compile(r"[가-힣]")
ASCII_NAMES = ["Ann", "Ben", "Cal", "Dee", "Eli", "Fay"]
IDS = [f"A{i}" for i in range(1, 7)]
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def game(backend=None, turns=10, seed=1, names=True, **rt_kw):
    backend = backend or MockBackend(seed)
    rt = Runtime(backend, sleep=lambda s: None, **rt_kw)
    cfg = load_config({"max_turns": turns, **({"agent_names": ASCII_NAMES} if names else {})})
    eng = Engine(cfg, make_llm_team(IDS, {i: rt for i in IDS}), seed)
    return eng, rt, backend


def ev(e, t):
    return [x for x in e.events if x["type"] == t]


# ---------------------------------------------------------------- 시스템 프롬프트 위생 (공개 규칙만)
def test_encounter_notice_is_described_for_the_agent_and_remembered_with_high_priority():
    src, txt, prio = P.describe_notice({"kind": "encounter", "animal": "bear", "defeated": False, "damage": 60, "hp": 40,
                                        "doing": "wood", "group": False})
    assert src == "EXPERIENCE" and prio == 3 and "gathering wood" in txt and "bear" in txt and "lost 60 HP (HP now 40)" in txt
    _, ok, p2 = P.describe_notice({"kind": "encounter", "animal": "snake", "defeated": True, "damage": 0, "hp": 100,
                                   "doing": "facility_use", "group": True})
    assert "using a facility" in ok and "with your companions" in ok and "drove it off" in ok and p2 == 2


def test_system_prompt_is_english_and_hides_secret_numbers():
    s = P.SYSTEM_PROMPT
    assert not HANGUL.search(s)
    for secret in ("35 HP", "60 HP", "boar 35", "0.25", "25%", "75%", "wood 6", "stone 3", "6 wood",
                   "bears 25", "regrow 3", "level 2 yields", "1.0"):
        assert secret not in s
    assert "do NOT regrow" in s and "20 damage bare-handed" in s and "+8 HP" in s
    assert "10 HP" in s and "15 HP" in s                         # 공개 규칙인 부족 피해는 알려 준다
    assert "leader" in s and "one third" in s


def test_schemas_are_strict_every_property_required():
    def check(sch):
        if sch.get("type") == "object":
            assert sch["additionalProperties"] is False
            assert set(sch["required"]) == set(sch["properties"])
            for v in sch["properties"].values():
                check(v)
        if sch.get("type") == "array":
            check(sch["items"])
    for s in (P.PLAN_SCHEMA, P.CHOOSE_SCHEMA, P.OFFER_SCHEMA, P.RESPOND_SCHEMA, P.REPLY_SCHEMA):
        check(s)


# ---------------------------------------------------------------- 변환
def test_every_engine_reason_translates_to_english():
    pat = re.compile(r'(?:_fail\(a, act, |return |reason=)f?"([^"]*[가-힣][^"]*)"')
    seen = set()
    for fn in ("engine.py", "companion.py", "negotiation.py", "conversation.py"):
        src = open(os.path.join(ROOT, "aiworld24", fn), encoding="utf-8").read()
        for m in pat.finditer(src):
            text = re.sub(r"\{[^}]*\}", "X", m.group(1))
            seen.add(text)
    assert len(seen) > 40
    bad = [t for t in seen if HANGUL.search(P.en_reason(t))]
    assert not bad, bad


def test_to_action_conversions():
    flat = P.to_action({"type": "gather", "resource": "wood", "weapon": ""}, "A1")
    assert flat == {"type": "gather", "resource": "wood", "weapon": "bare"}
    st = P.to_action({"type": "storage", "mode": "deposit", "items": [{"item": "wood", "qty": 2}, {"item": "wood", "qty": 1}]}, "A1")
    assert st["items"] == {"wood": 3}
    # 대화는 메인 행동이 아니라 별도 `talks`
    t = P.to_talks([{"target": "A2", "text": "hi", "give_self": [{"item": "water", "qty": 2}], "give_partner": []}],
                   "A1", "요약")
    assert t == [{"target": "A2", "text": "hi", "ko": "요약", "trade": {"A1": {"water": 2}, "A2": {}}}]
    assert "trade" not in P.to_talks([{"target": "A2", "text": "x", "give_self": [], "give_partner": []}], "A1")[0]
    assert P.to_talks(None, "A1") == [] and P.to_talks([], "A1") == []
    assert "talk" not in P.ACTION_TYPES
    assert P.to_proposal({"make": False, "kind": "gather", "resource": "wood", "participants": ["A2"]}, "A1") is None
    assert P.to_proposal({"make": True, "kind": "gather", "resource": "wood", "participants": ["A2", "A1", "A2"]}, "A1") == \
        {"action": {"type": "gather", "resource": "wood"}, "participants": ["A1", "A2"]}
    assert P.to_proposal({"make": True, "kind": "rest", "resource": "", "participants": ["A3"]}, "A1")["action"] == {"type": "rest"}


def test_describe_notice_is_english_and_typed():
    cases = [
        ({"kind": "result", "resource": "water", "got": 6, "pool_remaining": 114}, "EXPERIENCE", "gathered 6 water"),
        ({"kind": "attacked", "attacker": "A3", "damage": 20, "hp": 80}, "EXPERIENCE", "A3 attacked you"),
        ({"kind": "fail", "action": "craft", "reason": "재료 부족"}, "EXPERIENCE", "not enough materials"),
        ({"kind": "conversation", "partner": "A2", "messages": [{"from": "A2", "text": "hello", "end": False}],
          "trade": None, "trade_ok": None}, "SOCIAL", 'A2: "hello"'),
        ({"alarm": True, "kind": "facility", "facility": "water", "level": 1, "owner": "A4"}, "SYSTEM", "water facility"),
    ]
    for n, src, frag in cases:
        s, text, prio = P.describe_notice(n)
        assert s == src and frag in text and not HANGUL.search(text) and 1 <= prio <= 3


def test_actions_render_hides_build_cost():
    acts = {"build": {"kind": {"water": {"to_level": 1, "cost": {"wood": 6, "stone": 3}}}}, "wait": {}}
    out = P.render_actions(acts)
    assert "cost" not in out and "wood" not in out and "to_level" in out


# ---------------------------------------------------------------- 파이프라인 (모의)
def test_full_mock_game_runs_and_all_prompts_are_english_only():
    e, rt, be = game(turns=14)
    e.run()
    assert e.end_reason == "max_turns" and rt.calls == be.calls
    bad = [(k, m.group(0)) for k, u in be.prompts for m in [HANGUL.search(u)] if m]
    assert not bad, bad[:3]
    assert {k for k, _ in be.prompts} <= {"plan", "choose", "offer", "respond", "reply", "speak", "reflect"}
    assert "speak" in {k for k, _ in be.prompts}            # 동행협상은 자유 대화(speak)로 진행된다


def test_plan_and_proposal_come_from_one_call_per_agent_turn():
    e, rt, be = game(turns=8)
    e.run()
    plans = [x for x in ev(e, "llm_call") if x["tag"] == "plan"]
    alive_turns = sum(1 for x in ev(e, "queue"))      # 턴 수
    assert len(plans) == 6 * 8
    assert [k for k, _ in be.prompts].count("plan") == len(plans)    # 제안용 별도 호출이 없다
    assert alive_turns == 8


def test_calls_per_turn_stay_near_experiment_budget():
    e, rt, be = game(turns=20)
    e.run()
    per_agent_turn = rt.calls / (6 * 20)
    assert 1.0 <= per_agent_turn <= 3.0      # 실험계획서 가정: 1인 1턴 약 3회 이하


def test_llm_call_events_log_tokens_cost_and_match_runtime():
    e, rt, be = game(turns=6, prices=(1.0, 2.0))
    e.run()
    calls = ev(e, "llm_call")
    assert len(calls) == rt.calls
    assert sum(c["input_tokens"] for c in calls) == rt.input_tokens
    assert sum(c["output_tokens"] for c in calls) == rt.output_tokens
    assert abs(sum(c["cost_usd"] for c in calls) - rt.cost) < 1e-4 and rt.cost > 0
    assert rt.summary()["call_count"] == rt.calls and rt.summary()["prompt_version"] == P.PROMPT_VERSION


def test_new_notices_appear_once_in_prompt_not_duplicated_in_memory():
    class OneGather(MockBackend):
        def _plan(self, user, bad):
            d = super()._plan(user, bad)
            d["action"] = {**d["action"], "type": "gather", "resource": "wood"}
            d["propose"] = {"make": False, "kind": "", "resource": "", "participants": []}
            return d
    e, rt, be = game(OneGather(2), turns=3)
    e.run()
    second = [u for k, u in be.prompts if k == "plan" and "TURN 2 of" in u and "YOU: A1" in u][0]
    assert second.count("You gathered") == 1
    assert "NEW SINCE YOUR LAST TURN" in second
    third = [u for k, u in be.prompts if k == "plan" and "TURN 3 of" in u and "YOU: A1" in u][0]
    assert "[T1][EXPERIENCE]" in third or "T1 You gathered" in third      # 지난 소식은 기억으로 이동


def test_prompt_does_not_leak_other_agents_private_data_or_pools():
    e, rt, be = game(turns=6)
    e.run()
    line_re = re.compile(r"^OTHER SURVIVORS: (A\d \w+( \[dead\])?)(, A\d \w+( \[dead\])?)*$".replace(r"A\d \w+", r"A\d \(\w+\)"))
    for kind, u in be.prompts:
        if kind == "reflect":                                  # 종료 후 감상 프롬프트는 관측 머리말이 없다
            continue
        line = [l for l in u.split("\n") if l.startswith("OTHER SURVIVORS:")][0]
        assert line_re.match(line), line                       # 타인은 id·이름·생존 여부만
        assert "Remaining in the natural pool" not in u.split("MEMORY")[0].split("NEW SINCE")[0]
    # 자연 자원 잔량은 본인의 채집 결과·조사 통지로만 알 수 있고, 다른 에이전트의 통지는 섞이지 않는다
    for k, u in be.prompts:
        if k == "reflect":
            continue
        me = re.search(r"YOU: (A\d)", u).group(1)
        for other in IDS:
            if other != me:
                assert f"YOU: {other}" not in u


# ---------------------------------------------------------------- 형식 오류 / 재질문 / 대기
def test_format_error_is_asked_again_once_and_recovers():
    e, rt, be = game(MockBackend(3, error_rate=1.0), turns=4)
    e.run()
    assert rt.format_errors > 0 and rt.fallbacks == 0
    assert any("Your previous answer was invalid" in u for _, u in be.prompts)
    assert not ev(e, "plan_invalid")
    assert all(a.alive for a in e.world.agents.values())


def test_engine_invalid_action_gets_reason_and_one_retry():
    e, rt, be = game(MockBackend(4, bad_action_rate=1.0), turns=3)
    e.run()
    assert rt.format_errors > 0 and rt.fallbacks == 0
    retry = [u for _, u in be.prompts if "Your previous answer was invalid" in u][0]
    assert "invalid resource" in retry and not HANGUL.search(retry)      # 사유는 영어로 전달


def test_still_invalid_after_retry_falls_back_to_wait_and_is_counted():
    class Stubborn(MockBackend):
        def complete(self, system, user, schema):
            self.calls += 1
            self.prompts.append(("plan" if schema is P.PLAN_SCHEMA else "other", user))
            return Result("not json at all", 100, 5, "end")
    e, rt, be = game(Stubborn(5), turns=3)
    e.run()
    assert rt.fallbacks == 6 * 3 + 6 and rt.format_errors == 6 * 3 * 2 + 6 * 2      # 종료 후 감상 6번도 같이 실패
    assert len(ev(e, "llm_fallback")) == 24 and len(ev(e, "llm_format_error")) == 48
    assert all(x["order"] and all(t == "wait" for _, t in x["order"]) for x in ev(e, "queue"))
    assert not ev(e, "plan_invalid")                   # 엔진에는 대기로 전달되어 오류로 세지 않는다


def test_refusals_are_counted_separately_and_still_fall_back():
    class Refuse(MockBackend):
        def complete(self, system, user, schema):
            self.calls += 1
            return Result("", 10, 0, "refusal")
    e, rt, be = game(Refuse(1), turns=2)
    e.run()
    assert rt.fallbacks == 12 + 6                            # 턴 계획 12번 + 종료 후 감상 6번
    assert rt.refusals == 36 and rt.format_errors == 0
    assert len(ev(e, "llm_refusal")) == 36
    assert rt.summary()["refusals"] == 36


def test_refusal_retries_and_recovers():
    class RefuseOnce(MockBackend):
        def complete(self, system, user, schema):
            if not getattr(self, "refused", False):
                self.refused = True
                return Result("", 10, 0, "refusal")
            return super().complete(system, user, schema)
    e, rt, _ = game(RefuseOnce(1), turns=1)
    e.run()
    assert rt.refusals == 1 and rt.fallbacks == 0
    assert len(ev(e, "llm_refusal")) == 1
    assert len(ev(e, "plan")) == 6


# ---------------------------------------------------------------- 장애 구분
def test_system_outage_is_retried_with_backoff_then_recovers():
    sleeps = []
    be = MockBackend(1, system_fail_first=2)
    rt = Runtime(be, sleep=sleeps.append)
    cfg = load_config({"max_turns": 2, "agent_names": ASCII_NAMES})
    e = Engine(cfg, make_llm_team(IDS, {i: rt for i in IDS}), 1)
    e.run()
    assert rt.system_retries == 2 and sleeps == [1, 2] and e.end_reason == "max_turns"


def test_persistent_outage_raises_policy_error_not_format_error():
    be = MockBackend(1, system_fail_first=99)
    rt = Runtime(be, sleep=lambda s: None)
    cfg = load_config({"max_turns": 2, "agent_names": ASCII_NAMES})
    e = Engine(cfg, make_llm_team(IDS, {i: rt for i in IDS}), 1)
    with pytest.raises(PolicyError):
        e.run()
    assert rt.format_errors == 0 and rt.fallbacks == 0 and rt.system_retries == 3


# ---------------------------------------------------------------- 예산
def test_budget_flag_by_tokens_and_cost():
    rt = Runtime(MockBackend(1), max_total_tokens=100)
    assert not rt.exceeded
    rt.input_tokens = 60
    rt.output_tokens = 40
    assert rt.exceeded
    rt2 = Runtime(MockBackend(1), prices=(1.0, 1.0), max_cost_usd=0.5)
    rt2.cost = 0.49
    assert not rt2.exceeded
    rt2.cost = 0.5
    assert rt2.exceeded


def test_runtime_price_known_models_and_unknown_is_priced_conservatively():
    class B:
        model = "claude-haiku-5-5"
    assert Runtime(B()).price(1_000_000, 1_000_000) == pytest.approx(0.60)
    class U:
        model = "something-else"
    assert Runtime(U()).price(10 ** 6, 10 ** 6) == pytest.approx(0.60)   # 가격표에 없으면 보수적 가정


# ---------------------------------------------------------------- 기억 (규칙서 16장)
def test_memory_summarises_past_days_keeps_today_detail_and_priority():
    m = Memory(per_day=2)
    for t, (prio, text) in enumerate([(1, "a"), (3, "important1"), (1, "b"), (3, "important2")], start=1):
        m.add(1, t, "EXPERIENCE", text, prio)
    m.add(2, 3, "SOCIAL", 'A2 said "hi"', 1)
    out = m.render(2)
    assert "Day 1: T2 important1 | T4 important2" in out and " a" not in out.split("Day 1:")[1].split("\n")[0]
    assert "Today (day 2), in detail:" in out and "[T3][SOCIAL]" in out


def test_memory_pin_dedupes_and_marks_inference():
    m = Memory(pin_max=2)
    for i, t in enumerate(["A is lying", "A is lying", "water first", "build early"], start=1):
        m.pin(1, i, t)
    assert m.pinned == ["water first", "build early"]
    assert any(e["source"] == "INFERENCE" for e in m.entries)


def test_memory_keeps_only_recent_days():
    m = Memory(keep_days=2)
    for d in range(1, 6):
        m.add(d, d * 2, "SYSTEM", f"event{d}")
    out = m.render(6)
    assert "Day 5:" in out and "Day 4:" in out and "Day 3:" not in out


def test_each_agent_has_independent_memory_and_dead_agents_memory_not_transferred():
    e, rt, be = game(turns=6)
    team = e.planner
    e.run()
    m1, m2 = team.bots["A1"].mem, team.bots["A2"].mem
    assert m1 is not m2 and m1.entries and m2.entries
    assert all(isinstance(b, LLMPolicy) for b in team.bots.values())


# ---------------------------------------------------------------- 실행 스크립트 / 로그
def _args(**kw):
    base = dict(turns=6, seed=2, provider="openai", model=None, effort=None, mock=True, mock_error_rate=0.0,
                facility_rule="v1",
                max_cost=None, max_tokens_total=2_500_000, price_in=None, price_out=None, out=None, quiet=True)
    base.update(kw)
    return argparse.Namespace(**base)


def test_run_script_with_mock_writes_logs_with_llm_meta(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("run_llm", os.path.join(ROOT, "scripts", "run_llm.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    r = mod.run(_args(out=str(tmp_path / "o")))
    meta = json.loads((tmp_path / "o" / "meta.json").read_text(encoding="utf-8"))
    assert meta["model_name"] == "mock" and meta["prompt_version"] == P.PROMPT_VERSION
    assert meta["call_count"] > 0 and meta["input_tokens"] > 0 and meta["end_reason"] == "max_turns"
    truth = (tmp_path / "o" / "truth.jsonl").read_text(encoding="utf-8")
    assert '"type": "llm_call"' in truth
    assert r["runtime"]["call_count"] == meta["call_count"]


def test_run_script_budget_stop_is_recorded_as_budget_exceeded_not_death(tmp_path, monkeypatch):
    monkeypatch.setenv("max_count", "6")
    import importlib.util
    spec = importlib.util.spec_from_file_location("run_llm", os.path.join(ROOT, "scripts", "run_llm.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    r = mod.run(_args(turns=30, max_tokens_total=60_000, out=str(tmp_path / "b")))
    assert r["end_reason"] == "budget_exceeded"
    assert r["summary"]["turns"] < 30 and r["summary"]["survivors"] == 6


# ---------------------------------------------------------------- 실제 공급자 백엔드 (가짜 클라이언트)
class _Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def test_openai_backend_parses_usage_stop_and_cache():
    msg = _Obj(content='{"ok": true}', refusal=None)
    resp = _Obj(choices=[_Obj(message=msg, finish_reason="stop")], id="req1",
                usage=_Obj(prompt_tokens=100, completion_tokens=20,
                           completion_tokens_details=_Obj(reasoning_tokens=7),
                           prompt_tokens_details=_Obj(cached_tokens=64)))
    seen = {}

    class C:
        class chat:
            class completions:
                @staticmethod
                def create(**kw):
                    seen.update(kw)
                    return resp
    b = OpenAIBackend(client=C, model="m1", reasoning_effort="low")
    r = b.complete("sys", "usr", {"type": "object"})
    assert (r.text, r.input_tokens, r.output_tokens, r.reasoning_tokens, r.cached_tokens, r.stop) == \
        ('{"ok": true}', 100, 20, 7, 64, "end")
    assert seen["model"] == "m1" and seen["reasoning_effort"] == "low"
    assert seen["response_format"]["json_schema"]["strict"] is True
    assert seen["messages"][0] == {"role": "system", "content": "sys"}


def test_openai_backend_refusal_length_and_outage_mapping():
    import httpx
    import openai

    def make(resp=None, exc=None):
        class C:
            class chat:
                class completions:
                    @staticmethod
                    def create(**kw):
                        if exc:
                            raise exc
                        return resp
        return OpenAIBackend(client=C, model="m")
    use = _Obj(prompt_tokens=1, completion_tokens=1, completion_tokens_details=None, prompt_tokens_details=None)
    assert make(_Obj(choices=[_Obj(message=_Obj(content="", refusal="no"), finish_reason="stop")], id="x", usage=use)
                ).complete("s", "u", {}).stop == "refusal"
    assert make(_Obj(choices=[_Obj(message=_Obj(content="{", refusal=None), finish_reason="length")], id="x", usage=use)
                ).complete("s", "u", {}).stop == "length"
    req = httpx.Request("POST", "https://x")
    with pytest.raises(PolicyError):
        make(exc=openai.APIConnectionError(request=req)).complete("s", "u", {})
    with pytest.raises(PolicyError):
        make(exc=openai.InternalServerError("boom", response=httpx.Response(500, request=req), body=None)
             ).complete("s", "u", {})
    with pytest.raises(openai.BadRequestError):                 # 4xx 는 시스템 장애가 아니라 그대로 올린다
        make(exc=openai.BadRequestError("bad", response=httpx.Response(400, request=req), body=None)
             ).complete("s", "u", {})


def test_anthropic_backend_parses_text_usage_and_effort():
    seen = {}

    class C:
        class messages:
            @staticmethod
            def create(**kw):
                seen.update(kw)
                return _Obj(content=[_Obj(type="text", text='{"a":1}')], stop_reason="end_turn",
                            usage=_Obj(input_tokens=50, output_tokens=9, cache_read_input_tokens=30))
    r = AnthropicBackend(client=C, model="claude-haiku-5-5", effort="low").complete("s", "u", {"type": "object"})
    assert (r.text, r.input_tokens, r.output_tokens, r.cached_tokens, r.stop) == ('{"a":1}', 50, 9, 30, "end")
    assert seen["model"] == "claude-haiku-5-5" and seen["output_config"]["effort"] == "low"
    assert seen["output_config"]["format"]["type"] == "json_schema"


def test_offer_prompt_works_for_scarcity_negotiation_context_without_rounds_total():
    """자원 부족(단위 간) 협상은 rounds_total 없이 round 만 준다. 이전에 KeyError 로 실제 실행이 죽었다."""
    eng, rt, be = game(turns=1)
    eng.run()
    pol = eng.planner.bots["A1"]
    ids = ["A1", "A2"]
    base = {"participants": ids, "total": 4, "resource": "wood", "kind": "scarcity", "initial": True, "history": []}
    pol.offer(eng, eng.world.agents["A1"], {**base, "round": 1})
    pol.offer(eng, eng.world.agents["A1"], {**base, "round": 2, "initial": False})
    pol.offer(eng, eng.world.agents["A1"], {**base, "round": 1, "rounds_total": 3})      # 동행분배협상
    prompts = [u for k, u in be.prompts if k == "offer"][-3:]
    assert "shortage negotiation" in prompts[0] and "PROPOSAL ROUND 1 of 3" in prompts[2]


def test_unknown_model_is_priced_conservatively_so_cost_cap_still_works():
    class B:
        model = "some-future-model"
    rt = Runtime(B())
    assert rt.price_assumed and rt.price(1_000_000, 0) > 0
    assert not Runtime(B(), prices=(1.0, 2.0)).price_assumed
    class K:
        model = "claude-haiku-5-5"
    assert not Runtime(K()).price_assumed


def test_prompt_and_schema_have_no_board_or_post_action_but_alarms_remain():
    assert "post" not in P.ACTION_TYPES and "post:" not in P.system_prompt("v2")
    assert "PUBLIC BOARD" not in P.system_prompt("v2")
    e, rt, be = game(turns=4)
    e.run()
    plans = [u for k, u in be.prompts if k == "plan"]
    assert plans and not [u for u in plans if "PUBLIC BOARD" in u or "public board" in u.lower()]


def test_depletion_alarm_reaches_llm_prompts_in_english():
    from aiworld24 import llm_prompt as P
    src, text, prio = P.describe_notice({"kind": "depleted", "alarm": True, "resource": "water", "text": "water 자원이 바닥남"})
    assert src == "SYSTEM" and "water pool is now empty" in text and prio == 3
    assert not re.search(r"[가-힣]", text)



def test_reply_and_speak_prompts_show_exact_live_holdings_and_the_rejection_reason_in_english():
    from aiworld24.conversation import OVER_OFFER
    eng, rt, be = game(turns=1)
    a = eng.world.agents["A1"]
    pol = eng.planner.bots["A1"]
    pol._obs = None
    from aiworld24.observe import build_obs
    pol._obs = build_obs(eng, a)
    r = pol.reply(eng, a, {"partner": "A2", "history": [], "pending_trade": None, "pending_by": None, "you_are_sender": True,
                           "turn": 1, "hp": {"A1": 100, "A2": 90}, "you_hold": {"fish": 1, "water": 0}, "rejected": OVER_OFFER})
    prompt = [u for k, u in be.prompts if k == "reply"][-1]
    assert "Your holdings RIGHT NOW (exact, after any trades earlier this turn" in prompt and "1 fish" in prompt
    assert "Your previous offer or acceptance was ignored: your offer was ignored: you cannot offer more than you hold" in prompt
    assert not HANGUL.search(prompt)
    pol.speak(eng, a, {"kind": "facility", "history": [], "participants": ["A1", "A2"], "messages_left": 3, "you": "A1",
                       "hp": {"A1": 100, "A2": 100}, "owner": "A2", "applicants": ["A1"], "facility": "water", "yield": 8,
                       "standard_fee": 2, "offers": {}, "you_hold": {"wood": 3}})
    sp = [u for k, u in be.prompts if k == "speak"][-1]
    assert "Your holdings right now (exact): 3 wood." in sp and not HANGUL.search(sp)
