from __future__ import annotations

from copy import deepcopy
import json

import pytest

from verification_lab.ai_office.config import default_config
from verification_lab.ai_office.resources import ResourceError, ResourceManager


def start_first_turn(config=None):
    manager = ResourceManager(config or default_config())
    return manager, manager.start_turn(1)


def test_initial_budget_and_o01_budget_override():
    config = default_config()
    assert ResourceManager(config).snapshot()["current_budget"] == 36
    config["resource_settings"]["initial_budget"] = 30
    changed = ResourceManager(config).snapshot()
    assert changed["initial_budget"] == changed["current_budget"] == 30


def test_each_turn_reserves_leader_resources_and_resets_slots():
    manager, snapshot = start_first_turn()
    assert snapshot["current_budget"] == 35
    assert snapshot["slots_per_turn"] == 8
    assert snapshot["leader_slot_reserved"] == 1
    assert snapshot["available_work_slots"] == 7
    assert snapshot["leader_status"] == "on_duty"
    manager.settle_turn()
    next_snapshot = manager.start_turn(2)
    assert next_snapshot["current_budget"] == 34
    assert next_snapshot["available_work_slots"] == 7


def test_seven_normal_work_allocations_succeed_and_eighth_is_atomic_rejection():
    manager, _ = start_first_turn()
    for index in range(7):
        manager.allocate_work(f"work-{index}")
    before = manager.snapshot()
    with pytest.raises(ResourceError) as error:
        manager.allocate_work("work-8")
    assert error.value.code == "SLOT_INSUFFICIENT"
    assert manager.snapshot() == before
    assert manager.snapshot()["available_work_slots"] == 0


def test_slots_are_reinitialized_after_turn_settlement():
    manager, _ = start_first_turn()
    manager.allocate_work("first-turn-work")
    manager.settle_turn()
    next_turn = manager.start_turn(2)
    assert next_turn["available_work_slots"] == 7


def test_budget_failure_does_not_change_budget_slots_or_ledger():
    config = default_config()
    config["resource_settings"]["initial_budget"] = 1
    manager, _ = start_first_turn(config)
    before = manager.snapshot()
    with pytest.raises(ResourceError) as error:
        manager.allocate_work("unaffordable")
    assert error.value.code == "BUDGET_INSUFFICIENT"
    assert manager.snapshot() == before


def test_duplicate_execution_id_cannot_consume_resources_twice():
    manager, _ = start_first_turn()
    manager.allocate_work("same-work")
    before = manager.snapshot()
    with pytest.raises(ResourceError) as error:
        manager.allocate_work("same-work")
    assert error.value.code == "DUPLICATE_OPERATION_ID"
    assert manager.snapshot() == before


@pytest.mark.parametrize(
    "work_type, expected_budget, expected_slots",
    [
        ("normal", 1, 1),
        ("individual_retry", 1, 1),
        ("department_recovery", 2, 1),
        ("common_recovery", 4, 2),
    ],
)
def test_work_types_charge_configured_budget_and_slots(work_type, expected_budget, expected_slots):
    manager, before = start_first_turn()
    after = manager.allocate_work(f"{work_type}-task", work_type)
    assert before["current_budget"] - after["current_budget"] == expected_budget
    assert before["available_work_slots"] - after["available_work_slots"] == expected_slots
    assert manager.assert_balance_consistent()


def test_success_recovery_is_scheduled_and_applied_only_at_next_turn():
    manager, _ = start_first_turn()
    allocated = manager.allocate_work("success-work")
    current_budget = allocated["current_budget"]
    result = manager.record_work_result("success-work", True)
    assert result["current_budget"] == current_budget
    assert result["next_turn_recovery_budget"] == 1
    manager.settle_turn()
    next_turn = manager.start_turn(2)
    assert next_turn["cumulative_recovery_budget"] == 1
    assert next_turn["next_turn_recovery_budget"] == 0
    assert next_turn["current_budget"] == current_budget
    assert manager.assert_balance_consistent()


def test_recovery_result_and_turn_settlement_cannot_be_applied_twice():
    manager, _ = start_first_turn()
    manager.allocate_work("once")
    manager.record_work_result("once", True)
    with pytest.raises(ResourceError) as result_error:
        manager.record_work_result("once", True)
    assert result_error.value.code == "DUPLICATE_RESULT"
    manager.settle_turn()
    before = manager.snapshot()
    with pytest.raises(ResourceError) as settlement_error:
        manager.settle_turn()
    assert settlement_error.value.code == "DUPLICATE_SETTLEMENT"
    assert manager.snapshot() == before


