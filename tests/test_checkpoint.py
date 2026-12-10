"""Resume must preserve food ages, private memory, RNG and cumulative usage."""
import argparse
import copy
import importlib.util
import json
from pathlib import Path

import pytest

from aiworld24.checkpoint import capture, load, restore, save
from aiworld24.config import load_config
from aiworld24.engine import Engine
from aiworld24.llm import Runtime, make_llm_team
from aiworld24.llm_mock import MockBackend
from aiworld24.runlog import export_run

ROOT = Path(__file__).resolve().parents[1]


def game(seed=2026, turns=28, model="mock", rule="v1"):
    rt = Runtime(MockBackend(seed, model=model), sleep=lambda _: None)
    cfg = load_config({"max_turns": turns, "facility": {"use_rule": rule}})
    ids = [f"A{i + 1}" for i in range(6)]
    return Engine(cfg, make_llm_team(ids, {i: rt for i in ids}), seed), rt


def advance(eng, until):
    while eng.world.turn < until and eng.end_reason is None:
        eng.run_turn()


def meaningful_events(eng):
    rows = copy.deepcopy(eng.events)
    for e in rows:
        if e["type"] == "llm_call":
            e.pop("seconds", None)
    return json.loads(json.dumps(rows))  # JSON represents queue tuples as arrays


@pytest.mark.parametrize("rule", ["v1", "v2"])
def test_checkpoint_split_matches_uninterrupted_including_prompts(tmp_path, rule):
    full, full_rt = game(rule=rule)
    advance(full, 28)
    first, rt = game(rule=rule)
    advance(first, 11)
    path = tmp_path / "checkpoint.json"
    save(path, capture(first, rt, "mock"))
    data = load(tmp_path)
    next_rt = Runtime(MockBackend(999), sleep=lambda _: None)
    resumed = restore(data, next_rt)
    advance(resumed, 28)
    assert resumed.snapshot() == full.snapshot()
    assert meaningful_events(resumed) == meaningful_events(full)
    assert resumed.rng.log == full.rng.log
    assert next_rt.by_tag == full_rt.by_tag
    assert next_rt.calls == full_rt.calls
    assert next_rt.input_tokens == full_rt.input_tokens
    assert next_rt.output_tokens == full_rt.output_tokens
    previous_prompts = rt.backend.prompts
    assert previous_prompts + next_rt.backend.prompts == full_rt.backend.prompts
    assert {i: p.mem.entries for i, p in resumed.planner.bots.items()} == {
        i: p.mem.entries for i, p in full.planner.bots.items()}


def test_legacy_replay_restores_hidden_state_and_preserves_source(tmp_path):
    eng, rt = game(turns=12, model="gpt-test")
    advance(eng, 12)
    eng.end_reason = "budget_exceeded"
    export_run(eng, str(tmp_path), "legacy", rt.summary())
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    data = load(tmp_path)
    assert data["turn"] == 12
    assert data["migration"]["method"] == "verified_response_replay"
    assert data["world"] == capture(eng, rt, "mock")["world"]
    assert data["policies"] == capture(eng, rt, "mock")["policies"]
    assert data["runtime"]["call_count"] == rt.calls
    assert before == {p.name: p.read_bytes() for p in tmp_path.iterdir()}


def test_legacy_tampering_fails_closed(tmp_path):
    eng, rt = game(turns=2, model="gpt-test")
    advance(eng, 2)
    export_run(eng, str(tmp_path), "legacy", rt.summary())
    p = tmp_path / "truth.jsonl"
    rows = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines()]
    next(e for e in rows if e["type"] == "turn_state")["agents"]["A1"]["hp"] = 1
    p.write_text("\n".join(json.dumps(e) for e in rows), encoding="utf-8")
    with pytest.raises(ValueError, match="verification failed"):
        load(tmp_path)


