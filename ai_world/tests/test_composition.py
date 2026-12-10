"""에이전트별 모델 구성(.env): 파싱·검증·배정, Gemini/Grok 백엔드, 서버 llm 모드, CLI mixed."""
import argparse
import importlib.util
import json
import os
import time
import types

import pytest
from fastapi.testclient import TestClient

import server24.app as srv
from aiworld24 import composition as comp
from aiworld24.config import configured_agents
from aiworld24.llm_backends import (OpenAIBackend, OpenAICompatBackend, PROVIDERS, make_backend, parse_model_spec)
from aiworld24.llm_mock import MockBackend

REAL_BUILD_TEAM = comp.build_team          # CLI 시험에서 comp.build_team 을 바꿔 끼워도 원본을 부를 수 있게
KEYS = {"ANTHROPIC_API_KEY": "k1", "OPENAI_API_KEY": "k2", "GEMINI_API_KEY": "k3", "XAI_API_KEY": "k4"}


def env(**kw):
    return {**KEYS, **kw}


# ---------------------------------------------------------------- 모델 이름 -> 공급자
@pytest.mark.parametrize("spec,prov,model", [
    ("claude-haiku-5-5", "anthropic", "claude-haiku-5-5"), ("gpt-6-luna", "openai", "gpt-6-luna"),
    ("o3-mini", "openai", "o3-mini"), ("gemini-2.5-flash", "google", "gemini-2.5-flash"),
    ("grok-4", "xai", "grok-4"), ("xai:my-model", "xai", "my-model"), ("gemini:x", "google", "x"),
    ("grok:y", "xai", "y"), ("openai:z", "openai", "z"), ("Claude-X", "anthropic", "Claude-X")])
def test_provider_is_detected_from_model_name_or_explicit_prefix(spec, prov, model):
    assert parse_model_spec(spec) == (prov, model)


@pytest.mark.parametrize("bad", ["", "  ", "llama-3", "foo:bar", "xai:"])
def test_unknown_or_empty_model_is_rejected(bad):
    with pytest.raises(ValueError):
        parse_model_spec(bad)


# ---------------------------------------------------------------- .env 읽기
def test_defaults_are_zero_and_slots_are_a_to_z():
    slots = comp.read_composition({})
    assert [s.slot for s in slots] == list("ABCDEFGHIJKLMNOPQRSTUVWXYZ") and all(s.count == 0 and s.model is None for s in slots)


def test_reads_models_and_counts_case_insensitively():
    slots = comp.read_composition({"agent_A": "claude-haiku-5-5", "AGENT_B": "gemini-2.5-flash", "A_count": "2",
                                   "b_count": "4", "C_count": ""})
    a, b, c = slots[0], slots[1], slots[2]
    assert (a.provider, a.count) == ("anthropic", 2) and (b.provider, b.count) == ("google", 4) and c.count == 0


@pytest.mark.parametrize("raw", ["-1", "x", "1.5"])
def test_bad_count_is_reported(raw):
    s = comp.read_composition({"A_count": raw})[0]
    assert s.error and "A_count" in s.error
    assert comp.check(comp.read_composition({"A_count": raw}), {}, 6)


def test_unknown_model_name_is_reported_on_that_slot():
    s = comp.read_composition({"agent_A": "llama-3", "A_count": "6"})[0]
    assert s.error and "공급자를 알 수 없습니다" in s.error


# ---------------------------------------------------------------- 합계 6 검사(아니면 실행 안 함)
def good():
    return comp.read_composition(env(agent_A="claude-haiku-5-5", agent_B="gemini-2.5-flash", A_count="3", B_count="3"))


def test_sum_must_equal_number_of_agents():
    slots = good()
    assert comp.check(slots, comp.default_counts(slots), 6, env()) is None
    for counts in ({"A": 3, "B": 2}, {"A": 3, "B": 4}, {}, {"A": 6}, {"B": 5, "A": 0}):
        err = comp.check(slots, counts, 6, env())
        if sum(counts.values()) == 6:
            assert err is None
        else:
            assert err and "정확히 같아야" in err


def test_counts_can_be_changed_from_the_env_defaults_as_long_as_the_sum_is_six():
    slots = good()
    assert comp.check(slots, {"A": 1, "B": 5}, 6, env()) is None
    assert comp.check(slots, {"A": 0, "B": 6}, 6, env()) is None


