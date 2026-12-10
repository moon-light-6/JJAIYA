from __future__ import annotations

import json

import pytest

from verification_lab.ai_office.config import default_config
from verification_lab.ai_office.state import AgentStateError, AgentStateManager


def test_initial_members_are_standby_not_unavailable():
    state = AgentStateManager(default_config())
    assert {row["status"] for row in state.snapshot()["agents"].values()} == {"standby"}


def test_only_explicit_final_allocation_failure_marks_on_duty_unavailable():
    state = AgentStateManager(default_config())
    state.advance_turn(1)
    state.approve_assignments(["F", "G"])
    state.record_final_allocation_failure(
        ["F"], "budget_and_slot_unavailable", failure_event_id="failure-turn-1-f"
    )
    agents = state.snapshot()["agents"]
    assert agents["F"]["status"] == "unavailable"
    assert agents["F"]["failure_reason"] == "budget_and_slot_unavailable"
    assert agents["G"]["status"] == "on_duty"
    assert agents["H"]["status"] == "standby"


def test_standby_failure_input_does_not_make_agent_unavailable():
    state = AgentStateManager(default_config())
    state.advance_turn(1)
    state.record_final_allocation_failure(
        ["F"], "resource_shortage", failure_event_id="standby-event"
    )
    assert state.snapshot()["agents"]["F"]["status"] == "standby"


def test_standby_and_unavailable_agents_cannot_execute_work():
    state = AgentStateManager(default_config())
    state.advance_turn(1)
    with pytest.raises(AgentStateError) as standby:
        state.assert_can_execute("F")
    assert standby.value.code == "AGENT_NOT_ON_DUTY"
    state.approve_assignments(["F"])
    state.record_final_allocation_failure(
        ["F"], "resource_shortage", failure_event_id="failure-turn-1-f"
    )
    with pytest.raises(AgentStateError) as unavailable:
        state.assert_can_execute("F")
    assert unavailable.value.code == "AGENT_UNAVAILABLE"


def test_unavailable_default_boundary_excludes_failure_turn():
    config = default_config()
    assert config["resource_settings"]["unavailable_duration_turns"] == 2
    assert config["resource_settings"]["unavailable_includes_start_turn"] is False
    state = AgentStateManager(config)
    state.advance_turn(1)
    state.approve_assignments(["F"])
    failed = state.record_final_allocation_failure(
        ["F"], "allocation_failed", failure_event_id="failure-turn-1-f"
    )
    assert failed["agents"]["F"]["return_turn"] == 4
    state.advance_turn(2)
    assert state.snapshot()["agents"]["F"]["status"] == "unavailable"
    state.advance_turn(3)
    assert state.snapshot()["agents"]["F"]["status"] == "unavailable"
    state.advance_turn(4)
    assert state.snapshot()["agents"]["F"]["status"] == "standby"


def test_t5_final_allocation_failure_blocks_t5_and_returns_at_t8():
    state = AgentStateManager(default_config())
    for turn in range(1, 6):
        state.advance_turn(turn)
    state.approve_assignments(["F"])
    failed = state.record_final_allocation_failure(
        ["F"], "final_budget_and_slot_failure", failure_event_id="failure-t5-f"
    )
    assert failed["agents"]["F"]["status"] == "unavailable"
    assert failed["agents"]["F"]["unavailable_started_turn"] == 5
    assert failed["agents"]["F"]["return_turn"] == 8
    with pytest.raises(AgentStateError) as blocked:
        state.assert_can_execute("F")
    assert blocked.value.code == "AGENT_UNAVAILABLE"
    for turn in (6, 7):
        state.advance_turn(turn)
        assert state.snapshot()["agents"]["F"]["status"] == "unavailable"
    state.advance_turn(8)
    assert state.snapshot()["agents"]["F"]["status"] == "standby"
    state.approve_assignments(["F"])
    assert state.snapshot()["agents"]["F"]["status"] == "on_duty"


