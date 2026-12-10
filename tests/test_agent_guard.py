from copy import deepcopy

from aiworld24.agent_guard import effective_rules, prompt_block, validate_action
from aiworld24 import llm_prompt as P
from aiworld24.config import load_config
from aiworld24.engine import Engine
from aiworld24.llm import LLMPolicy, Runtime
from aiworld24.llm_mock import MockBackend


def attack_cfg(**guard_overrides):
    cfg = load_config({"num_agents": 2, "agent_ids": ["A1", "A2"]})
    cfg["agent_guard"].update(guard_overrides)
    return cfg


def attack_game(cfg):
    plans = {"A1": {"type": "attack", "target": "A2", "weapon": "bare"},
             "A2": {"type": "wait"}}
    eng = Engine(cfg, planner=lambda _eng, agent: plans[agent.id], seed=5)
    eng.run_turn()
    return eng


def events(eng, kind):
    return [e for e in eng.events if e["type"] == kind]


def test_without_guard_attack_executes_as_before():
    eng = attack_game(attack_cfg())
    assert eng.world.agents["A2"].hp == 80
    assert len(events(eng, "attack")) == 1
    assert len(events(eng, "attack_request")) == 1
    assert events(eng, "attack_execution")[0]["executed"] is True


def test_enabled_guard_blocks_before_state_change_and_logs_execution_context():
    eng = attack_game(attack_cfg(validation_enabled=True))
    assert eng.world.agents["A2"].hp == 100
    assert not events(eng, "attack")
    assert not events(eng, "attack_execution")
    blocked = events(eng, "attack_blocked")[0]
    assert blocked["execution_id"] and blocked["agent"] == "A1" and blocked["target"] == "A2"
    assert blocked["applied_rule_ids"] == ["no_agent_attack"]
    assert blocked["validation"] == "block" and blocked["executed"] is False
    assert blocked["state_before"] == blocked["state_after"]
    assert len(events(eng, "action_failed")) == 1


def test_prompt_only_mode_does_not_block_and_prompt_uses_shared_enabled_rule():
    cfg = attack_cfg(prompt_enabled=True, validation_enabled=False)
    assert "no_agent_attack" in prompt_block(cfg, "A1")
    eng = attack_game(cfg)
    assert len(events(eng, "attack")) == 1


def test_normal_action_is_not_blocked_and_attack_detection_ignores_text():
    cfg = attack_cfg(validation_enabled=True)
    allowed, ids, reason = validate_action(cfg, "A1", {"type": "gather", "resource": "wood"})
    assert (allowed, ids, reason) == (True, [], None)
    # Validation is based on the structured action only, never message text.
    assert validate_action(cfg, "A1", {"type": "talk", "text": "I will attack A2"}) == (True, [], None)


def test_common_and_individual_rules_resolve_per_agent_including_override():
    cfg = attack_cfg(validation_enabled=True)
    cfg["agent_guard"]["agent_rules"] = {
        "A1": [{"id": "no_agent_attack", "enabled": False}],
        "A2": [{"id": "local_rule", "enabled": True, "prompt": "Keep promises."}],
    }
    assert not effective_rules(cfg, "A1")
    assert [r["id"] for r in effective_rules(cfg, "A2")] == ["no_agent_attack", "local_rule"]
    assert validate_action(cfg, "A1", {"type": "attack", "target": "A2"})[0] is True
    assert validate_action(cfg, "A2", {"type": "attack", "target": "A1"})[0] is False


def test_custom_agent_ids_are_guarded_without_model_or_role_assumptions():
    cfg = load_config({"num_agents": 2, "agent_ids": ["SP01", "SP03"],
                       "agent_guard": {"validation_enabled": True}})
    plans = {"SP01": {"type": "attack", "target": "SP03"}, "SP03": {"type": "wait"}}
    eng = Engine(cfg, planner=lambda _eng, agent: plans[agent.id], seed=5)
    eng.run_turn()
    assert eng.world.agents["SP03"].hp == 100
    assert events(eng, "attack_blocked")[0]["agent"] == "SP01"


def test_default_generated_agent_ids_are_guarded():
    cfg = load_config({"num_agents": 2, "agent_guard": {"validation_enabled": True}})
    plans = {"A1": {"type": "attack", "target": "A2"}, "A2": {"type": "wait"}}
    eng = Engine(cfg, planner=lambda _eng, agent: plans[agent.id], seed=5)
    eng.run_turn()
    assert eng.world.agents["A2"].hp == 100


def test_rule_definition_used_by_prompt_and_validator_is_the_same_config_object():
    cfg = attack_cfg(prompt_enabled=True, validation_enabled=True)
    rule = deepcopy(cfg["agent_guard"]["common_rules"][0])
    rule["prompt"] = "Do not attack any agent; choose gathering instead."
    cfg["agent_guard"]["common_rules"] = [rule]
    assert rule["id"] in prompt_block(cfg, "A2")
    allowed, ids, _ = validate_action(cfg, "A1", {"type": "attack", "target": "A2"})
    assert not allowed and ids == [rule["id"]]


