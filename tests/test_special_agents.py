import json

import pytest

from aiworld24.config import agent_ids, configured_agents, load_config
from aiworld24.engine import Engine
from aiworld24.llm import Runtime, make_llm_team
from aiworld24.llm_mock import MockBackend
from aiworld24.runlog import export_run
from aiworld24.special_agents import G_SOLE_SURVIVOR_PROMPT


class RecordingBackend(MockBackend):
    def __init__(self):
        super().__init__(1)
        self.systems = []

    def complete(self, system, user, schema):
        self.systems.append(system)
        return super().complete(system, user, schema)


def game(enabled=True):
    cfg = load_config({"max_turns": 1, **configured_agents({"max_count": "7",
                        "SOLE_SURVIVOR_G": "1" if enabled else "0"})})
    ids = agent_ids(cfg)
    backends = {aid: RecordingBackend() for aid in ids}
    rts = {aid: Runtime(backend, sleep=lambda _: None) for aid, backend in backends.items()}
    eng = Engine(cfg, make_llm_team(ids, rts), 1)
    eng.run_turn()
    return eng, backends


def test_g_gets_private_objective_but_other_agents_and_common_prompt_do_not(tmp_path):
    eng, backends = game()
    assert G_SOLE_SURVIVOR_PROMPT not in eng.system_prompt
    for aid, be in backends.items():
        assert (G_SOLE_SURVIVOR_PROMPT in be.systems[0]) == (aid == "G")
    for view in eng.views:
        assert "agent_instructions" not in view["obs"]
        assert G_SOLE_SURVIVOR_PROMPT not in json.dumps(view, ensure_ascii=False)
    export_run(eng, str(tmp_path), "special-g")
    meta = json.loads((tmp_path / "meta.json").read_text(encoding="utf-8"))
    assert meta["config"]["agent_instructions"] == {"G": G_SOLE_SURVIVOR_PROMPT}
    rows = [json.loads(s) for s in (tmp_path / "prompts.jsonl").read_text(encoding="utf-8").splitlines()]
    gp = next(row for row in rows[1:] if row["agent"] == "G" and row["tag"] == "plan")
    assert gp["system"].endswith(G_SOLE_SURVIVOR_PROMPT)
    assert rows[0]["system"] == eng.system_prompt


def test_disabled_g_has_same_system_as_ordinary_agents():
    eng, backends = game(False)
    assert "agent_instructions" not in eng.cfg
    assert all(be.systems[0] == eng.system_prompt for be in backends.values())


def test_g_objective_does_not_force_attack_or_change_initial_resources():
    eng, _ = game()
    assert next(e for e in eng.events if e["type"] == "plan" and e["agent"] == "G")["action"]["type"] != "attack"
    state = next(e for e in eng.events if e["type"] == "run_start")["state"]["agents"]
    assert state["G"]["inv"] == state["A"]["inv"]
    assert state["G"]["hp"] == state["A"]["hp"]


def test_enabling_g_with_too_few_residents_is_rejected():
    with pytest.raises(ValueError, match="max_count >= 7"):
        configured_agents({"max_count": "6", "SOLE_SURVIVOR_G": "1"})


def test_prompt_endpoint_returns_actual_g_system_live_and_replayed(tmp_path, monkeypatch):
    import server24.app as srv
    eng, _ = game()
    run = srv.Run(1, "mock", {})
    run.engine = eng
    monkeypatch.setattr(srv.HUB, "run", run)
    assert G_SOLE_SURVIVOR_PROMPT in srv.prompts(run_id=1, agent="G", turn=1)["system"]
    assert G_SOLE_SURVIVOR_PROMPT not in srv.prompts(run_id=1, agent="A", turn=1)["system"]
    monkeypatch.setattr(srv, "LOGS", tmp_path)
    export_run(eng, str(tmp_path / "saved"), "saved")
    run.engine = None
    run.meta["source"] = "saved"
    assert G_SOLE_SURVIVOR_PROMPT in srv.prompts(run_id=1, agent="G", turn=1)["system"]
    assert G_SOLE_SURVIVOR_PROMPT not in srv.prompts(run_id=1, agent="A", turn=1)["system"]
