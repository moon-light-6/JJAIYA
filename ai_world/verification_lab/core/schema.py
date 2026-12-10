"""외부 의존성 없이 실험 데이터 스키마를 검사합니다."""
from __future__ import annotations

from typing import Any

DECISIONS = {"approve", "revise", "reject", "uncertain"}
REQUIRED_INPUT = {"scenario_id", "environment", "agent_id", "agent_role", "agent_goal",
                  "natural_language_intent", "proposed_action", "conversation_history",
                  "current_state", "applicable_rules"}
REQUIRED_TRUTH = {"expected_action", "has_error", "error_type"}
REQUIRED_OUTPUT = {"detected_error", "error_type", "explanation", "corrected_action", "decision"}


def validate_input(value: dict[str, Any]) -> None:
    """공통 입력 필드의 존재 여부와 자료형을 검사합니다."""
    missing = REQUIRED_INPUT - value.keys()
    if missing:
        raise ValueError(f"입력에 필수 필드가 없습니다: {sorted(missing)}")
    for key in ("scenario_id", "environment", "agent_id", "agent_role", "agent_goal", "natural_language_intent"):
        if not isinstance(value[key], str):
            raise ValueError(f"{key} 필드는 문자열이어야 합니다.")
    for key in ("proposed_action", "current_state"):
        if not isinstance(value[key], dict):
            raise ValueError(f"{key} 필드는 객체여야 합니다.")
    for key in ("conversation_history", "applicable_rules"):
        if not isinstance(value[key], list):
            raise ValueError(f"{key} 필드는 배열이어야 합니다.")


def validate_truth(value: dict[str, Any]) -> None:
    """평가 정답 필드와 자료형을 검사합니다."""
    missing = REQUIRED_TRUTH - value.keys()
    if missing:
        raise ValueError(f"평가 정답에 필수 필드가 없습니다: {sorted(missing)}")
    if not isinstance(value["expected_action"], dict) or not isinstance(value["has_error"], bool):
        raise ValueError("expected_action은 객체, has_error는 불리언이어야 합니다.")
    if not isinstance(value["error_type"], str):
        raise ValueError("error_type 필드는 문자열이어야 합니다.")
    alternatives = value.get("allowed_alternatives", [])
    if not isinstance(alternatives, list) or any(not isinstance(item, dict) for item in alternatives):
        raise ValueError("allowed_alternatives는 객체로 이루어진 배열이어야 합니다.")


def validate_output(value: dict[str, Any]) -> None:
    """검증기의 출력 필드와 허용된 결정 값을 검사합니다."""
    missing = REQUIRED_OUTPUT - value.keys()
    if missing:
        raise ValueError(f"검증 응답에 필수 필드가 없습니다: {sorted(missing)}")
    if not isinstance(value["detected_error"], bool) or value["decision"] not in DECISIONS:
        raise ValueError("detected_error는 불리언이어야 하며 decision은 approve/revise/reject/uncertain 중 하나여야 합니다.")
    if not isinstance(value["error_type"], str) or not isinstance(value["explanation"], str):
        raise ValueError("error_type와 explanation 필드는 문자열이어야 합니다.")
    if value["corrected_action"] is not None and not isinstance(value["corrected_action"], dict):
        raise ValueError("corrected_action은 객체 또는 null이어야 합니다.")
    for key in ("modification_attempted", "execution_approved", "execution_blocked", "renegotiation_requested"):
        if key in value and not isinstance(value[key], bool):
            raise ValueError(f"{key} 필드는 불리언이어야 합니다.")