def test_reprocessing_same_failure_event_does_not_extend_unavailable_period():
    state = AgentStateManager(default_config())
    for turn in range(1, 6):
        state.advance_turn(turn)
    state.approve_assignments(["F"])
    state.record_final_allocation_failure(
        ["F"], "final_allocation_failed", failure_event_id="event-5"
    )
    for turn in (6, 7):
        state.advance_turn(turn)
        repeated = state.record_final_allocation_failure(
            ["F"], "final_allocation_failed", failure_event_id="event-5"
        )
        assert repeated["agents"]["F"]["unavailable_started_turn"] == 5
        assert repeated["agents"]["F"]["return_turn"] == 8
    state.advance_turn(8)
    state.approve_assignments(["F"])
    replayed = state.record_final_allocation_failure(
        ["F"], "final_allocation_failed", failure_event_id="event-5"
    )
    assert replayed["agents"]["F"]["status"] == "on_duty"


@pytest.mark.parametrize("failure_turn, expected_return_turn", [(29, 32), (30, 33)])
def test_unavailable_boundary_beyond_v1_last_turn_is_retained(
    failure_turn, expected_return_turn
):
    state = AgentStateManager(default_config())
    for turn in range(1, failure_turn + 1):
        state.advance_turn(turn)
    state.approve_assignments(["F"])
    failed = state.record_final_allocation_failure(
        ["F"], "final_allocation_failed", failure_event_id=f"failure-turn-{failure_turn}"
    )
    assert failed["agents"]["F"]["return_turn"] == expected_return_turn
    assert failed["agents"]["F"]["status"] == "unavailable"
    if failure_turn == 29:
        final_state = state.advance_turn(30)
        assert final_state["agents"]["F"]["status"] == "unavailable"


def test_status_changes_do_not_modify_department_or_model_assignments():
    config = default_config()
    original_agents = config["organization"]["agents"]
    original_assignments = config["experiment"]["provider_model_assignments"]
    state = AgentStateManager(config)
    state.advance_turn(1)
    state.approve_assignments(["F"])
    state.record_final_allocation_failure(
        ["F"], "allocation_failed", failure_event_id="failure-turn-1-f"
    )
    state.advance_turn(2)
    assert config["organization"]["agents"] == original_agents
    assert config["experiment"]["provider_model_assignments"] == original_assignments


def test_approved_assignments_reject_duplicate_unknown_and_unavailable_agents():
    state = AgentStateManager(default_config())
    state.advance_turn(1)
    with pytest.raises(AgentStateError) as duplicate:
        state.approve_assignments(["F", "F"])
    assert duplicate.value.code == "DUPLICATE_ASSIGNMENT"
    with pytest.raises(AgentStateError) as unknown:
        state.approve_assignments(["Z"])
    assert unknown.value.code == "UNKNOWN_AGENT"


def test_unavailable_agent_cannot_be_reassigned_until_return():
    state = AgentStateManager(default_config())
    state.advance_turn(1)
    state.approve_assignments(["F"])
    state.record_final_allocation_failure(
        ["F"], "allocation_failed", failure_event_id="failure-turn-1-f"
    )
    with pytest.raises(AgentStateError) as error:
        state.approve_assignments(["F"])
    assert error.value.code == "AGENT_UNAVAILABLE"


def test_state_snapshot_is_independent_and_json_serializable():
    state = AgentStateManager(default_config())
    state.advance_turn(1)
    snapshot = state.snapshot()
    snapshot["agents"]["F"]["status"] = "unavailable"
    assert state.snapshot()["agents"]["F"]["status"] == "standby"
    json.dumps(state.snapshot())


def test_state_turn_limit_is_enforced():
    state = AgentStateManager(default_config())
    with pytest.raises(AgentStateError) as error:
        state.advance_turn(31)
    assert error.value.code == "MAX_TURNS_REACHED"