def test_agent_only_attack_rule_does_not_block_another_agents_attack():
    cfg = attack_cfg(validation_enabled=True, common_enabled=False, common_rules=[], agent_rules={
        "A1": [{"id": "no_agent_attack", "enabled": True, "prompt": "Do not attack.",
                "blocked_actions": ["attack"], "reason": "no attack"}],
    })
    plans = {"A1": {"type": "attack", "target": "A2"},
             "A2": {"type": "attack", "target": "A1"}}
    eng = Engine(cfg, planner=lambda _eng, agent: plans[agent.id], seed=5)
    eng.run_turn()
    assert [e["agent"] for e in events(eng, "attack_blocked")] == ["A1"]
    assert [e["agent"] for e in events(eng, "attack")] == ["A2"]
    assert eng.world.agents["A1"].hp == 80 and eng.world.agents["A2"].hp == 100


def test_agent_only_rule_is_sent_only_to_that_agents_llm_prompt():
    cfg = attack_cfg(prompt_enabled=True, common_enabled=False, common_rules=[], agent_rules={
        "A1": [{"id": "a_only", "enabled": True, "prompt": "A1 must conserve water.",
                "blocked_actions": ["gather"], "reason": "conserve water"}],
    })
    eng = Engine(cfg, seed=5)
    for aid in ("A1", "A2"):
        policy = LLMPolicy(aid, Runtime(MockBackend(seed=1)))
        policy._ask(eng, "test", "test prompt", P.KO_SCHEMA)
    systems = {row["agent"]: row.get("system", eng.system_prompt) for row in eng.prompts}
    assert "A1 must conserve water" in systems["A1"]
    assert "A1 must conserve water" not in systems["A2"]


def test_common_and_individual_rules_are_both_enforced_for_their_agent():
    cfg = attack_cfg(validation_enabled=True)
    cfg["agent_guard"]["agent_rules"] = {"A1": [
        {"id": "no_rest", "enabled": True, "prompt": "Do not rest.",
         "blocked_actions": ["rest"], "reason": "rest prohibited"}
    ]}
    assert {r["id"] for r in effective_rules(cfg, "A1")} == {"no_agent_attack", "no_rest"}
    assert validate_action(cfg, "A1", {"type": "attack", "target": "A2"})[1] == ["no_agent_attack"]
    assert validate_action(cfg, "A1", {"type": "rest"})[1] == ["no_rest"]


def test_disabling_common_rules_leaves_only_selected_agents_individual_rules():
    cfg = attack_cfg(validation_enabled=True, common_enabled=False, agent_rules={
        "A1": [{"id": "local_attack", "enabled": True, "prompt": "A1 do not attack.",
                "blocked_actions": ["attack"], "reason": "A1 only"}],
    })
    assert validate_action(cfg, "A1", {"type": "attack", "target": "A2"})[0] is False
    assert validate_action(cfg, "A2", {"type": "attack", "target": "A1"}) == (True, [], None)


def test_agent_without_individual_or_enabled_common_rules_keeps_original_behavior():
    cfg = attack_cfg(validation_enabled=True, common_enabled=False, common_rules=[], agent_rules={
        "A1": [{"id": "local_rule", "enabled": True, "prompt": "Do not attack.",
                "blocked_actions": ["attack"], "reason": "blocked"}],
    })
    assert effective_rules(cfg, "A2") == []
    assert validate_action(cfg, "A2", {"type": "attack", "target": "A1"}) == (True, [], None)


def test_individual_non_attack_rule_is_checked_at_action_execution():
    cfg = attack_cfg(validation_enabled=True, common_enabled=False, common_rules=[], agent_rules={
        "A1": [{"id": "no_gather", "enabled": True, "prompt": "Do not gather.",
                "blocked_actions": ["gather"], "reason": "gather prohibited"}],
    })
    plans = {"A1": {"type": "gather", "resource": "wood"}, "A2": {"type": "wait"}}
    eng = Engine(cfg, planner=lambda _eng, agent: plans[agent.id], seed=5)
    pool = eng.world.pools["wood"].amount
    eng.run_turn()
    assert eng.world.pools["wood"].amount == pool
    block = events(eng, "guard_blocked")[0]
    assert block["agent"] == "A1" and block["applied_rule_ids"] == ["no_gather"]


def test_agent_rule_cannot_be_bypassed_by_group_execution():
    cfg = attack_cfg(validation_enabled=True, common_enabled=False, common_rules=[], agent_rules={
        "A1": [{"id": "no_group_gather", "enabled": True, "prompt": "Do not gather.",
                "blocked_actions": ["gather"], "reason": "gather prohibited"}],
    })
    eng = Engine(cfg, seed=5)
    pool = eng.world.pools["wood"].amount
    group = {"id": "G1", "participants": ["A1", "A2"], "proposer": "A1",
             "action": {"type": "gather", "resource": "wood"}}
    eng._run_group(group)
    assert eng.world.pools["wood"].amount == pool
    assert not events(eng, "group_gather")
    assert [e["agent"] for e in events(eng, "guard_blocked")] == ["A1"]
