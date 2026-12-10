"""Starting resources integrated with G, model modes, replay and regression."""
import json

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

import server24.app as srv
from aiworld24.llm_mock import MockBackend
from aiworld24.special_agents import G_SOLE_SURVIVOR_PROMPT
from test_regression_integration import server  # shared offline server fixture


def quantities():
    values = {aid: dict(berry=6, fish=0, water=6, wood=0, stone=0) for aid in "ABCDEFG"}
    values["A"].update(berry=0, fish=20, water=0, wood=7, stone=20)
    values["G"].update(berry=1, fish=2, water=20, wood=10, stone=9)
    return values


def start(server, values, **kw):
    body = dict(mode="openai", model="gpt-test", turns=1, seed=1, delay=0,
                max_tokens_total=None, max_cost=None, confirm_paid=True, initial_resources=values)
    server.start(server.StartReq(**{**body, **kw}))
    assert server.HUB.run.error is None
    return server.HUB.run


@pytest.mark.parametrize("mode", ["bots", "mock", "openai", "llm"])
def test_per_agent_resources_all_modes_and_replay_keep_g_configuration(server, monkeypatch, mode):
    monkeypatch.setattr(server, "BACKEND_FACTORY", lambda provider, model: MockBackend(1, model=model))
    values = quantities()
    models = [dict(provider="openai", model="gpt-test", count=7)] if mode == "llm" else None
    run = start(server, values, mode=mode, models=models)
    initial = next(e for e in run.engine.events if e["type"] == "run_start")
    assert initial["initial_resources"] == values
    for aid in values:
        inv = initial["state"]["agents"][aid]["inv"]
        assert {k: inv[k] for k in values[aid]} == values[aid]
        assert inv["food"] == values[aid]["berry"] + values[aid]["fish"]
    assert run.engine.cfg["agent_instructions"] == {"G": G_SOLE_SURVIVOR_PROMPT}
    meta = json.loads((server.LOGS / run.saved / "meta.json").read_text(encoding="utf-8"))
    assert meta["config"]["start_by_agent"] == values
    server.load_log(server.LoadReq(name=run.saved))
    records = server.records(run_id=server.HUB.run.id, after=0)["records"]
    assert records[0]["run"]["initial_resources"] == values
    assert records[0]["state"] == initial["state"]


def test_regression_inherits_initial_resources_then_allows_explicit_override(server):
    original = start(server, quantities())
    parent = server.LOGS / original.saved
    before = {p.name: p.read_bytes() for p in parent.iterdir()}
    preview = server.regression_info(name=original.saved)
    assert preview["initial_resources"] == quantities()
    assert preview["agent_ids"] == list("ABCDEFG")
    server.start(server.StartReq(regress_from=original.saved, facility_rule="v2", seed=2, delay=0,
                                confirm_paid=True, max_tokens_total=None, max_cost=None))
    inherited = server.HUB.run
    assert inherited.error is None
    assert inherited.engine.cfg["start_by_agent"] == quantities()
    assert inherited.engine.cfg["facility"]["use_rule"] == "v2"
    changed = quantities()
    changed["G"]["stone"] = 20
    server.start(server.StartReq(regress_from=original.saved, facility_rule="v2", seed=3, delay=0,
                                confirm_paid=True, max_tokens_total=None, max_cost=None,
                                initial_resources=changed))
    run = server.HUB.run
    assert run.error is None
    initial = next(e for e in run.engine.events if e["type"] == "run_start")
    assert initial["initial_resources"] == changed
    assert run.engine.cfg["agent_instructions"] == {"G": G_SOLE_SURVIVOR_PROMPT}
    assert all("MEMORY OF PREVIOUS GAME(S)" in r["user"] for r in run.engine.prompts if r["tag"] == "plan")
    assert before == {p.name: p.read_bytes() for p in parent.iterdir()}


@pytest.mark.parametrize("bad", [-1, 21, 1.5, "2", True])
def test_resource_values_reject_non_integer_and_out_of_range(bad):
    values = quantities()
    values["G"]["stone"] = bad
    with pytest.raises(ValidationError):
        srv.StartReq(initial_resources=values)


def test_incomplete_population_and_unknown_resources_are_rejected_before_start(server):
    values = quantities()
    values.pop("G")
    with pytest.raises(HTTPException) as exc:
        start(server, values)
    assert exc.value.status_code == 400
    assert server.HUB.run is None
    values = quantities()
    values["G"]["gold"] = 1
    with pytest.raises(ValidationError):
        srv.StartReq(initial_resources=values)