def test_slot_with_agents_but_no_model_cannot_run():
    err = comp.check(good(), {"A": 3, "B": 2, "C": 1}, 6, env())
    assert err and "agent_C" in err


def test_missing_api_key_for_a_used_provider_blocks_the_run_and_never_names_the_value():
    slots = comp.read_composition({"agent_A": "grok-4", "A_count": "6"})
    err = comp.check(slots, {"A": 6}, 6, {})
    assert err and "XAI_API_KEY" in err
    assert comp.check(slots, {"A": 6}, 6, {"GROK_API_KEY": "secret-value"}) is None
    assert "secret-value" not in str(comp.public_view(slots, 6, {"GROK_API_KEY": "secret-value"}))


def test_unused_slot_does_not_need_a_key_or_a_valid_model_but_a_bad_slot_blocks():
    slots = comp.read_composition(env(agent_A="claude-haiku-5-5", A_count="6", agent_B="llama"))
    assert comp.check(slots, {"A": 6}, 6, env())          # B 의 모델 이름이 잘못되어 있으면 실행하지 않는다
    slots2 = comp.read_composition({"agent_A": "claude-haiku-5-5", "ANTHROPIC_API_KEY": "k"})
    assert comp.check(slots2, {"A": 6}, 6, {"ANTHROPIC_API_KEY": "k"}) is None


def test_unknown_slot_and_negative_counts_are_rejected():
    slots = good()
    assert comp.check(slots, {"G": 6}, 6, env()) and comp.check(slots, {"A": -1, "B": 7}, 6, env())
    assert comp.check(slots, {"A": True, "B": 5}, 6, env())


# ---------------------------------------------------------------- 배정
def test_agents_are_assigned_in_slot_order():
    slots = good()
    a = comp.assign(slots, {"A": 2, "B": 4}, [f"A{i}" for i in range(1, 7)])
    assert [a[f"A{i}"]["slot"] for i in range(1, 7)] == ["A", "A", "B", "B", "B", "B"]
    assert a["A1"]["provider"] == "anthropic" and a["A3"]["model"] == "gemini-2.5-flash"


def test_public_view_has_provider_labels_and_key_status_but_no_secrets():
    v = comp.public_view(good(), 6, env())
    assert v["total"] == 6 and v["error"] is None and v["num_agents"] == 6
    assert v["slots"][0]["provider_label"] == "Claude" and v["slots"][1]["provider_label"] == "Gemini"
    assert v["slots"][0]["key_ok"] and not any("k1" in json.dumps(v) for _ in [0])


# ---------------------------------------------------------------- Gemini / Grok 백엔드
class FakeOpenAIClient:
    def __init__(self):
        self.kw = None
        outer = self

        class C:
            def create(self, **kw):
                outer.kw = kw
                msg = types.SimpleNamespace(content='{"ok": 1}', refusal=None)
                usage = types.SimpleNamespace(prompt_tokens=10, completion_tokens=5, completion_tokens_details=None,
                                              prompt_tokens_details=None)
                return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg, finish_reason="stop")],
                                             usage=usage, id="r1")
        self.chat = types.SimpleNamespace(completions=C())


@pytest.mark.parametrize("prov,param", [("google", "max_tokens"), ("xai", "max_completion_tokens")])
def test_compat_backends_use_their_own_token_parameter_and_json_schema(prov, param):
    cl = FakeOpenAIClient()
    b = OpenAICompatBackend(prov, client=cl, model="m-1")
    r = b.complete("sys", "user", {"type": "object"})
    assert r.text == '{"ok": 1}' and (r.input_tokens, r.output_tokens) == (10, 5) and b.name == prov
    assert cl.kw["model"] == "m-1" and cl.kw[param] == 4000
    assert ({"max_tokens", "max_completion_tokens"} - {param}).isdisjoint(cl.kw)
    assert cl.kw["response_format"]["json_schema"]["strict"] is True and "reasoning_effort" not in cl.kw


def test_compat_backend_does_not_read_the_openai_only_reasoning_env(monkeypatch):
    monkeypatch.setenv("OPENAI_REASONING_EFFORT", "high")
    b = OpenAICompatBackend("xai", client=FakeOpenAIClient(), model="grok-4")
    assert b.reasoning_effort is None
    assert OpenAICompatBackend("xai", client=FakeOpenAIClient(), model="grok-4", reasoning_effort="low").reasoning_effort == "low"