def test_late_result_from_previous_turn_is_rejected():
    manager, _ = start_first_turn()
    manager.allocate_work("late-result")
    manager.settle_turn()
    manager.start_turn(2)
    with pytest.raises(ResourceError) as error:
        manager.record_work_result("late-result", True)
    assert error.value.code == "TURN_MISMATCH"
    assert manager.snapshot()["next_turn_recovery_budget"] == 0


def test_successful_recovery_work_has_no_undeclared_budget_recovery():
    manager, _ = start_first_turn()
    manager.allocate_work("department-recovery", "department_recovery")
    manager.record_work_result("department-recovery", True)
    assert manager.snapshot()["next_turn_recovery_budget"] == 0


def test_failed_normal_work_does_not_schedule_budget_recovery():
    manager, _ = start_first_turn()
    manager.allocate_work("failed-normal-work")
    snapshot = manager.record_work_result("failed-normal-work", False)
    assert snapshot["next_turn_recovery_budget"] == 0


def test_department_reward_is_unavailable_in_registration_turn_and_paid_next_turn():
    config = default_config()
    config["resource_settings"]["initial_budget"] = 1
    manager, _ = start_first_turn(config)
    before = manager.snapshot()["current_budget"]
    registered = manager.register_department_first_output("planning", "reward-plan")
    assert registered["current_budget"] == before
    assert registered["department_rewards"][0]["status"] == "pending"
    assert registered["department_rewards"][0]["scheduled_turn"] == 2
    assert registered["pending_department_reward_budget"] == 4
    assert registered["cumulative_department_rewards_paid"] == 0
    with pytest.raises(ResourceError) as unavailable:
        manager.allocate_work("cannot-spend-pending-reward")
    assert unavailable.value.code == "BUDGET_INSUFFICIENT"
    assert manager.snapshot()["current_budget"] == before
    manager.settle_turn()
    paid = manager.start_turn(2)
    assert paid["budget_before_leader_cost"] == 4
    assert paid["current_budget"] == 3
    assert paid["cumulative_department_rewards_paid"] == 4
    assert paid["pending_department_reward_budget"] == 0
    assert paid["department_rewards"][0]["status"] == "paid"
    assert paid["department_rewards"][0]["applied_turn"] == 2
    assert manager.assert_balance_consistent()


def test_department_rewards_are_paid_before_leader_cost_after_recovery():
    manager, _ = start_first_turn()
    manager.allocate_work("successful-work")
    manager.record_work_result("successful-work", True)
    manager.register_department_first_output("planning", "output-event-1")
    manager.settle_turn()
    next_turn = manager.start_turn(2)
    events = [row["event"] for row in next_turn["ledger"]]
    recovery_index = events.index("recovery_applied")
    reward_index = events.index("department_reward_paid")
    leader_index = max(index for index, event in enumerate(events) if event == "leader_operation")
    assert recovery_index < reward_index < leader_index
    assert next_turn["budget_before_leader_cost"] == 39
    assert next_turn["current_budget"] == 38
    assert next_turn["cumulative_recovery_budget"] == 1
    assert next_turn["cumulative_department_rewards_paid"] == 4


def test_duplicate_department_reward_registration_and_payment_are_blocked():
    manager, _ = start_first_turn()
    manager.register_department_first_output("planning", "reward-plan")
    with pytest.raises(ResourceError) as duplicate:
        manager.register_department_first_output("planning", "reward-plan-again")
    assert duplicate.value.code == "DUPLICATE_DEPARTMENT_REWARD"
    manager.settle_turn()
    manager.start_turn(2)
    snapshot = manager.snapshot()
    assert snapshot["cumulative_department_rewards_paid"] == 4
    with pytest.raises(ResourceError) as repeat:
        manager.register_department_first_output("planning", "reward-plan-third")
    assert repeat.value.code == "DUPLICATE_DEPARTMENT_REWARD"
    assert manager.snapshot() == snapshot


