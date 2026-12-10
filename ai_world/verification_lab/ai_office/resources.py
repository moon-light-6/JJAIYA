"""중앙 예산, 업무 슬롯, 회복액과 부서 보상을 관리합니다."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from .config import DEPARTMENT_LEADERS, validate_config


WORK_COST_KEYS = {
    "normal": ("normal_work_budget_cost", "normal_work_slot_cost"),
    "individual_retry": ("individual_retry_budget_cost", "individual_retry_slot_cost"),
    "department_recovery": ("department_recovery_budget_cost", "department_recovery_slot_cost"),
    "common_recovery": ("common_recovery_budget_cost", "common_recovery_slot_cost"),
}


class ResourceError(ValueError):
    """자원 변경 요청을 거부할 때 오류 코드를 전달합니다."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


class ResourceManager:
    """중앙 자원 상태를 원자적으로 변경하고 변경 원장을 유지합니다."""

    def __init__(self, config: dict[str, Any]):
        result = validate_config(config)
        if result["errors"]:
            raise ResourceError("INVALID_CONFIG", "AI Office 설정이 올바르지 않습니다.")
        self._settings = deepcopy(config["resource_settings"])
        self._max_turns = config["experiment"]["max_turns"]
        self._departments = set(DEPARTMENT_LEADERS)
        self._initial_budget = self._settings["initial_budget"]
        self._budget = self._initial_budget
        self._turn = 0
        self._slots_remaining = 0
        self._leader_slot_reserved = 0
        self._leader_status = "not_started"
        self._leader_failure_code: str | None = None
        self._budget_before_leader_cost: int | None = None
        self._cumulative_spending = 0
        self._cumulative_recovery = 0
        self._scheduled_recovery: dict[int, int] = {}
        self._turn_spending: dict[int, int] = {}
        self._execution_records: dict[str, dict[str, Any]] = {}
        self._used_operation_ids: set[str] = set()
        self._settled_turns: set[int] = set()
        self._reward_by_department: dict[str, dict[str, Any]] = {}
        self._pending_rewards_by_turn: dict[int, list[str]] = {}
        self._cumulative_rewards = 0
        self._ledger: list[dict[str, Any]] = []

    def start_turn(self, turn: int) -> dict[str, Any]:
        """턴 자원을 초기화하고 총괄 운영 자원을 함께 예약·차감합니다."""
        if isinstance(turn, bool) or not isinstance(turn, int):
            raise ResourceError("TURN_TYPE", "turn은 정수여야 합니다.")
        if turn > self._max_turns:
            raise ResourceError("MAX_TURNS_REACHED", "최대 운영 턴 이후에는 시작할 수 없습니다.")
        if turn != self._turn + 1:
            raise ResourceError("TURN_ORDER", "턴은 현재 턴의 다음 순서로만 시작할 수 있습니다.")
        if self._turn and self._turn not in self._settled_turns:
            raise ResourceError("TURN_NOT_SETTLED", "다음 턴을 시작하기 전에 현재 턴을 정산해야 합니다.")

        self._turn = turn
        self._slots_remaining = (
            self._settings["slots_per_turn"] - self._settings["leader_slot_cost"]
        )
        self._leader_slot_reserved = self._settings["leader_slot_cost"]
        self._turn_spending[turn] = 0
        recovered = self._scheduled_recovery.pop(turn, 0)
        if recovered:
            self._budget += recovered
            self._cumulative_recovery += recovered
            self._ledger.append({
                "event": "recovery_applied",
                "turn": turn,
                "amount": recovered,
                "source_turn": turn - 1,
            })
        self._apply_due_department_rewards(turn)

        self._budget_before_leader_cost = self._budget
        leader_cost = self._settings["leader_budget_cost"]
        if self._budget >= leader_cost:
            self._budget -= leader_cost
            self._record_spending(turn, leader_cost)
            self._leader_status = "on_duty"
            self._leader_failure_code = None
            self._ledger.append({
                "event": "leader_operation",
                "turn": turn,
                "budget_cost": leader_cost,
                "reserved_slots": self._leader_slot_reserved,
                "status": "on_duty",
            })
        else:
            self._leader_status = "unavailable"
            self._leader_failure_code = "LEADER_BUDGET_INSUFFICIENT"
            self._ledger.append({
                "event": "leader_operation",
                "turn": turn,
                "budget_cost": 0,
                "reserved_slots": self._leader_slot_reserved,
                "status": "unavailable",
                "reason_code": self._leader_failure_code,
            })
        self._assert_balance_consistent()
        return self.snapshot()

    def allocate_work(self, execution_id: str, work_type: str = "normal") -> dict[str, Any]:
        """업무 유형에 필요한 예산과 슬롯을 모두 확인한 뒤 한 번에 차감합니다."""
        if not isinstance(execution_id, str) or not execution_id.strip():
            raise ResourceError("EXECUTION_ID", "execution_id는 비어 있지 않은 문자열이어야 합니다.")
        if execution_id in self._used_operation_ids:
            raise ResourceError("DUPLICATE_OPERATION_ID", "이미 사용된 실행 ID입니다.")
        if not isinstance(work_type, str) or work_type not in WORK_COST_KEYS:
            raise ResourceError("WORK_TYPE", "지원하지 않는 업무 유형입니다.")
        if self._turn == 0 or self._turn in self._settled_turns:
            raise ResourceError("TURN_NOT_ACTIVE", "업무 자원을 배정할 수 있는 활성 턴이 없습니다.")
        if self._leader_status != "on_duty":
            raise ResourceError(
                self._leader_failure_code or "LEADER_UNAVAILABLE",
                "총괄 운영이 불가능한 턴에는 일반 업무를 배정할 수 없습니다.",
            )

        budget_key, slot_key = WORK_COST_KEYS[work_type]
        budget_cost = self._settings[budget_key]
        slot_cost = self._settings[slot_key]
        if self._budget < budget_cost:
            raise ResourceError("BUDGET_INSUFFICIENT", "가용 예산이 부족합니다.")
        if self._slots_remaining < slot_cost:
            raise ResourceError("SLOT_INSUFFICIENT", "가용 업무 슬롯이 부족합니다.")

        self._budget -= budget_cost
        self._slots_remaining -= slot_cost
        self._used_operation_ids.add(execution_id)
        record = {
            "execution_id": execution_id,
            "work_type": work_type,
            "turn": self._turn,
            "budget_cost": budget_cost,
            "slot_cost": slot_cost,
            "result_recorded": False,
            "success": None,
        }
        self._execution_records[execution_id] = record
        self._record_spending(self._turn, budget_cost)
        self._ledger.append({"event": "work_allocated", **record})
        self._assert_balance_consistent()
        return self.snapshot()

    def record_work_result(self, execution_id: str, success: bool) -> dict[str, Any]:
        """명시적으로 전달된 업무 성공 결과에 따라 다음 턴 회복액을 예약합니다."""
        if not isinstance(execution_id, str) or not execution_id.strip():
            raise ResourceError("EXECUTION_ID", "execution_id는 비어 있지 않은 문자열이어야 합니다.")
        if not isinstance(success, bool):
            raise ResourceError("RESULT_TYPE", "success는 불리언이어야 합니다.")
        if self._turn in self._settled_turns:
            raise ResourceError("TURN_SETTLED", "정산이 끝난 턴의 업무 결과는 변경할 수 없습니다.")
        record = self._execution_records.get(execution_id)
        if record is None:
            raise ResourceError("UNKNOWN_EXECUTION_ID", "배정되지 않은 업무 실행 ID입니다.")
        if record["turn"] != self._turn:
            raise ResourceError("TURN_MISMATCH", "업무 실행 결과는 배정된 턴 안에서만 기록할 수 있습니다.")
        if record["result_recorded"]:
            raise ResourceError("DUPLICATE_RESULT", "업무 실행 결과는 한 번만 기록할 수 있습니다.")

        record["result_recorded"] = True
        record["success"] = success
        recovery = (
            self._settings["normal_work_success_recovery"]
            if success and record["work_type"] == "normal"
            else 0
        )
        if recovery:
            due_turn = record["turn"] + 1
            self._scheduled_recovery[due_turn] = self._scheduled_recovery.get(due_turn, 0) + recovery
        self._ledger.append({
            "event": "work_result",
            "execution_id": execution_id,
            "turn": record["turn"],
            "success": success,
            "recovery_scheduled": recovery,
            "recovery_turn": record["turn"] + 1 if recovery else None,
        })
        return self.snapshot()

    def settle_turn(self) -> dict[str, Any]:
        """현재 턴 정산을 한 번만 완료해 다음 턴 진행을 허용합니다."""
        if self._turn == 0:
            raise ResourceError("TURN_NOT_ACTIVE", "정산할 활성 턴이 없습니다.")
        if self._turn in self._settled_turns:
            raise ResourceError("DUPLICATE_SETTLEMENT", "이전 턴 정산은 이미 반영되었습니다.")
        self._settled_turns.add(self._turn)
        self._ledger.append({
            "event": "turn_settled",
            "turn": self._turn,
            "next_turn_recovery": self._scheduled_recovery.get(self._turn + 1, 0),
        })
        self._assert_balance_consistent()
        return self.snapshot()

    def register_department_first_output(self, department_id: str, completion_event_id: str) -> dict[str, Any]:
        """완료 이벤트 ID와 연결해 부서 보상을 등록하고 다음 턴에 반영합니다."""
        reward_id = completion_event_id
        if not isinstance(department_id, str) or department_id not in self._departments:
            raise ResourceError("DEPARTMENT_ID", "존재하지 않는 부서입니다.")
        if not isinstance(reward_id, str) or not reward_id.strip():
            raise ResourceError("REWARD_ID", "reward_id는 비어 있지 않은 문자열이어야 합니다.")
        if reward_id in self._used_operation_ids:
            raise ResourceError("DUPLICATE_OPERATION_ID", "이미 사용된 실행 또는 보상 ID입니다.")
        if self._turn == 0 or self._turn in self._settled_turns:
            raise ResourceError("TURN_NOT_ACTIVE", "보상 등록을 위해 활성 턴이 필요합니다.")
        if department_id in self._reward_by_department:
            raise ResourceError("DUPLICATE_DEPARTMENT_REWARD", "해당 부서의 첫 산출물 보상이 이미 등록되었습니다.")
        reward = {
            "reward_id": reward_id,
            "completion_event_id": completion_event_id,
            "department_id": department_id,
            "amount": self._settings["department_first_output_reward"],
            "status": "pending",
            "registered_turn": self._turn,
            "scheduled_turn": self._turn + 1,
            "applied_turn": None,
        }
        self._used_operation_ids.add(reward_id)
        self._reward_by_department[department_id] = reward
        self._pending_rewards_by_turn.setdefault(self._turn + 1, []).append(reward_id)
        self._ledger.append({"event": "department_reward_registered", **reward})
        return self.snapshot()

    def _apply_due_department_rewards(self, turn: int) -> None:
        """턴 시작 시 도래한 부서 보상을 총괄 비용 전에 중앙 예산에 반영합니다."""
        reward_ids = self._pending_rewards_by_turn.pop(turn, [])
        for reward_id in reward_ids:
            reward = next(
                item for item in self._reward_by_department.values()
                if item["reward_id"] == reward_id
            )
            reward["status"] = "paid"
            reward["applied_turn"] = turn
            self._budget += reward["amount"]
            self._cumulative_rewards += reward["amount"]
            self._ledger.append({
                "event": "department_reward_paid",
                "reward_id": reward_id,
                "department_id": reward["department_id"],
                "turn": turn,
                "amount": reward["amount"],
            })

    def assert_balance_consistent(self) -> bool:
        """현재 예산이 지출·반영 회복·반영 보상 원장과 일치하는지 확인합니다."""
        return self._assert_balance_consistent()

    def _record_spending(self, turn: int, amount: int) -> None:
        self._cumulative_spending += amount
        self._turn_spending[turn] = self._turn_spending.get(turn, 0) + amount

    def _assert_balance_consistent(self) -> bool:
        expected = (
            self._initial_budget - self._cumulative_spending
            + self._cumulative_recovery + self._cumulative_rewards
        )
        if self._budget != expected or self._budget < 0:
            raise ResourceError("BUDGET_INVARIANT", "현재 예산이 자원 원장과 일치하지 않습니다.")
        return True

    def snapshot(self) -> dict[str, Any]:
        """현재 중앙 자원 상태와 변경 원장의 독립된 복사본을 반환합니다."""
        rewards = [deepcopy(value) for value in self._reward_by_department.values()]
        next_turn = self._turn + 1
        return deepcopy({
            "current_turn": self._turn,
            "initial_budget": self._initial_budget,
            "current_budget": self._budget,
            "turn_spending": {str(key): value for key, value in self._turn_spending.items()},
            "cumulative_spending": self._cumulative_spending,
            "next_turn_recovery_budget": self._scheduled_recovery.get(next_turn, 0),
            "scheduled_recovery_by_turn": {
                str(key): value for key, value in self._scheduled_recovery.items()
            },
            "cumulative_recovery_budget": self._cumulative_recovery,
            "department_rewards": rewards,
            "pending_department_rewards": [
                reward for reward in rewards if reward["status"] == "pending"
            ],
            "pending_department_reward_budget": sum(
                reward["amount"] for reward in rewards if reward["status"] == "pending"
            ),
            "cumulative_department_rewards": self._cumulative_rewards,
            "cumulative_department_rewards_paid": self._cumulative_rewards,
            "slots_per_turn": self._settings["slots_per_turn"],
            "leader_slot_reserved": self._leader_slot_reserved,
            "available_work_slots": self._slots_remaining,
            "leader_status": self._leader_status,
            "leader_failure_code": self._leader_failure_code,
            "budget_before_leader_cost": self._budget_before_leader_cost,
            "ledger": deepcopy(self._ledger),
            "balance_consistent": self._assert_balance_consistent(),
        })
