from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

import pytest

from verification_lab.ai_office import (
    ConfigValidationError,
    default_config,
    load_config,
    move_member,
    save_config,
    set_agent_model,
    validate_config,
)


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "ai_office" / "config.example.json"


def codes(result):
    return {issue["code"] for issue in result["errors"]}


def test_default_13_agent_organization_and_department_roster():
    config = default_config()
    result = validate_config(config)
    assert result["valid"]
    assert not result["errors"]
    org = config["organization"]
    assert [agent["agent_id"] for agent in org["agents"]] == list("ABCDEFGHIJKLM")
    assert org["general_manager_id"] == "A"
    assert org["total_agents"] == 13
    assert {dept["department_id"]: dept["member_ids"] for dept in org["departments"]} == {
        "planning": ["F", "G"], "development": ["H", "I"],
        "operations": ["J", "K"], "infrastructure": ["L", "M"],
    }
    assert {dept["headcount"] for dept in org["departments"]} == {3}


def test_model_defaults_leave_exact_versions_unset():
    config = default_config()
    agents = {agent["agent_id"]: agent for agent in config["organization"]["agents"]}
    assert (agents["A"]["provider"], agents["A"]["model_label"], agents["A"]["model_id"]) == ("deepseek", "DeepSeek", None)
    for aid in "BCDE":
        assert agents[aid]["provider"] is None
        assert agents[aid]["model_label"] is None
        assert agents[aid]["model_id"] is None
    for aid in "FGHIJKLM":
        assert (agents[aid]["provider"], agents[aid]["model_label"], agents[aid]["model_id"]) == ("openai", "GPT", None)
    assert "MODEL_ID_UNSET" in {issue["code"] for issue in validate_config(config)["warnings"]}
    assert "MODEL_ID_REQUIRED" in codes(validate_config(config, require_model_ids=True))


def test_json_save_and_reload(tmp_path):
    config = default_config()
    destination = save_config(config, tmp_path / "office.json")
    assert json.loads(destination.read_text(encoding="utf-8")) == config
    assert load_config(destination) == config
    assert load_config(EXAMPLE) == default_config()


def test_member_move_updates_agent_roster_and_headcounts():
    config = default_config()
    move_member(config, "F", "development")
    departments = {dept["department_id"]: dept for dept in config["organization"]["departments"]}
    agents = {agent["agent_id"]: agent for agent in config["organization"]["agents"]}
    assert departments["planning"]["member_ids"] == ["G"]
    assert departments["planning"]["headcount"] == 2
    assert departments["development"]["member_ids"] == ["H", "I", "F"]
    assert departments["development"]["headcount"] == 4
    assert agents["F"]["department_id"] == "development"
    assert config["organization"]["total_agents"] == 13
    assert validate_config(config)["valid"]


@pytest.mark.parametrize("agent_id", list("ABCDE"))
def test_leaders_and_general_manager_cannot_be_moved(agent_id):
    with pytest.raises(ValueError):
        move_member(default_config(), agent_id, "planning")


def test_duplicate_department_leader_assignment_is_rejected():
    config = default_config()
    config["organization"]["departments"][0]["leader_id"] = "C"
    result = validate_config(config)
    assert not result["valid"]
    assert {"LEADER_ID_MISMATCH", "DUPLICATE_MEMBERSHIP"} <= codes(result)


@pytest.mark.parametrize("department_id", [[], {}, 7, True])
def test_invalid_agent_department_id_type_returns_validation_error(department_id):
    config = default_config()
    config["organization"]["agents"][5]["department_id"] = department_id
    result = validate_config(config)
    assert not result["valid"]
    assert "AGENT_DEPARTMENT" in codes(result)


@pytest.mark.parametrize("department_id", [[], {}, 7, True])
def test_invalid_department_id_type_returns_validation_error(department_id):
    config = default_config()
    config["organization"]["departments"][0]["department_id"] = department_id
    result = validate_config(config)
    assert not result["valid"]
    assert "DEPARTMENT_ID" in codes(result)


@pytest.mark.parametrize("total_agents", [13.0, "13", True])
def test_total_agents_requires_integer_13(total_agents):
    config = default_config()
    config["organization"]["total_agents"] = total_agents
    assert "TOTAL_AGENTS" in codes(validate_config(config))


@pytest.mark.parametrize("regular_turns", [
    [1, 5, 9, 13, 17, 21, 25],
    [29, 25, 21, 17, 13, 9, 5, 1],
    [1, 5, 9, 13, 17, 21, 25, 29, 30],
])
def test_regular_meeting_schedule_must_match_v1_exactly(regular_turns):
    config = default_config()
    config["emergency_meeting_policy"]["regular_meeting_turns"] = regular_turns
    assert "REGULAR_MEETING_SCHEDULE" in codes(validate_config(config))


@pytest.mark.parametrize("section, index, code", [
    ("agent", 5, "AGENT_DISABLED"),
    ("department", 0, "DEPARTMENT_DISABLED"),
])
def test_v1_rejects_disabled_agents_and_departments(section, index, code):
    config = default_config()
    key = "agents" if section == "agent" else "departments"
    config["organization"][key][index]["enabled"] = False
    assert code in codes(validate_config(config))


