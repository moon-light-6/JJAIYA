"""Offline server entry-point checks, without TestClient threads or paid calls."""
import json

import pytest
from fastapi import HTTPException

import server24.app as srv
from aiworld24 import regression
from aiworld24.checkpoint import capture, restore
from aiworld24.llm import Runtime
from aiworld24.llm_mock import MockBackend
from aiworld24.special_agents import G_SOLE_SURVIVOR_PROMPT


class ImmediateThread:
    def __init__(self, target, args, daemon=True):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setattr(srv, "LOGS", tmp_path / "logs")
    monkeypatch.setattr(srv.HUB, "run", None)
    monkeypatch.setattr(srv.HUB, "seq", 0)
    monkeypatch.setattr(srv, "_REGRESSABLE", {})
    monkeypatch.setattr(srv.threading, "Thread", ImmediateThread)
    monkeypatch.setattr(srv, "OpenAIBackend", lambda model=None: MockBackend(1, model=model or "gpt-test"))
    for key in ("MAX_TOKENS_TOTAL", "max_tokens_total", "MAX_COST_USD", "max_cost_usd"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "test-only-not-a-real-key")
    monkeypatch.setenv("max_count", "7")
    monkeypatch.setenv("SOLE_SURVIVOR_G", "1")
    return srv


def first(server):
    server.start(server.StartReq(mode="openai", model="gpt-test", turns=2, seed=1, delay=0,
                                facility_rule="v1", max_tokens_total=None, max_cost=None, confirm_paid=True))
    run = server.HUB.run
    assert run.error is None and run.saved
    return run


def test_v1_to_v2_preserves_g_and_seven_agents_but_resets_world(server, monkeypatch):
    source = first(server)
    parent = server.LOGS / source.saved
    before = {p.name: p.read_bytes() for p in parent.iterdir()}
    preview = server.regression_info(name=source.saved)
    assert preview["generation"] == 2 and preview["agents"] == 7
    assert preview["facility_rule"] == "v1"
    assert preview["special_agents"] == ["G"]
    # Regression uses the original population and G objective, even when the
    # current environment is configured for an ordinary six-agent experiment.
    monkeypatch.setenv("max_count", "6")
    monkeypatch.setenv("SOLE_SURVIVOR_G", "0")
    server.start(server.StartReq(regress_from=source.saved, facility_rule="v2", turns=1, seed=2,
                                delay=0, max_tokens_total=None, max_cost=None, confirm_paid=True))
    run = server.HUB.run
    assert run.error is None and run.end_reason == "max_turns"
    assert run.generation == 2 and run.parent_run == source.saved
    assert set(run.engine.world.agents) == set("ABCDEFG")
    assert run.max_turns == 2 and run.engine.cfg["facility"]["use_rule"] == "v2"
    assert run.engine.cfg["agent_instructions"] == {"G": G_SOLE_SURVIVOR_PROMPT}
    start = next(e for e in run.engine.events if e["type"] == "run_start")
    assert all(a["alive"] and a["hp"] == 100 for a in start["state"]["agents"].values())
    assert not start["state"]["facilities"]
    plans = [row for row in run.engine.prompts if row["tag"] == "plan" and row["turn"] == 1]
    assert len(plans) == 7
    assert all("MEMORY OF PREVIOUS GAME(S)" in row["user"] for row in plans)
    assert next(row for row in plans if row["agent"] == "G")["system"].endswith(G_SOLE_SURVIVOR_PROMPT)
    assert all(G_SOLE_SURVIVOR_PROMPT not in row.get("system", "") for row in plans if row["agent"] != "G")
    assert before == {p.name: p.read_bytes() for p in parent.iterdir()}
    data = regression.load(server.LOGS / run.saved)
    assert all([g["game"] for g in v["past"]] == [1, 2] for v in data["agents"].values())


def test_omitted_rule_keeps_original_and_paid_confirmation_still_required(server):
    source = first(server)
    with pytest.raises(HTTPException) as exc:
        server.start(server.StartReq(regress_from=source.saved))
    assert exc.value.status_code == 400
    server.start(server.StartReq(regress_from=source.saved, seed=2, delay=0,
                                max_tokens_total=None, max_cost=None, confirm_paid=True))
    assert server.HUB.run.error is None
    assert server.HUB.run.engine.cfg["facility"]["use_rule"] == "v1"


def test_old_log_without_memories_can_regress_without_changing_source(server):
    source = first(server)
    parent = server.LOGS / source.saved
    (parent / "memories.json").unlink()
    meta = json.loads((parent / "meta.json").read_text(encoding="utf-8"))
    meta["agents"]["A"].update(alive=False, death_turn=2, death_cause="murder", killer="G")
    (parent / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    before = {p.name: p.read_bytes() for p in parent.iterdir()}
    plan = server._regression_plan(source.saved)
    assert plan["past"]["rebuilt"]
    assert len(plan["past"]["agents"]) == 7
    assert all(v["past"][0]["deaths"][0]["killer"] == "G" for v in plan["past"]["agents"].values())
    assert before == {p.name: p.read_bytes() for p in parent.iterdir()}


def test_resuming_a_regressed_game_retains_past_memory(server):
    source = first(server)
    server.start(server.StartReq(regress_from=source.saved, seed=2, delay=0,
                                max_tokens_total=None, max_cost=None, confirm_paid=True))
    eng = server.HUB.run.engine
    rt = server.HUB.run.rt
    data = json.loads(json.dumps(capture(eng, rt, "mock")))
    next_rt = Runtime(MockBackend(model=rt.model))
    restored = restore(data, next_rt)
    assert restored.planner.bots["G"].mem.past == eng.planner.bots["G"].mem.past
    assert "MEMORY OF PREVIOUS GAME(S)" in restored.planner.bots["G"].mem.render(1)


def test_buttons_and_selected_facility_rule_present_in_ui():
    html = (srv.ROOT / "server24/static/index.html").read_text(encoding="utf-8")
    js = (srv.ROOT / "server24/static/app.js").read_text(encoding="utf-8")
    assert 'id="btnRegress"' in html and 'id="btnRegressLog"' in html
    assert 'regress_from: name, facility_rule: rule' in js
    assert 'const rule = $("#rule").value' in js
    assert 'rows.length >= c.num_agents' in js  # keep current variable population support
