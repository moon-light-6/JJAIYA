"""에이전트의 턴별 운영 상태와 unavailable 복귀 시점을 관리합니다."""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Iterable

from .config import AGENT_IDS, validate_config


class AgentStateError(ValueError):
    """에이전트 상태 변경을 거부할 때 오류 코드를 전달합니다."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


class AgentStateManager:
    """승인된 배정과 최종 자원 배정 실패 입력만으로 상태를 갱신합니다."""

    def __init__(self, config: dict[str, Any]):
        result = validate_config(config)
        if result["errors"]:
            raise AgentStateError("INVALID_CONFIG", "AI Office 설정이 올바르지 않습니다.")
        settings = config["resource_settings"]
        self._duration = settings["unavailable_duration_turns"]
        self._includes_start_turn = settings["unavailable_includes_start_turn"]
        self._max_turns = config["experiment"]["max_turns"]
        self._turn = 0
        self._agents = {
            agent_id: {
                "agent_id": agent_id,
                "status": "standby",
                "unavailable_started_turn": None,
                "unavailable_duration_turns": None,
                "return_turn": None,
                "failure_reason": None,
                "failure_event_id": None,
            }
            for agent_id in AGENT_IDS
        }
        self._failure_events: dict[str, tuple[tuple[str, ...], str]] = {}

    @property
    def current_turn(self) -> int:
        return self._turn

    def advance_turn(self, turn: int) -> dict[str, Any]:
        """다음 턴으로 이동하고 복귀 시점이 지난 구성원을 standby로 돌립니다."""
        if isinstance(turn, bool) or not isinstance(turn, int):
            raise AgentStateError("TURN_TYPE", "turn은 정수여야 합니다.")
        if turn > self._max_turns:
            raise AgentStateError("MAX_TURNS_REACHED", "최대 운영 턴 이후에는 상태를 진행할 수 없습니다.")
        if turn != self._turn + 1:
            raise AgentStateError("TURN_ORDER", "턴은 현재 턴의 다음 순서로만 진행할 수 있습니다.")
        self._turn = turn
        for agent in self._agents.values():
            if agent["status"] == "unavailable" and agent["return_turn"] is not None:
                if turn >= agent["return_turn"]:
                    agent.update({
                        "status": "standby",
                        "unavailable_started_turn": None,
                        "unavailable_duration_turns": None,
                        "return_turn": None,
                        "failure_reason": None,
                        "failure_event_id": None,
                    })
        return self.snapshot()

    def approve_assignments(self, on_duty_agent_ids: Iterable[str]) -> dict[str, Any]:
        """최종 승인된 계획의 실제 업무 배정 대상을 on_duty로 표시합니다."""
        if self._turn == 0:
            raise AgentStateError("TURN_NOT_ACTIVE", "업무 배정 전 턴을 시작해야 합니다.")
        if isinstance(on_duty_agent_ids, (str, bytes)):
            raise AgentStateError("ASSIGNMENT_TYPE", "on_duty_agent_ids는 에이전트 ID 목록이어야 합니다.")
        try:
            selected = list(on_duty_agent_ids)
        except TypeError as exc:
            raise AgentStateError("ASSIGNMENT_TYPE", "on_duty_agent_ids는 에이전트 ID 목록이어야 합니다.") from exc
        if any(not isinstance(agent_id, str) for agent_id in selected):
            raise AgentStateError("AGENT_ID", "에이전트 ID는 문자열이어야 합니다.")
        if len(selected) != len(set(selected)):
            raise AgentStateError("DUPLICATE_ASSIGNMENT", "같은 에이전트를 중복 배정할 수 없습니다.")
        unknown = set(selected) - set(self._agents)
        if unknown:
            raise AgentStateError("UNKNOWN_AGENT", "존재하지 않는 에이전트가 포함되어 있습니다.")
        unavailable = [agent_id for agent_id in selected
                       if self._agents[agent_id]["status"] == "unavailable"]
        if unavailable:
            raise AgentStateError("AGENT_UNAVAILABLE", "unavailable 상태의 에이전트는 배정할 수 없습니다.")

        for agent_id, agent in self._agents.items():
            if agent["status"] != "unavailable":
                agent["status"] = "on_duty" if agent_id in selected else "standby"
        return self.snapshot()

    def record_final_allocation_failure(
        self,
        agent_ids: Iterable[str],
        cause: str,
        *,
        failure_event_id: str,
    ) -> dict[str, Any]:
        """최종 승인 계획에서 실제 자원 배정 실패가 확정된 on_duty만 unavailable로 전환합니다."""
        if self._turn == 0:
            raise AgentStateError("TURN_NOT_ACTIVE", "자원 배정 실패를 기록하기 전에 턴을 시작해야 합니다.")
        if not isinstance(cause, str) or not cause.strip():
            raise AgentStateError("FAILURE_CAUSE", "발생 원인을 비워 둘 수 없습니다.")
        if isinstance(agent_ids, (str, bytes)):
            raise AgentStateError("AGENT_ID", "agent_ids는 에이전트 ID 목록이어야 합니다.")
        try:
            failed = list(agent_ids)
        except TypeError as exc:
            raise AgentStateError("AGENT_ID", "agent_ids는 에이전트 ID 목록이어야 합니다.") from exc
        if any(not isinstance(agent_id, str) for agent_id in failed):
            raise AgentStateError("AGENT_ID", "에이전트 ID는 문자열이어야 합니다.")
        if len(failed) != len(set(failed)):
            raise AgentStateError("DUPLICATE_ASSIGNMENT", "같은 에이전트를 중복 기록할 수 없습니다.")
        unknown = set(failed) - set(self._agents)
        if unknown:
            raise AgentStateError("UNKNOWN_AGENT", "존재하지 않는 에이전트가 포함되어 있습니다.")
        if not isinstance(failure_event_id, str) or not failure_event_id.strip():
            raise AgentStateError("FAILURE_EVENT_ID", "failure_event_id는 비어 있지 않은 문자열이어야 합니다.")
        fingerprint = (tuple(sorted(failed)), cause)
        previous = self._failure_events.get(failure_event_id)
        if previous is not None:
            if previous != fingerprint:
                raise AgentStateError("FAILURE_EVENT_ID_REUSE", "같은 failure_event_id에 다른 실패 내용이 전달되었습니다.")
            return self.snapshot()

        self._failure_events[failure_event_id] = fingerprint
        for agent_id in failed:
            agent = self._agents[agent_id]
            if agent["status"] != "on_duty":
                continue
            return_turn = self._return_turn(self._turn) if self._includes_start_turn is not None else None
            agent.update({
                "status": "unavailable",
                "unavailable_started_turn": self._turn,
                "unavailable_duration_turns": self._duration,
                "return_turn": return_turn,
                "failure_reason": cause,
                "failure_event_id": failure_event_id,
            })
        return self.snapshot()

    def _return_turn(self, start_turn: int) -> int:
        if self._includes_start_turn:
            return start_turn + self._duration
        return start_turn + self._duration + 1

    def assert_can_execute(self, agent_id: str, turn: int | None = None) -> bool:
        """실제 업무 실행 전 에이전트가 현재 on_duty인지 확인합니다."""
        if not isinstance(agent_id, str) or agent_id not in self._agents:
            raise AgentStateError("UNKNOWN_AGENT", "존재하지 않는 에이전트입니다.")
        check_turn = self._turn if turn is None else turn
        if check_turn != self._turn or self._turn == 0:
            raise AgentStateError("TURN_MISMATCH", "현재 운영 턴의 상태만 업무 실행에 사용할 수 있습니다.")
        status = self._agents[agent_id]["status"]
        if status == "unavailable":
            raise AgentStateError("AGENT_UNAVAILABLE", "unavailable 상태의 에이전트는 업무를 실행할 수 없습니다.")
        if status != "on_duty":
            raise AgentStateError("AGENT_NOT_ON_DUTY", "standby 상태의 에이전트는 실제 업무를 실행할 수 없습니다.")
        return True

    def snapshot(self) -> dict[str, Any]:
        """현재 상태를 JSON 직렬화 가능한 독립된 복사본으로 반환합니다."""
        return deepcopy({
            "current_turn": self._turn,
            "unavailable_duration_turns": self._duration,
            "unavailable_includes_start_turn": self._includes_start_turn,
            "agents": self._agents,
            "processed_failure_event_ids": list(self._failure_events),
        })
