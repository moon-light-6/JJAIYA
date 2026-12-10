"""AI Office 가상 시간과 정기회의 구간을 관리합니다."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from .config import validate_config


class ClockError(ValueError):
    """가상 시간 진행 요청을 거부할 때 오류 코드를 전달합니다."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


class VirtualClock:
    """설정에 따라 턴, 업무일, 가상 시간과 회의 일정을 계산합니다."""

    def __init__(self, config: dict[str, Any]):
        result = validate_config(config)
        if result["errors"]:
            raise ClockError("INVALID_CONFIG", "AI Office 설정이 올바르지 않습니다.")
        self._max_turns = config["experiment"]["max_turns"]
        self._minutes_per_turn = config["resource_settings"]["virtual_minutes_per_turn"]
        self._turns_per_workday = config["resource_settings"]["turns_per_workday"]
        self._meeting_turns = tuple(config["emergency_meeting_policy"]["regular_meeting_turns"])
        self._turn = 0

    @property
    def current_turn(self) -> int:
        return self._turn

    @property
    def workday(self) -> int:
        if self._turn == 0:
            return 0
        return (self._turn + self._turns_per_workday - 1) // self._turns_per_workday

    @property
    def elapsed_virtual_minutes(self) -> int:
        return self._turn * self._minutes_per_turn

    @property
    def is_regular_meeting_turn(self) -> bool:
        return self._turn in self._meeting_turns

    @property
    def current_meeting_window(self) -> dict[str, int] | None:
        if self._turn == 0:
            return None
        meeting_start = next(
            (turn for turn in reversed(self._meeting_turns) if turn <= self._turn),
            None,
        )
        if meeting_start is None:
            return None
        next_meeting = next((turn for turn in self._meeting_turns if turn > meeting_start), None)
        window_end = min(
            meeting_start + 3,
            self._max_turns,
            next_meeting - 1 if next_meeting is not None else self._max_turns,
        )
        if self._turn > window_end:
            return None
        return {
            "meeting_turn": meeting_start,
            "start_turn": meeting_start,
            "end_turn": window_end,
        }

    @property
    def is_final_turn(self) -> bool:
        return self._turn == self._max_turns

    def advance_turn(self) -> dict[str, Any]:
        """가상 시간을 한 턴 진행하고 새 시점의 스냅샷을 반환합니다."""
        if self._turn >= self._max_turns:
            raise ClockError("MAX_TURNS_REACHED", "최대 운영 턴 이후에는 진행할 수 없습니다.")
        self._turn += 1
        return self.snapshot()

    def snapshot(self) -> dict[str, Any]:
        """현재 시간과 회의 정보를 독립된 JSON 호환 사전으로 반환합니다."""
        return deepcopy({
            "current_turn": self.current_turn,
            "workday": self.workday,
            "elapsed_virtual_minutes": self.elapsed_virtual_minutes,
            "is_regular_meeting_turn": self.is_regular_meeting_turn,
            "current_meeting_window": self.current_meeting_window,
            "is_final_turn": self.is_final_turn,
        })