@pytest.mark.parametrize("seed", [1201, 1202, 1203])
def test_pilot_seeds_are_valid_without_warnings(seed):
    config = default_config()
    config["experiment"]["seed"] = seed
    result = validate_config(config)
    assert result["valid"]
    assert "SEED_VALUE" not in codes(result)
    assert not any("seed" in issue["path"] for issue in result["warnings"])


def test_v1_research_turn_limit_is_fixed_at_30():
    config = default_config()
    config["experiment"]["max_turns"] = 5
    assert "MAX_TURNS_FIXED" in codes(validate_config(config))


def test_default_seed_and_example_configuration_match():
    assert default_config()["experiment"]["seed"] == 1201
    assert load_config(EXAMPLE) == default_config()


def test_agent_model_edit_keeps_experiment_assignment_in_sync():
    config = default_config()
    set_agent_model(config, "B", "anthropic", "Claude", None)
    assert config["organization"]["agents"][1]["model_id"] is None
    assert config["experiment"]["provider_model_assignments"]["B"] == {
        "provider": "anthropic", "model_label": "Claude", "model_id": None,
    }
    assert validate_config(config)["valid"]


def test_emergency_meeting_policy_loads_as_configuration_only():
    policy = default_config()["emergency_meeting_policy"]
    assert [row["turn"] for row in policy["scenarios"]] == [8, 14, 20]
    assert policy["before_next_action"] is True
    assert policy["period_turns"] == 4
    assert policy["max_meetings_per_period"] == 1
    assert policy["exclude_regular_meeting_turns"] is True
    assert policy["general_delay_triggers"] is False


@pytest.mark.parametrize("mutate, expected", [
    (lambda cfg: cfg["organization"]["agents"].append(deepcopy(cfg["organization"]["agents"][0])), "DUPLICATE_AGENT_ID"),
    (lambda cfg: cfg["organization"]["departments"].append(deepcopy(cfg["organization"]["departments"][0])), "DUPLICATE_DEPARTMENT_ID"),
    (lambda cfg: cfg["organization"]["agents"][5].update(department_id="missing"), "AGENT_DEPARTMENT_MISMATCH"),
    (lambda cfg: cfg["organization"]["departments"][1]["member_ids"].append("F"), "DUPLICATE_MEMBERSHIP"),
    (lambda cfg: cfg["organization"]["departments"][0]["member_ids"].remove("F"), "MEMBERSHIP_MISSING"),
    (lambda cfg: cfg["organization"]["departments"][0].update(leader_id="C"), "LEADER_ID_MISMATCH"),
    (lambda cfg: cfg["organization"]["agents"][0].update(role="member"), "ROLE_ASSIGNMENT"),
    (lambda cfg: cfg["organization"]["agents"][5].update(provider="not-a-provider"), "PROVIDER"),
    (lambda cfg: cfg["organization"]["departments"][0].update(headcount=99), "HEADCOUNT"),
    (lambda cfg: cfg["organization"]["departments"][0].update(leader_id="Z"), "UNKNOWN_AGENT"),
    (lambda cfg: cfg["organization"]["agents"][5].pop("model_label"), "REQUIRED_FIELD"),
    (lambda cfg: cfg["experiment"].update(seed="1201"), "SEED_VALUE"),
    (lambda cfg: cfg["resource_settings"].update(unavailable_includes_start_turn=True), "RESOURCE_SETTING_VALUE"),
    (lambda cfg: cfg["resource_settings"].update(unavailable_duration_turns=3), "RESOURCE_SETTING_VALUE"),
    (lambda cfg: cfg["emergency_meeting_policy"].update(max_meetings_per_period=0), "POLICY_POSITIVE_INTEGER"),
    (lambda cfg: cfg["emergency_meeting_policy"].update(period_turns=3), "POLICY_PERIOD"),
    (lambda cfg: cfg["emergency_meeting_policy"].update(max_meetings_per_period=2), "POLICY_MAX_PER_PERIOD"),
    (lambda cfg: cfg["emergency_meeting_policy"]["scenarios"][0].update(condition="ordinary_delay"), "EMERGENCY_CONDITION"),
    (lambda cfg: cfg["emergency_meeting_policy"]["scenarios"][0].update(condition="shared_infrastructure_failure"), "EMERGENCY_SCENARIO_CONDITION"),
])
def test_invalid_configurations_are_reported(mutate, expected):
    config = default_config()
    mutate(config)
    result = validate_config(config)
    assert not result["valid"]
    assert expected in codes(result)


def test_assignment_drift_is_rejected():
    config = default_config()
    config["organization"]["agents"][5]["provider"] = "anthropic"
    assert "MODEL_ASSIGNMENT_MISMATCH" in codes(validate_config(config))


def test_load_and_save_reject_invalid_configuration(tmp_path):
    config = default_config()
    config["organization"]["agents"][0]["role"] = "member"
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ConfigValidationError):
        load_config(path)
    with pytest.raises(ConfigValidationError):
        save_config(config, tmp_path / "not-written.json")