def test_plain_openai_backend_still_uses_max_completion_tokens():
    cl = FakeOpenAIClient()
    OpenAIBackend(client=cl, model="gpt-x").complete("s", "u", {"type": "object"})
    assert cl.kw["max_completion_tokens"] == 4000 and "max_tokens" not in cl.kw


def test_compat_backend_needs_a_model_and_a_key(monkeypatch):
    with pytest.raises(ValueError):
        OpenAICompatBackend("google", client=FakeOpenAIClient(), model=None)
    for k in PROVIDERS["xai"]["key_envs"]:
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(ValueError, match="XAI_API_KEY"):
        OpenAICompatBackend("xai", model="grok-4")


def test_compat_backends_point_at_the_providers_openai_compatible_endpoints(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.setenv("XAI_API_KEY", "x")
    g, x = make_backend("google", "gemini-2.5-flash"), make_backend("xai", "grok-4")
    assert "generativelanguage.googleapis.com" in str(g.client.base_url) and "api.x.ai" in str(x.client.base_url)


def test_make_backend_rejects_unknown_provider():
    with pytest.raises(ValueError):
        make_backend("nope", "m")


# ---------------------------------------------------------------- 팀 만들기 / 상한
class Tagged(MockBackend):
    """모의 백엔드에 모델 이름을 붙인다(같은 모델은 Runtime 을 공유하는지 확인용)."""

    def __init__(self, seed, model):
        super().__init__(seed)
        self.model = model


def factory(provider, model):
    return Tagged(1, f"{provider}/{model}")


def test_same_model_agents_share_one_runtime_and_different_models_get_their_own():
    slots = good()
    asg = comp.assign(slots, {"A": 4, "B": 2}, [f"A{i}" for i in range(1, 7)])
    policy, rts, by_model = comp.build_team(asg, 1000, 1.0, backend_factory=factory)
    assert len(rts) == 2 and {k: len(v) for k, v in by_model.items()} == {
        "anthropic/claude-haiku-5-5": 4, "google/gemini-2.5-flash": 2}
    assert policy.bots["A1"].rt is policy.bots["A4"].rt and policy.bots["A1"].rt is not policy.bots["A5"].rt


def test_two_slots_with_the_same_model_share_a_runtime():
    slots = comp.read_composition(env(agent_A="gpt-x", agent_B="gpt-x", A_count="3", B_count="3"))
    _, rts, by_model = comp.build_team(comp.assign(slots, {"A": 3, "B": 3}, [f"A{i}" for i in range(1, 7)]),
                                       backend_factory=factory)
    assert len(rts) == 1 and len(next(iter(by_model.values()))) == 6


def test_budget_is_checked_against_the_total_of_all_runtimes():
    class R:
        def __init__(self, t, c):
            self.input_tokens, self.output_tokens, self.cost = t, 0, c
    assert not comp.total_exceeded([R(400, 0.1), R(400, 0.1)], 1000, 1.0)
    assert comp.total_exceeded([R(400, 0.1), R(600, 0.1)], 1000, 1.0)
    assert comp.total_exceeded([R(1, 0.6), R(1, 0.5)], None, 1.0)
    assert not comp.total_exceeded([R(10 ** 9, 99)], None, None)


# ---------------------------------------------------------------- 서버 llm 모드
@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("max_count", "6")
    monkeypatch.setattr(srv, "LOGS", tmp_path / "logs")
    monkeypatch.setattr(srv, "BACKEND_FACTORY", factory)
    srv.HUB.run, srv.HUB.seq = None, 0
    for k in list(KEYS) + ["GOOGLE_API_KEY", "GROK_API_KEY", "MAX_TOKENS_TOTAL", "MAX_COST_USD"]:
        monkeypatch.delenv(k, raising=False)
    for s in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        for k in (f"agent_{s}", f"AGENT_{s}", f"{s}_count", f"{s}_COUNT"):
            monkeypatch.setenv(k, "")
    for k, v in {**KEYS, "agent_A": "claude-haiku-5-5", "agent_B": "gemini-2.5-flash", "A_count": "3", "B_count": "3"}.items():
        monkeypatch.setenv(k, v)
    c = TestClient(srv.app)
    yield c
    r = srv.HUB.run
    if r and r.running:
        r.stop.set()
        r.thread.join(timeout=30)
    srv.HUB.run = None


def start(c, **kw):
    return c.post("/api/v1/runs", json={"mode": "llm", "turns": 3, "seed": 1, "delay": 0, "confirm_paid": True, **kw})


def wait(c, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        s = c.get("/api/v1/status").json()
        if not s["running"] and s["run_id"]:
            return s
        time.sleep(0.05)
    raise AssertionError("timeout")


def test_meta_exposes_the_env_composition_without_secrets(client):
    r = client.get("/api/v1/meta")
    m = r.json()
    assert "k1" not in r.text and "k3" not in r.text
    c = m["composition"]
    # 웹 기본 인원은 0명이다. .env 의 모델 개수 합(6)이 선택한 인원과 다르면 화면이 오류를 보여 주고 사용자가 개수를 맞춘다
    assert c["total"] == 6 and c["num_agents"] == 0 and c["error"]
    assert [(s["slot"], s["model"], s["count"], s["key_ok"]) for s in c["slots"][:2]] == [
        ("A", "claude-haiku-5-5", 3, True), ("B", "gemini-2.5-flash", 3, True)]
    assert m["keys"]["google"] is True and m["keys"]["xai"] is True
    assert "composition" not in m["defaults"]


def test_llm_mode_requires_paid_confirmation(client):
    assert start(client, confirm_paid=False).status_code == 400


def test_llm_run_uses_env_composition_and_records_which_model_each_agent_used(client):
    assert start(client).status_code == 201
    s = wait(client)
    assert s["error"] is None and s["end_reason"] == "max_turns"
    am = s["meta"]["agent_models"]
    assert [am[c]["slot"] for c in "ABCDEF"] == ["A", "A", "A", "B", "B", "B"]
    assert am["A"]["provider"] == "anthropic" and am["D"]["model"] == "gemini-2.5-flash"
    assert s["llm"]["model"].count("×3") == 2 and len(s["llm"]["per_model"]) == 2
    assert sum(p["calls"] for p in s["llm"]["per_model"]) == s["llm"]["calls"] > 0
    j = client.get("/api/v1/records", params={"run_id": s["run_id"], "after": 0}).json()
    assert j["records"][0]["run"]["agent_models"]["E"]["slot"] == "B"        # 화면(start 레코드)이 알 수 있다
    end = [r for r in j["records"] if r["kind"] == "end"][0]
    assert len(end["reflections"]) == 6 and end["usage"]["calls"] == s["llm"]["calls"]


def test_counts_sent_by_the_frontend_override_the_env_defaults(client):
    assert start(client, composition={"A": 1, "B": 5}).status_code == 201
    s = wait(client)
    am = s["meta"]["agent_models"]
    assert [am[c]["slot"] for c in "ABCDEF"] == ["A", "B", "B", "B", "B", "B"]
    assert {p["model"]: len(p["agents"]) for p in s["llm"]["per_model"]} == {
        "anthropic/claude-haiku-5-5": 1, "google/gemini-2.5-flash": 5}


@pytest.mark.parametrize("comp_", [{"A": 3, "B": 2}, {"A": 4, "B": 4}, {}, {"A": 3, "B": 3, "C": 1}, {"Z": 6}])
def test_sum_not_six_is_refused_with_a_clear_reason_and_nothing_starts(client, comp_):
    r = start(client, composition=comp_)
    assert r.status_code == 400 and r.json()["detail"]
    assert srv.HUB.run is None


def test_env_sum_not_six_refuses_to_start_even_without_frontend_counts(client, monkeypatch):
    monkeypatch.setenv("B_count", "2")
    assert client.get("/api/v1/meta").json()["composition"]["error"]
    r = start(client)
    assert r.status_code == 400 and "정확히 같아야" in r.json()["detail"]


def test_missing_key_for_a_used_model_is_refused_and_unused_provider_key_is_not_needed(client, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    assert start(client).status_code == 400
    assert start(client, composition={"A": 6, "B": 0}).status_code == 201     # Gemini 를 안 쓰면 키가 없어도 된다
    wait(client)


def test_cost_cap_applies_to_the_total_of_all_models(client):
    # 모의 모델 이름은 가격표에 없어 보수적 가정 가격이 적용되므로 비용이 0이 아니다
    assert start(client, turns=30, max_cost=0.0001).status_code == 201
    s = wait(client)
    assert s["end_reason"] == "budget_exceeded" and s["turn"] < 30 and s["llm"]["exceeded"]
    assert all(p["price_assumed"] for p in s["llm"]["per_model"])


def test_token_cap_applies_to_the_total_of_all_models(client):
    assert start(client, turns=30, max_tokens_total=10_000).status_code == 201
    s = wait(client)
    assert s["end_reason"] == "budget_exceeded" and s["turn"] < 30
    assert s["llm"]["input"] + s["llm"]["output"] >= 10_000 and s["llm"]["limit"] == 10_000


def test_saved_log_records_agent_models_and_per_model_usage(client):
    assert start(client).status_code == 201
    s = wait(client)
    d = srv.LOGS / s["saved"]
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    assert meta["agent_models"]["A"]["slot"] == "A" and len(meta["per_model"]) == 2
    assert meta["call_count"] == s["llm"]["calls"]
    names = [x["name"] for x in client.get("/api/v1/logs").json()]
    assert s["saved"] in names and s["saved"].startswith("llm_mixed_")


# ---------------------------------------------------------------- CLI
def load_cli():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    spec = importlib.util.spec_from_file_location("run_llm_cli", os.path.join(root, "scripts", "run_llm.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def args(tmp_path, **kw):
    base = dict(turns=3, seed=1, provider="mixed", model=None, effort=None, mock=False, mock_error_rate=0.0, max_cost=None,
                max_tokens_total=2_500_000, price_in=None, price_out=None, out=str(tmp_path / "out"), quiet=True,
                facility_rule="v1", counts=None)
    base.update(kw)
    return argparse.Namespace(**base)


def set_env(monkeypatch, **kw):
    monkeypatch.setenv("max_count", "6")
    for s in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        for k in (f"agent_{s}", f"AGENT_{s}", f"{s}_count", f"{s}_COUNT"):
            monkeypatch.setenv(k, "")
    for k, v in {**KEYS, "agent_A": "claude-haiku-5-5", "agent_B": "gemini-2.5-flash", "A_count": "3", "B_count": "3", **kw}.items():
        monkeypatch.setenv(k, v)


def test_cli_parse_counts():
    cli = load_cli()
    assert cli.parse_counts("A=2, b=4") == {"A": 2, "B": 4} and cli.parse_counts(None) is None and cli.parse_counts("") is None


def test_cli_mixed_runs_with_env_composition_and_logs_per_model(tmp_path, monkeypatch):
    cli = load_cli()
    set_env(monkeypatch)
    monkeypatch.setattr(cli.comp, "build_team", _team)
    res = cli.run(args(tmp_path))
    assert res["end_reason"] == "max_turns" and len(res["runtime"]["per_model"]) == 2
    meta = json.loads((tmp_path / "out" / "meta.json").read_text(encoding="utf-8"))
    assert meta["agent_models"]["F"]["slot"] == "B"
    events = [json.loads(x) for x in (tmp_path / "out" / "truth.jsonl").read_text(encoding="utf-8").splitlines()]
    assert events[-1]["type"] == "run_end" and len([e for e in events if e["type"] == "reflection"]) == 6


def _team(asg, max_tokens=None, max_cost=None, backend_factory=None):
    return REAL_BUILD_TEAM(asg, max_tokens, max_cost, backend_factory=factory)


def test_cli_mixed_refuses_when_counts_do_not_sum_to_six(tmp_path, monkeypatch):
    cli = load_cli()
    set_env(monkeypatch)
    with pytest.raises(SystemExit) as e:
        cli.run(args(tmp_path, counts="A=2,B=2"))
    assert "정확히 같아야" in str(e.value)
    set_env(monkeypatch, B_count="5")
    with pytest.raises(SystemExit):
        cli.run(args(tmp_path))
    assert not (tmp_path / "out").exists()


def test_cli_counts_override_env(tmp_path, monkeypatch):
    cli = load_cli()
    set_env(monkeypatch)
    monkeypatch.setattr(cli.comp, "build_team", _team)
    res = cli.run(args(tmp_path, counts="A=5,B=1"))
    assert sorted(len(p["agents"]) for p in res["runtime"]["per_model"]) == [1, 5]


def test_cli_single_provider_run_now_logs_run_end_and_reflections(tmp_path, monkeypatch):
    cli = load_cli()
    a = args(tmp_path, provider="openai", mock=True)
    cli.run(a)
    events = [json.loads(x) for x in (tmp_path / "out" / "truth.jsonl").read_text(encoding="utf-8").splitlines()]
    assert events[-1]["type"] == "run_end" and any(e["type"] == "reflection" for e in events)


def test_frontend_has_composition_editor_and_model_badges():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    js = open(os.path.join(root, "server24", "static", "app.js"), encoding="utf-8").read()
    html = open(os.path.join(root, "server24", "static", "index.html"), encoding="utf-8").read()
    assert 'id="comp"' in html and "renderComp" in js and "compInfo" in js
    assert "body.models" in js and "agent_models" in js and "per_model" in js and "buildCompRows" in js


def test_env_example_lists_all_slots_and_new_keys():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    txt = open(os.path.join(root, ".env.example"), encoding="utf-8").read()
    for s in "ABCDEF":
        assert f"agent_{s}=" in txt and f"{s}_count=" in txt
    assert "GEMINI_API_KEY=" in txt and "XAI_API_KEY=" in txt


# ---------------------------------------------------------------- 화면에서 만든 구성(공급자 선택 + 모델 직접 입력)
def E(provider, model, count):
    return {"provider": provider, "model": model, "count": count}


def test_entries_from_env_give_the_initial_rows():
    slots = comp.read_composition(env(agent_A="claude-haiku-5-5", agent_B="grok-4", A_count="4", B_count="2"))
    assert comp.entries_from_env(slots) == [E("anthropic", "claude-haiku-5-5", 4), E("xai", "grok-4", 2)]
    assert comp.entries_from_env(comp.read_composition({})) == []


def test_check_entries_accepts_any_provider_with_a_typed_model_name():
    ok = [E("anthropic", "my-claude-x", 1), E("openai", "gpt-custom", 2), E("google", "gemini-new.5", 2), E("xai", "grok-z", 1)]
    assert comp.check_entries(ok, 6, env()) is None
    assert comp.check_entries([E("google", "models/gemini-2", 6)], 6, env()) is None        # 경로 모양 이름도 허용


@pytest.mark.parametrize("entries,frag", [
    ([], "비어"),
    ([E("anthropic", "m", 3), E("openai", "m", 2)], "정확히 같아야"),
    ([E("anthropic", "m", 4), E("openai", "m", 4)], "정확히 같아야"),
    ([E("anthropic", "", 6)], "이름을 입력"),
    ([E("anthropic", "   ", 6)], "이름을 입력"),
    ([E("anthropic", "bad name!", 6)], "쓸 수 없는 글자"),
    ([E("anthropic", "x" * 81, 6)], "쓸 수 없는 글자"),
    ([E("nope", "m", 6)], "공급자"),
    ([E("anthropic", "m", -1), E("openai", "m", 7)], "개수"),
    ([E("anthropic", "m", True), E("openai", "m", 5)], "개수"),
    ([E("anthropic", "m", 1)] * 27, "최대")])
def test_check_entries_rejects_bad_configurations(entries, frag):
    err = comp.check_entries(entries, 6, env())
    assert err and frag in err


def test_check_entries_ignores_zero_count_rows_even_if_empty_or_keyless():
    rows = [E("anthropic", "m", 6), E("xai", "", 0), E("google", "gemini-x", 0)]
    assert comp.check_entries(rows, 6, {"ANTHROPIC_API_KEY": "k"}) is None


def test_check_entries_requires_the_key_of_each_used_provider_only():
    assert "XAI_API_KEY" in comp.check_entries([E("xai", "grok-4", 6)], 6, {})
    assert "GEMINI_API_KEY" in comp.check_entries([E("anthropic", "m", 3), E("google", "g", 3)], 6, {"ANTHROPIC_API_KEY": "k"})


def test_assign_entries_fills_agents_in_row_order_and_skips_zero_rows():
    a = comp.assign_entries([E("anthropic", "m1", 2), E("openai", "m2", 0), E("xai", " grok-4 ", 4)], [f"A{i}" for i in range(1, 7)])
    assert [a[f"A{i}"]["slot"] for i in range(1, 7)] == ["A", "A", "C", "C", "C", "C"]
    assert a["A3"] == {"slot": "C", "provider": "xai", "model": "grok-4", "spec": "grok-4"}


def test_public_view_lists_providers_with_key_status_and_env_rows():
    v = comp.public_view(good(), 6, env(GEMINI_API_KEY=""))
    assert [p["id"] for p in v["providers"]] == ["anthropic", "openai", "google", "xai", "deepseek"]
    assert {p["id"]: p["key_ok"] for p in v["providers"]} == {"anthropic": True, "openai": True, "google": False, "xai": True, "deepseek": False}
    assert v["entries"][0] == E("anthropic", "claude-haiku-5-5", 3)


def test_meta_has_provider_list_and_editable_initial_rows(client):
    c = client.get("/api/v1/meta").json()["composition"]
    assert [p["id"] for p in c["providers"]] == ["anthropic", "openai", "google", "xai", "deepseek"]
    assert c["entries"] == [E("anthropic", "claude-haiku-5-5", 3), E("google", "gemini-2.5-flash", 3)]


def test_frontend_models_with_all_four_providers_and_typed_names_run_and_are_recorded(client):
    rows = [E("anthropic", "claude-typed-1", 2), E("openai", "gpt-typed-2", 1), E("google", "gemini-typed-3", 2),
            E("xai", "grok-typed-4", 1)]
    assert start(client, models=rows).status_code == 201
    s = wait(client)
    assert s["error"] is None and s["end_reason"] == "max_turns"
    am = s["meta"]["agent_models"]
    assert [(am[c]["provider"], am[c]["model"]) for c in "ABCDEF"] == [
        ("anthropic", "claude-typed-1")] * 2 + [("openai", "gpt-typed-2")] + [("google", "gemini-typed-3")] * 2 + [("xai", "grok-typed-4")]
    assert {p["model"]: len(p["agents"]) for p in s["llm"]["per_model"]} == {
        "anthropic/claude-typed-1": 2, "openai/gpt-typed-2": 1, "google/gemini-typed-3": 2, "xai/grok-typed-4": 1}
    j = client.get("/api/v1/records", params={"run_id": s["run_id"], "after": 0}).json()
    assert j["records"][0]["run"]["agent_models"]["F"]["provider"] == "xai"


def test_models_field_overrides_env_defaults_and_rows_with_zero_count_are_ignored(client):
    assert start(client, models=[E("openai", "gpt-only", 6), E("xai", "", 0)]).status_code == 201
    s = wait(client)
    assert {am["provider"] for am in s["meta"]["agent_models"].values()} == {"openai"}


@pytest.mark.parametrize("rows,frag", [
    ([E("anthropic", "m", 3), E("openai", "m", 2)], "정확히 같아야"),
    ([E("anthropic", "", 6)], "이름을 입력"),
    ([E("anthropic", "bad name", 6)], "쓸 수 없는 글자"),
    ([], "비어"),
    ([E("xai", "grok-4", 6)], "XAI_API_KEY")])
def test_server_refuses_bad_models_and_starts_nothing(client, monkeypatch, rows, frag):
    monkeypatch.delenv("XAI_API_KEY")
    r = start(client, models=rows)
    assert r.status_code == 400 and frag in r.json()["detail"] and srv.HUB.run is None


def test_more_than_twenty_six_rows_or_bad_provider_is_rejected_by_the_schema(client):
    assert start(client, models=[E("anthropic", "m", 1)] * 27).status_code == 422
    assert start(client, models=[E("mistral", "m", 6)]).status_code == 422
    assert start(client, models=[{"provider": "xai", "model": "m", "count": 27}]).status_code == 422


def test_ten_agents_can_be_assigned_from_frontend_without_env_models(client, monkeypatch):
    monkeypatch.setenv("max_count", "10")
    for s in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        for key in (f"agent_{s}", f"AGENT_{s}", f"{s}_count", f"{s}_COUNT"):
            monkeypatch.delenv(key, raising=False)
    meta = client.get("/api/v1/meta").json()
    assert meta["num_agents"] == meta["composition"]["num_agents"] == 0  # fresh web selection starts with no agents
    assert meta["composition"]["entries"] == []
    assert start(client, ordinary_agents=10, roles={}, models=[E("anthropic", "claude-typed", 6), E("openai", "gpt-typed", 4)]).status_code == 201
    status = wait(client)
    assert status["error"] is None
    assert list(status["meta"]["agent_models"]) == list("ABCDEFGHIJ")
    assert len(srv.HUB.run.engine.world.agents) == 10
    assert "9 other survivors" in srv.HUB.run.engine.system_prompt


def test_max_count_accepts_ten_and_rejects_invalid_values(client, monkeypatch):
    assert configured_agents({"max_count": "10"}) == {"num_agents": 10, "agent_ids": list("ABCDEFGHIJ"),
                                                    "agent_names": list("ABCDEFGHIJ")}
    for value in ("abc", "1", "27"):
        monkeypatch.setenv("max_count", value)
        assert client.get("/api/v1/meta").json()["num_agents"] == 0  # legacy env cannot change web defaults
        assert start(client, models=[E("anthropic", "m", 6)]).status_code == 400


def test_model_names_are_never_shown_to_the_agents(client):
    """모델 표시는 연구자 화면 전용이다. 에이전트 프롬프트에는 모델·공급자 이름이 들어가지 않는다."""
    rows = [E("anthropic", "claude-secretname-1", 3), E("xai", "grok-secretname-2", 3)]
    assert start(client, models=rows, turns=4).status_code == 201
    s = wait(client)
    run = srv.HUB.run
    prompts = [u for rt in run.rts for _, u in rt.backend.prompts]
    assert prompts and not [u for u in prompts if "secretname" in u or "anthropic" in u.lower() or "xai" in u.lower()]
    for n in run.engine.notices.values():
        assert "secretname" not in json.dumps(n, ensure_ascii=False)
    assert "secretname" in json.dumps(s["meta"])                       # 연구자용 메타에는 있다


# ---------------------------------------------------------------- 에이전트 이름은 A~F (가온·나래 같은 이름을 쓰지 않는다)
def test_server_llm_run_names_agents_a_to_f_everywhere(client):
    assert start(client).status_code == 201
    s = wait(client)
    run = srv.HUB.run
    assert list(run.engine.world.agents) == list("ABCDEF")
    assert [a.name for a in run.engine.world.agents.values()] == list("ABCDEF")
    j = client.get("/api/v1/records", params={"run_id": s["run_id"], "after": 0}).json()
    assert {i: a["name"] for i, a in j["records"][0]["agents"].items()} == {c: c for c in "ABCDEF"}
    prompts = [u for rt in run.rts for _, u in rt.backend.prompts]
    assert prompts and not [u for u in prompts if any(n in u for n in ("가온", "나래", "다솜", "라온", "마루", "바다"))]
    plan = [u for u in prompts if "OTHER SURVIVORS:" in u][0]
    me = [l for l in plan.split("\n") if l.startswith("YOU: ")][0]
    others = [l for l in plan.split("\n") if l.startswith("OTHER SURVIVORS: ")][0]
    assert me.split(".")[0] in {f"YOU: {c}" for c in "ABCDEF"}        # `YOU: B.` 처럼 이름만
    assert "(" not in others and "A1" not in plan and "A2" not in others


def test_agents_talk_about_each_other_with_letters_only(client):
    assert start(client, turns=6).status_code == 201
    wait(client)
    e = srv.HUB.run.engine
    texts = " ".join(n["text"] for ns in e.notices.values() for n in ns)
    assert not any(n in texts for n in ("가온", "나래", "다솜", "라온", "마루", "바다"))
    assert not any(f"A{i}" in texts for i in range(1, 7))


def test_default_config_keeps_a1_to_a6_for_tests_and_bots():
    from aiworld24.config import LETTER_AGENTS, agent_ids, load_config
    assert agent_ids(load_config()) == [f"A{i}" for i in range(1, 7)]
    assert agent_ids(load_config(LETTER_AGENTS)) == list("ABCDEF")


def test_agent_ids_must_match_the_agent_count_and_be_unique():
    from aiworld24.config import load_config
    from aiworld24.engine import Engine
    with pytest.raises(ValueError):
        Engine(load_config({"agent_ids": ["A", "B"]}), lambda e, a: {"type": "wait"}, 0)
    with pytest.raises(ValueError):
        Engine(load_config({"agent_ids": list("AABCDE")}), lambda e, a: {"type": "wait"}, 0)


def test_cli_mixed_names_agents_a_to_f(tmp_path, monkeypatch):
    cli = load_cli()
    set_env(monkeypatch)
    monkeypatch.setattr(cli.comp, "build_team", _team)
    cli.run(args(tmp_path))
    meta = json.loads((tmp_path / "out" / "meta.json").read_text(encoding="utf-8"))
    assert list(meta["agent_models"]) == list("ABCDEF")