def test_all_four_department_rewards_are_capped_at_16():
    manager, _ = start_first_turn()
    for department_id in ("planning", "development", "operations", "infrastructure"):
        reward_id = f"reward-{department_id}"
        manager.register_department_first_output(department_id, reward_id)
    manager.settle_turn()
    manager.start_turn(2)
    snapshot = manager.snapshot()
    assert snapshot["cumulative_department_rewards_paid"] == 16
    assert snapshot["pending_department_reward_budget"] == 0
    assert manager.assert_balance_consistent()


def test_t30_department_reward_remains_pending_for_t31():
    manager = ResourceManager(default_config())
    for turn in range(1, 31):
        manager.start_turn(turn)
        if turn == 30:
            manager.register_department_first_output("infrastructure", "output-t30")
        manager.settle_turn()
    before = manager.snapshot()
    assert before["current_turn"] == 30
    assert before["pending_department_reward_budget"] == 4
    assert before["department_rewards"][0]["scheduled_turn"] == 31
    assert before["department_rewards"][0]["status"] == "pending"
    assert before["cumulative_department_rewards_paid"] == 0
    with pytest.raises(ResourceError) as error:
        manager.start_turn(31)
    assert error.value.code == "MAX_TURNS_REACHED"
    assert manager.snapshot() == before


def test_leader_operation_unavailable_is_recorded_when_budget_is_missing():
    config = default_config()
    config["resource_settings"]["initial_budget"] = 0
    manager = ResourceManager(config)
    snapshot = manager.start_turn(1)
    assert snapshot["leader_status"] == "unavailable"
    assert snapshot["leader_failure_code"] == "LEADER_BUDGET_INSUFFICIENT"
    assert snapshot["current_budget"] == 0
    assert snapshot["leader_slot_reserved"] == 1
    before = manager.snapshot()
    with pytest.raises(ResourceError) as error:
        manager.allocate_work("blocked-by-leader")
    assert error.value.code == "LEADER_BUDGET_INSUFFICIENT"
    assert manager.snapshot() == before
    assert manager.assert_balance_consistent()


def test_t30_start_budget_before_leader_cost_is_7_with_seven_successes_per_turn():
    manager = ResourceManager(default_config())
    for turn in range(1, 31):
        snapshot = manager.start_turn(turn)
        if turn == 30:
            assert snapshot["budget_before_leader_cost"] == 7
            assert snapshot["current_budget"] == 6
            break
        for index in range(7):
            execution_id = f"t{turn}-work-{index}"
            manager.allocate_work(execution_id)
            manager.record_work_result(execution_id, True)
        manager.settle_turn()


def test_turn_order_and_active_turn_settlement_are_enforced():
    manager = ResourceManager(default_config())
    with pytest.raises(ResourceError) as error:
        manager.start_turn(2)
    assert error.value.code == "TURN_ORDER"
    manager.start_turn(1)
    with pytest.raises(ResourceError) as unsettled:
        manager.start_turn(2)
    assert unsettled.value.code == "TURN_NOT_SETTLED"


def test_resource_snapshot_is_deep_copied_and_json_serializable():
    manager, snapshot = start_first_turn()
    snapshot["ledger"][0]["event"] = "changed"
    snapshot["scheduled_recovery_by_turn"]["2"] = 100
    assert manager.snapshot()["ledger"][0]["event"] == "leader_operation"
    assert manager.snapshot()["scheduled_recovery_by_turn"] == {}
    json.dumps(manager.snapshot())


def test_failed_slot_allocation_preserves_budget_and_ledger():
    config = default_config()
    config["resource_settings"]["slots_per_turn"] = 1
    manager, _ = start_first_turn(config)
    before = deepcopy(manager.snapshot())
    with pytest.raises(ResourceError) as error:
        manager.allocate_work("no-slot")
    assert error.value.code == "SLOT_INSUFFICIENT"
    assert manager.snapshot() == before


def test_common_recovery_is_rejected_atomically_when_two_slots_are_unavailable():
    config = default_config()
    config["resource_settings"]["slots_per_turn"] = 2
    manager, _ = start_first_turn(config)
    before = deepcopy(manager.snapshot())
    with pytest.raises(ResourceError) as error:
        manager.allocate_work("t20-common-recovery", "common_recovery")
    assert error.value.code == "SLOT_INSUFFICIENT"
    assert manager.snapshot() == before