def test_legacy_end_reflections_are_replayed_without_api_calls(tmp_path):
    eng, rt = game(turns=2, model="gpt-test")
    advance(eng, 2)
    eng.finish("max_turns")
    assert any(e["type"] == "reflection" for e in eng.events)
    export_run(eng, str(tmp_path), "legacy-reflections", rt.summary())
    data = load(tmp_path)
    assert data["turn"] == 2
    assert data["runtime"]["call_count"] == rt.calls
    assert len([e for e in data["engine"]["events"] if e["type"] == "reflection"]) == 6


def cli():
    spec = importlib.util.spec_from_file_location("checkpoint_run_llm", ROOT / "scripts" / "run_llm.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def args(**overrides):
    base = dict(turns=4, seed=2026, provider=None, model=None, effort=None, mock=True, mock_error_rate=0.0,
                facility_rule=None, max_cost=None, max_tokens_total=2_500_000, price_in=None, price_out=None,
                out=None, quiet=True, resume=None, check_resume=False)
    return argparse.Namespace(**{**base, **overrides})


def test_cli_resume_cumulative_usage_no_overwrite_and_no_model_change(tmp_path):
    mod = cli()
    source, target = tmp_path / "first", tmp_path / "resumed"
    a = mod.run(args(out=str(source)))
    before = {p.name: p.read_bytes() for p in source.iterdir()}
    result = mod.run(args(resume=str(source), turns=8, seed=None, out=str(target)))
    assert result["summary"]["turns"] == 8
    assert result["runtime"]["call_count"] > a["runtime"]["call_count"]
    assert load(target)["turn"] == 8
    assert before == {p.name: p.read_bytes() for p in source.iterdir()}
    meta = json.loads((target / "meta.json").read_text(encoding="utf-8"))
    assert meta["resumed_at_turn"] == 4
    assert meta["resumed_from"] == str(source.resolve())
    with pytest.raises(ValueError, match="not empty"):
        mod.run(args(resume=str(source), turns=8, out=str(source)))
    with pytest.raises(ValueError, match="cumulative"):
        mod.run(args(resume=str(source), turns=8, max_tokens_total=1))
    with pytest.raises(ValueError, match="model"):
        mod.run(args(resume=str(source), turns=8, model="another"))


def test_verify_only_never_builds_api_client(tmp_path, monkeypatch):
    mod = cli()
    source = tmp_path / "source"
    mod.run(args(out=str(source)))
    def forbidden(*a, **kw):
        raise AssertionError("API client must not be created")
    monkeypatch.setattr(mod, "build_runtime", forbidden)
    assert mod.run(args(resume=str(source), check_resume=True))["verified"]


def test_unsupported_checkpoint_version_rejected(tmp_path):
    eng, rt = game()
    data = capture(eng, rt, "mock")
    data["checkpoint_version"] = -1
    save(tmp_path / "checkpoint.json", data)
    with pytest.raises(ValueError, match="version"):
        load(tmp_path)


def test_interrupted_turn_restores_boundary_but_retains_spent_tokens(tmp_path, monkeypatch):
    monkeypatch.setenv("max_count", "6")
    mod = cli()
    original = Engine.run_turn
    def interrupted(eng):
        if eng.world.turn == 1:
            eng.world.turn += 1
            eng._collect_plans()  # calls have already consumed tokens, no complete turn
            raise KeyboardInterrupt()
        original(eng)
    monkeypatch.setattr(Engine, "run_turn", interrupted)
    source = tmp_path / "interrupted"
    result = mod.run(args(out=str(source)))
    checkpoint = load(source)
    assert result["end_reason"] == "researcher_abort"
    assert checkpoint["turn"] == 1
    assert checkpoint["runtime"]["call_count"] == result["runtime"]["call_count"]
    before = checkpoint["discarded_attempts"][0]["usage_before"]["call_count"]
    assert checkpoint["runtime"]["call_count"] == before + 6
    assert len(checkpoint["discarded_attempts"]) == 1
    monkeypatch.setattr(Engine, "run_turn", original)
    resumed = mod.run(args(resume=str(source), turns=3, out=str(tmp_path / "next")))
    assert resumed["summary"]["turns"] == 3
    assert resumed["runtime"]["call_count"] > checkpoint["runtime"]["call_count"]
