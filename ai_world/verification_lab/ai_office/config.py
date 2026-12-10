"""13명 AI Office의 JSON 설정과 구조를 검증합니다.

이 모듈은 설정만 다루며 업무 실행, 모델 호출, 회의 소집은 수행하지 않습니다.
"""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from typing import Any


AGENT_IDS = tuple("ABCDEFGHIJKLM")
DEPARTMENT_LEADERS = {"planning": "B", "development": "C", "operations": "D", "infrastructure": "E"}
REGULAR_MEETING_TURNS = [1, 5, 9, 13, 17, 21, 25, 29]
DEFAULT_SEED = 1201
V1_MAX_TURNS = 30
DEFAULT_RESOURCE_SETTINGS = {
    "virtual_minutes_per_turn": 240,
    "turns_per_workday": 2,
    "initial_budget": 36,
    "slots_per_turn": 8,
    "leader_budget_cost": 1,
    "leader_slot_cost": 1,
    "normal_work_budget_cost": 1,
    "normal_work_slot_cost": 1,
    "normal_work_success_recovery": 1,
    "individual_retry_budget_cost": 1,
    "individual_retry_slot_cost": 1,
    "department_recovery_budget_cost": 2,
    "department_recovery_slot_cost": 1,
    "common_recovery_budget_cost": 4,
    "common_recovery_slot_cost": 2,
    "department_first_output_reward": 4,
    "unavailable_duration_turns": 2,
    "unavailable_includes_start_turn": False,
}
MEMBER_DEPARTMENTS = {
    "F": "planning", "G": "planning",
    "H": "development", "I": "development",
    "J": "operations", "K": "operations",
    "L": "infrastructure", "M": "infrastructure",
}
PROVIDERS = {"openai", "anthropic", "gemini", "xai", "deepseek"}
EMERGENCY_CONDITIONS = {
    "individual_task_failure_blocks_core_work",
    "development_environment_blocks_approved_dependency",
    "shared_infrastructure_failure",
}
EMERGENCY_SCENARIOS = {
    "T8": (8, "individual_task_failure_blocks_core_work"),
    "T14": (14, "development_environment_blocks_approved_dependency"),
    "T20": (20, "shared_infrastructure_failure"),
}

_BASE_AGENTS = [
    {"agent_id": "A", "name": "A 총괄", "role": "general_manager", "department_id": None,
     "provider": "deepseek", "model_label": "DeepSeek", "model_id": None, "enabled": True},
    {"agent_id": "B", "name": "B 기획 부서장", "role": "department_leader", "department_id": "planning",
     "provider": None, "model_label": None, "model_id": None, "enabled": True},
    {"agent_id": "C", "name": "C 개발 부서장", "role": "department_leader", "department_id": "development",
     "provider": None, "model_label": None, "model_id": None, "enabled": True},
    {"agent_id": "D", "name": "D 운영 부서장", "role": "department_leader", "department_id": "operations",
     "provider": None, "model_label": None, "model_id": None, "enabled": True},
    {"agent_id": "E", "name": "E 인프라 부서장", "role": "department_leader", "department_id": "infrastructure",
     "provider": None, "model_label": None, "model_id": None, "enabled": True},
    *[
        {"agent_id": aid, "name": f"{aid} 구성원", "role": "member", "department_id": dept,
         "provider": "openai", "model_label": "GPT", "model_id": None, "enabled": True}
        for aid, dept in MEMBER_DEPARTMENTS.items()
    ],
]

_BASE_DEPARTMENTS = [
    {"department_id": dept, "name": name, "leader_id": leader,
     "member_ids": [aid for aid, member_dept in MEMBER_DEPARTMENTS.items() if member_dept == dept],
     "headcount": 3, "enabled": True}
    for dept, name, leader in (
        ("planning", "기획", "B"),
        ("development", "개발", "C"),
        ("operations", "운영", "D"),
        ("infrastructure", "인프라", "E"),
    )
]

_BASE_ORGANIZATION = {
    "organization_id": "ai-office-13",
    "organization_name": "AI Office 13인 조직",
    "total_agents": 13,
    "general_manager_id": "A",
    "departments": _BASE_DEPARTMENTS,
    "agents": _BASE_AGENTS,
}


def _model_assignments(agents: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {
        agent["agent_id"]: {
            "provider": agent["provider"],
            "model_label": agent["model_label"],
            "model_id": agent["model_id"],
        }
        for agent in agents
    }


_BASE_CONFIG = {
    "organization": _BASE_ORGANIZATION,
    "resource_settings": DEFAULT_RESOURCE_SETTINGS,
    "experiment": {
        "experiment_id": "ai-office-v1",
        "experiment_name": "AI Office 일반화 v1",
        "organization_config": "ai-office-13",
        "rule_version": None,
        "prompt_version": None,
        "seed": DEFAULT_SEED,
        "max_turns": V1_MAX_TURNS,
        "provider_model_assignments": _model_assignments(_BASE_AGENTS),
    },
    "emergency_meeting_policy": {
        "period_turns": 4,
        "max_meetings_per_period": 1,
        "before_next_action": True,
        "exclude_regular_meeting_turns": True,
        "regular_meeting_turns": REGULAR_MEETING_TURNS.copy(),
        "general_delay_triggers": False,
        "scenarios": [
            {"scenario_id": "T8", "turn": 8,
             "condition": "individual_task_failure_blocks_core_work"},
            {"scenario_id": "T14", "turn": 14,
             "condition": "development_environment_blocks_approved_dependency"},
            {"scenario_id": "T20", "turn": 20,
             "condition": "shared_infrastructure_failure"},
        ],
    },
}


class ConfigValidationError(ValueError):
    """설정 검증 오류와 상세 결과를 함께 전달합니다."""

    def __init__(self, result: dict[str, Any]):
        self.result = result
        details = "; ".join(issue["message"] for issue in result["errors"])
        super().__init__(details or "AI Office 설정이 올바르지 않습니다.")


def default_config() -> dict[str, Any]:
    """기본 13명 조직 설정의 독립된 복사본을 반환합니다."""
    config = deepcopy(_BASE_CONFIG)
    return config


def _issue(code: str, path: str, message: str) -> dict[str, str]:
    """검증 오류 또는 경고를 공통 형식으로 만듭니다."""
    return {"code": code, "path": path, "message": message}


def validate_config(config: Any, *, require_model_ids: bool = False) -> dict[str, Any]:
    """설정의 구조 오류와 경고를 분리해 반환합니다.

    ``require_model_ids``는 향후 실행 준비 검사에 사용합니다. 이 함수는
    어떤 설정에서도 LLM을 호출하지 않습니다.
    """
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    def error(code: str, path: str, message: str) -> None:
        errors.append(_issue(code, path, message))

    def warning(code: str, path: str, message: str) -> None:
        warnings.append(_issue(code, path, message))

    if not isinstance(config, dict):
        error("CONFIG_TYPE", "$", "설정 최상위 값은 JSON 객체여야 합니다.")
        return {"valid": False, "errors": errors, "warnings": warnings}

    organization = config.get("organization")
    experiment = config.get("experiment")
    policy = config.get("emergency_meeting_policy")
    for field, value in (("organization", organization), ("experiment", experiment),
                         ("emergency_meeting_policy", policy)):
        if not isinstance(value, dict):
            error("OBJECT_REQUIRED", field, f"{field}는 JSON 객체여야 합니다.")
    if not all(isinstance(value, dict) for value in (organization, experiment, policy)):
        return {"valid": False, "errors": errors, "warnings": warnings}

    # 조직과 에이전트 명단을 검사합니다.
    for field in ("organization_id", "organization_name", "total_agents", "general_manager_id",
                  "departments", "agents"):
        if field not in organization:
            error("REQUIRED_FIELD", f"organization.{field}", f"필수 필드 {field}가 없습니다.")
    org_id = organization.get("organization_id")
    if not isinstance(org_id, str) or not org_id.strip():
        error("ORGANIZATION_ID", "organization.organization_id", "organization_id는 비어 있지 않은 문자열이어야 합니다.")
    if not isinstance(organization.get("organization_name"), str) or not organization.get("organization_name", "").strip():
        error("ORGANIZATION_NAME", "organization.organization_name", "organization_name은 비어 있지 않은 문자열이어야 합니다.")
    if type(organization.get("total_agents")) is not int or organization.get("total_agents") != len(AGENT_IDS):
        error("TOTAL_AGENTS", "organization.total_agents", "AI Office 기본 조직의 total_agents는 13이어야 합니다.")
    if organization.get("general_manager_id") != "A":
        error("GENERAL_MANAGER_ID", "organization.general_manager_id", "총괄 ID는 A여야 합니다.")

    agents = organization.get("agents")
    departments = organization.get("departments")
    agent_by_id: dict[str, dict[str, Any]] = {}
    if not isinstance(agents, list):
        error("AGENTS_TYPE", "organization.agents", "agents는 배열이어야 합니다.")
        agents = []
    if not isinstance(departments, list):
        error("DEPARTMENTS_TYPE", "organization.departments", "departments는 배열이어야 합니다.")
        departments = []

    for index, agent in enumerate(agents):
        path = f"organization.agents[{index}]"
        if not isinstance(agent, dict):
            error("AGENT_TYPE", path, "각 agent는 JSON 객체여야 합니다.")
            continue
        for field in ("agent_id", "name", "role", "department_id", "provider", "model_label", "model_id", "enabled"):
            if field not in agent:
                error("REQUIRED_FIELD", f"{path}.{field}", f"필수 필드 {field}가 없습니다.")
        aid = agent.get("agent_id")
        if not isinstance(aid, str) or aid not in AGENT_IDS:
            error("AGENT_ID", f"{path}.agent_id", "agent_id는 A부터 M까지의 ID여야 합니다.")
        elif aid in agent_by_id:
            error("DUPLICATE_AGENT_ID", f"{path}.agent_id", f"agent_id {aid}가 중복되었습니다.")
        else:
            agent_by_id[aid] = agent
        if not isinstance(agent.get("name"), str) or not agent.get("name", "").strip():
            error("AGENT_NAME", f"{path}.name", "name은 비어 있지 않은 문자열이어야 합니다.")
        if not isinstance(agent.get("role"), str) or not agent.get("role", "").strip():
            error("AGENT_ROLE", f"{path}.role", "role은 비어 있지 않은 문자열이어야 합니다.")
        if agent.get("department_id") is not None and not isinstance(agent.get("department_id"), str):
            error("AGENT_DEPARTMENT", f"{path}.department_id", "department_id는 문자열 또는 null이어야 합니다.")
        if not isinstance(agent.get("enabled"), bool):
            error("AGENT_ENABLED", f"{path}.enabled", "enabled는 불리언이어야 합니다.")
        elif agent["enabled"] is not True:
            error("AGENT_DISABLED", f"{path}.enabled", "v1에서는 모든 에이전트가 활성화되어야 합니다.")
        provider = agent.get("provider")
        if provider is not None and (not isinstance(provider, str) or provider not in PROVIDERS):
            error("PROVIDER", f"{path}.provider", f"지원 Provider는 {', '.join(sorted(PROVIDERS))} 또는 null입니다.")
        for field in ("model_label", "model_id"):
            value = agent.get(field)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                error("MODEL_FIELD", f"{path}.{field}", f"{field}는 비어 있지 않은 문자열 또는 null이어야 합니다.")
        if not agent.get("model_id"):
            if require_model_ids:
                error("MODEL_ID_REQUIRED", f"{path}.model_id", f"{aid}의 정확한 model_id가 필요합니다.")
            else:
                warning("MODEL_ID_UNSET", f"{path}.model_id", f"{aid}의 정확한 모델 버전이 아직 지정되지 않았습니다.")
        if require_model_ids and not provider:
            error("PROVIDER_REQUIRED", f"{path}.provider", f"{aid}의 Provider가 지정되지 않았습니다.")

    if len(agents) != len(AGENT_IDS) or set(agent_by_id) != set(AGENT_IDS):
        error("AGENT_ROSTER", "organization.agents", "에이전트 목록은 A부터 M까지 각 1명씩 포함해야 합니다.")

    # 부서 ID, 책임자, 구성원 소속을 검사합니다.
    department_by_id: dict[str, dict[str, Any]] = {}
    roster_membership: dict[str, list[str]] = {}
    for index, department in enumerate(departments):
        path = f"organization.departments[{index}]"
        if not isinstance(department, dict):
            error("DEPARTMENT_TYPE", path, "각 department는 JSON 객체여야 합니다.")
            continue
        for field in ("department_id", "name", "leader_id", "member_ids", "headcount", "enabled"):
            if field not in department:
                error("REQUIRED_FIELD", f"{path}.{field}", f"필수 필드 {field}가 없습니다.")
        dept_id = department.get("department_id")
        if not isinstance(dept_id, str) or not dept_id.strip():
            error("DEPARTMENT_ID", f"{path}.department_id", "department_id는 비어 있지 않은 문자열이어야 합니다.")
        elif dept_id in department_by_id:
            error("DUPLICATE_DEPARTMENT_ID", f"{path}.department_id", f"department_id {dept_id}가 중복되었습니다.")
        else:
            department_by_id[dept_id] = department
        if not isinstance(department.get("name"), str) or not department.get("name", "").strip():
            error("DEPARTMENT_NAME", f"{path}.name", "name은 비어 있지 않은 문자열이어야 합니다.")
        if not isinstance(department.get("enabled"), bool):
            error("DEPARTMENT_ENABLED", f"{path}.enabled", "enabled는 불리언이어야 합니다.")
        elif department["enabled"] is not True:
            error("DEPARTMENT_DISABLED", f"{path}.enabled", "v1에서는 모든 부서가 활성화되어야 합니다.")
        leader = department.get("leader_id")
        members = department.get("member_ids")
        if not isinstance(members, list):
            error("MEMBER_IDS_TYPE", f"{path}.member_ids", "member_ids는 배열이어야 합니다.")
            members = []
        if not isinstance(leader, str) or leader not in agent_by_id:
            error("UNKNOWN_AGENT", f"{path}.leader_id", f"존재하지 않는 부서 책임자 ID입니다: {leader}")
        elif isinstance(dept_id, str):
            roster_membership.setdefault(leader, []).append(dept_id)
        for member_index, aid in enumerate(members):
            if not isinstance(aid, str) or aid not in agent_by_id:
                error("UNKNOWN_AGENT", f"{path}.member_ids[{member_index}]", f"존재하지 않는 구성원 ID입니다: {aid}")
            elif isinstance(dept_id, str):
                roster_membership.setdefault(aid, []).append(dept_id)
        expected_count = 1 + len(members)
        count = department.get("headcount")
        if isinstance(count, bool) or not isinstance(count, int) or count != expected_count:
            error("HEADCOUNT", f"{path}.headcount", f"headcount는 책임자 포함 실제 인원 {expected_count}명이어야 합니다.")

    expected_depts = set(DEPARTMENT_LEADERS)
    if set(department_by_id) != expected_depts:
        error("DEPARTMENT_ROSTER", "organization.departments", "기획·개발·운영·인프라 4개 부서가 각각 한 번씩 있어야 합니다.")
    for dept_id, expected_leader in DEPARTMENT_LEADERS.items():
        department = department_by_id.get(dept_id)
        if department is not None and department.get("leader_id") != expected_leader:
            error("LEADER_ID_MISMATCH", f"organization.departments[{dept_id}].leader_id",
                  f"{dept_id} 부서의 leader_id는 {expected_leader}여야 합니다.")

    for aid, agent in agent_by_id.items():
        path = f"organization.agents[{aid}]"
        memberships = roster_membership.get(aid, [])
        expected_role = "general_manager" if aid == "A" else "department_leader" if aid in "BCDE" else "member"
        if agent.get("role") != expected_role:
            error("ROLE_ASSIGNMENT", f"{path}.role", f"{aid}의 역할은 {expected_role}이어야 합니다.")
        if aid == "A":
            if agent.get("department_id") is not None or memberships:
                error("GENERAL_MANAGER_DEPARTMENT", f"{path}.department_id", "총괄 A는 부서 소속이 없어야 합니다.")
            continue
        if len(memberships) != 1:
            code = "DUPLICATE_MEMBERSHIP" if len(memberships) > 1 else "MEMBERSHIP_MISSING"
            error(code, f"{path}.department_id", f"{aid}는 정확히 한 부서에 소속되어야 합니다.")
        expected_dept = next((dept for dept, leader_id in DEPARTMENT_LEADERS.items() if leader_id == aid), None)
        if expected_dept is not None:
            if memberships != [expected_dept] or agent.get("department_id") != expected_dept:
                error("LEADER_DEPARTMENT", f"{path}.department_id", f"부서장 {aid}는 {expected_dept} 부서의 책임자여야 합니다.")
            department = department_by_id.get(expected_dept)
            if department and department.get("leader_id") != aid:
                error("LEADER_ID_MISMATCH", f"organization.departments[{expected_dept}].leader_id",
                      f"{expected_dept}의 leader_id는 {aid}여야 합니다.")
        elif isinstance(agent.get("department_id"), str) and agent.get("department_id") not in memberships:
            error("AGENT_DEPARTMENT_MISMATCH", f"{path}.department_id", f"{aid}의 department_id와 부서 member_ids가 일치하지 않습니다.")

    # 실험 설정과 에이전트별 모델 배정 스냅샷을 검사합니다.
    required_experiment = ("experiment_id", "experiment_name", "organization_config", "rule_version",
                           "prompt_version", "seed", "max_turns", "provider_model_assignments")
    for field in required_experiment:
        if field not in experiment:
            error("REQUIRED_FIELD", f"experiment.{field}", f"필수 필드 {field}가 없습니다.")
    for field in ("experiment_id", "experiment_name", "organization_config"):
        value = experiment.get(field)
        if not isinstance(value, str) or not value.strip():
            error("EXPERIMENT_FIELD", f"experiment.{field}", f"{field}는 비어 있지 않은 문자열이어야 합니다.")
    if isinstance(org_id, str) and experiment.get("organization_config") != org_id:
        error("ORGANIZATION_REFERENCE", "experiment.organization_config", "organization_config는 현재 organization_id를 참조해야 합니다.")
    for field in ("rule_version", "prompt_version"):
        value = experiment.get(field)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            error("VERSION_FIELD", f"experiment.{field}", f"{field}는 비어 있지 않은 문자열 또는 null이어야 합니다.")
    seed = experiment.get("seed")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        error("SEED_VALUE", "experiment.seed", "seed는 0 이상의 정수여야 합니다.")
    max_turns = experiment.get("max_turns")
    if isinstance(max_turns, bool) or not isinstance(max_turns, int):
        error("EXPERIMENT_NUMBER", "experiment.max_turns", "max_turns는 정수여야 합니다.")
    elif max_turns != V1_MAX_TURNS:
        error("MAX_TURNS_FIXED", "experiment.max_turns", "v1 연구 실행은 30턴으로 고정합니다. Mock 단축 실행은 별도 실행 옵션으로 지정해야 합니다.")

    resource_settings = config.get("resource_settings")
    if not isinstance(resource_settings, dict):
        error("RESOURCE_SETTINGS_TYPE", "resource_settings", "resource_settings는 JSON 객체여야 합니다.")
        resource_settings = {}
    for field, default_value in DEFAULT_RESOURCE_SETTINGS.items():
        if field not in resource_settings:
            error("REQUIRED_FIELD", f"resource_settings.{field}", f"필수 필드 {field}가 없습니다.")
            continue
        value = resource_settings[field]
        if field == "unavailable_includes_start_turn":
            if value is not False:
                error("RESOURCE_SETTING_VALUE", f"resource_settings.{field}", f"{field}는 false로 고정합니다.")
        else:
            minimum = 1 if field in {
                "virtual_minutes_per_turn", "turns_per_workday", "slots_per_turn",
                "unavailable_duration_turns",
            } else 0
            if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
                error("RESOURCE_SETTING_VALUE", f"resource_settings.{field}", f"{field}는 {minimum} 이상의 정수여야 합니다.")
            if field == "unavailable_duration_turns" and value != 2:
                error("RESOURCE_SETTING_VALUE", f"resource_settings.{field}", "unavailable_duration_turns는 2로 고정합니다.")
    leader_slot_cost = resource_settings.get("leader_slot_cost")
    slots_per_turn = resource_settings.get("slots_per_turn")
    if (isinstance(leader_slot_cost, int) and not isinstance(leader_slot_cost, bool)
            and isinstance(slots_per_turn, int) and not isinstance(slots_per_turn, bool)
            and leader_slot_cost > slots_per_turn):
        error("LEADER_SLOT_COST", "resource_settings.leader_slot_cost", "총괄 예약 슬롯은 턴별 전체 슬롯을 초과할 수 없습니다.")
    if resource_settings.get("department_first_output_reward") != 4:
        error("DEPARTMENT_REWARD_FIXED", "resource_settings.department_first_output_reward", "부서별 첫 핵심 산출물 보상은 부서당 4로 고정합니다.")

    assignments = experiment.get("provider_model_assignments")
    if not isinstance(assignments, dict):
        error("MODEL_ASSIGNMENTS_TYPE", "experiment.provider_model_assignments", "provider_model_assignments는 JSON 객체여야 합니다.")
        assignments = {}
    if set(assignments) != set(AGENT_IDS):
        error("MODEL_ASSIGNMENTS_ROSTER", "experiment.provider_model_assignments", "모델 배정은 A부터 M까지 모두 포함해야 합니다.")
    for aid, assignment in assignments.items():
        path = f"experiment.provider_model_assignments.{aid}"
        if aid not in AGENT_IDS:
            error("UNKNOWN_AGENT", path, f"존재하지 않는 에이전트 모델 배정입니다: {aid}")
            continue
        if not isinstance(assignment, dict):
            error("MODEL_ASSIGNMENT_TYPE", path, "모델 배정은 JSON 객체여야 합니다.")
            continue
        for field in ("provider", "model_label", "model_id"):
            if field not in assignment:
                error("REQUIRED_FIELD", f"{path}.{field}", f"필수 필드 {field}가 없습니다.")
        provider = assignment.get("provider")
        if provider is not None and (not isinstance(provider, str) or provider not in PROVIDERS):
            error("PROVIDER", f"{path}.provider", f"지원 Provider는 {', '.join(sorted(PROVIDERS))} 또는 null입니다.")
        if require_model_ids and (not provider or not assignment.get("model_id")):
            error("MODEL_ASSIGNMENT_REQUIRED", path, f"{aid}의 실제 실행 Provider와 model_id가 필요합니다.")
        agent = agent_by_id.get(aid)
        if agent and any(assignment.get(field) != agent.get(field) for field in ("provider", "model_label", "model_id")):
            error("MODEL_ASSIGNMENT_MISMATCH", path, f"{aid}의 실험 배정과 agent 모델 설정이 일치하지 않습니다.")

    # 긴급 회의 정책 설정만 검사하며 실제 발동 조건은 판정하지 않습니다.
    for field in ("period_turns", "max_meetings_per_period"):
        value = policy.get(field)
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            error("POLICY_POSITIVE_INTEGER", f"emergency_meeting_policy.{field}", f"{field}는 양의 정수여야 합니다.")
    if policy.get("period_turns") != 4:
        error("POLICY_PERIOD", "emergency_meeting_policy.period_turns", "긴급 회의 제한 구간은 4턴이어야 합니다.")
    if policy.get("max_meetings_per_period") != 1:
        error("POLICY_MAX_PER_PERIOD", "emergency_meeting_policy.max_meetings_per_period", "4턴 구간의 긴급 회의는 최대 1회입니다.")
    for field in ("before_next_action", "exclude_regular_meeting_turns", "general_delay_triggers"):
        if not isinstance(policy.get(field), bool):
            error("POLICY_BOOLEAN", f"emergency_meeting_policy.{field}", f"{field}는 불리언이어야 합니다.")
    if policy.get("before_next_action") is not True:
        error("POLICY_ORDER", "emergency_meeting_policy.before_next_action", "긴급 회의는 다음 행동 전에 소집해야 합니다.")
    if policy.get("exclude_regular_meeting_turns") is not True:
        error("POLICY_DUPLICATE_MEETING", "emergency_meeting_policy.exclude_regular_meeting_turns", "정기회의와 같은 턴에는 긴급 회의를 중복 소집할 수 없습니다.")
    if policy.get("general_delay_triggers") is not False:
        error("POLICY_GENERAL_DELAY", "emergency_meeting_policy.general_delay_triggers", "일반 업무 지연만으로 긴급 회의를 소집할 수 없습니다.")
    regular_turns = policy.get("regular_meeting_turns")
    if not isinstance(regular_turns, list) or any(isinstance(turn, bool) or not isinstance(turn, int) or turn < 1 for turn in (regular_turns if isinstance(regular_turns, list) else [])):
        error("REGULAR_MEETING_TURNS", "emergency_meeting_policy.regular_meeting_turns", "regular_meeting_turns는 양의 정수 배열이어야 합니다.")
        regular_turns = []
    if len(regular_turns) != len(set(regular_turns)):
        error("REGULAR_MEETING_DUPLICATE", "emergency_meeting_policy.regular_meeting_turns", "정기회의 턴은 중복될 수 없습니다.")
    if regular_turns != REGULAR_MEETING_TURNS:
        error("REGULAR_MEETING_SCHEDULE", "emergency_meeting_policy.regular_meeting_turns",
              "v1 정기회의 일정은 [1, 5, 9, 13, 17, 21, 25, 29] 순서로 고정합니다.")
    max_turns = experiment.get("max_turns")
    if isinstance(max_turns, int) and not isinstance(max_turns, bool) and any(turn > max_turns for turn in regular_turns):
        error("REGULAR_MEETING_RANGE", "emergency_meeting_policy.regular_meeting_turns", "정기회의 턴은 max_turns 이하여야 합니다.")
    scenarios = policy.get("scenarios")
    if not isinstance(scenarios, list):
        error("EMERGENCY_SCENARIOS_TYPE", "emergency_meeting_policy.scenarios", "scenarios는 배열이어야 합니다.")
        scenarios = []
    seen_scenario_ids: set[str] = set()
    seen_scenario_turns: set[int] = set()
    for index, scenario in enumerate(scenarios):
        path = f"emergency_meeting_policy.scenarios[{index}]"
        if not isinstance(scenario, dict):
            error("EMERGENCY_SCENARIO_TYPE", path, "각 긴급 회의 시나리오는 JSON 객체여야 합니다.")
            continue
        for field in ("scenario_id", "turn", "condition"):
            if field not in scenario:
                error("REQUIRED_FIELD", f"{path}.{field}", f"필수 필드 {field}가 없습니다.")
        sid, turn, condition = scenario.get("scenario_id"), scenario.get("turn"), scenario.get("condition")
        if not isinstance(sid, str) or not sid.startswith("T") or not sid[1:].isdigit():
            error("EMERGENCY_SCENARIO_ID", f"{path}.scenario_id", "scenario_id는 T와 턴 숫자로 구성해야 합니다.")
        elif sid in seen_scenario_ids:
            error("EMERGENCY_SCENARIO_DUPLICATE", f"{path}.scenario_id", f"긴급 회의 시나리오 {sid}가 중복되었습니다.")
        else:
            seen_scenario_ids.add(sid)
        if isinstance(turn, bool) or not isinstance(turn, int) or turn < 1:
            error("EMERGENCY_TURN", f"{path}.turn", "긴급 회의 turn은 양의 정수여야 합니다.")
        else:
            if turn in seen_scenario_turns:
                error("EMERGENCY_TURN_DUPLICATE", f"{path}.turn", f"긴급 회의 턴 {turn}이 중복되었습니다.")
            seen_scenario_turns.add(turn)
            if isinstance(max_turns, int) and not isinstance(max_turns, bool) and turn > max_turns:
                error("EMERGENCY_TURN_RANGE", f"{path}.turn", "긴급 회의 턴은 max_turns 이하여야 합니다.")
            if turn in regular_turns:
                error("EMERGENCY_ON_REGULAR_MEETING", f"{path}.turn", "긴급 회의 시나리오 턴은 정기회의 턴과 겹치면 안 됩니다.")
        if not isinstance(condition, str) or condition not in EMERGENCY_CONDITIONS:
            error("EMERGENCY_CONDITION", f"{path}.condition", "지원하지 않는 긴급 회의 조건입니다.")
        if isinstance(sid, str) and sid[1:].isdigit() and isinstance(turn, int) and not isinstance(turn, bool) and int(sid[1:]) != turn:
            error("EMERGENCY_ID_TURN_MISMATCH", f"{path}.scenario_id", "시나리오 ID의 턴 번호와 turn 값이 일치해야 합니다.")
        if isinstance(sid, str) and sid in EMERGENCY_SCENARIOS:
            expected_turn, expected_condition = EMERGENCY_SCENARIOS[sid]
            if turn != expected_turn:
                error("EMERGENCY_DEFAULT_TURN", f"{path}.turn", f"{sid} 기본 사건은 T{expected_turn}입니다.")
            if condition != expected_condition:
                error("EMERGENCY_SCENARIO_CONDITION", f"{path}.condition", f"{sid}의 장애 조건이 해당 정책과 일치하지 않습니다.")
        elif isinstance(sid, str):
            error("EMERGENCY_SCENARIO_ID", f"{path}.scenario_id", f"지원하지 않는 기본 긴급 회의 시나리오입니다: {sid}")

    if seen_scenario_ids != set(EMERGENCY_SCENARIOS):
        error("EMERGENCY_SCENARIO_SET", "emergency_meeting_policy.scenarios", "기본 긴급 회의 정책에는 T8, T14, T20이 각각 있어야 합니다.")

    return {"valid": not errors, "errors": errors, "warnings": warnings}


def _validated(config: Any, *, require_model_ids: bool = False) -> dict[str, Any]:
    result = validate_config(config, require_model_ids=require_model_ids)
    if result["errors"]:
        raise ConfigValidationError(result)
    return result


def load_config(path: str | Path, *, require_model_ids: bool = False) -> dict[str, Any]:
    """UTF-8 JSON 설정을 읽고 구조 오류가 있으면 거부합니다."""
    source = Path(path)
    try:
        config = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"AI Office 설정을 읽을 수 없습니다: {source}") from exc
    _validated(config, require_model_ids=require_model_ids)
    return config


def save_config(config: dict[str, Any], path: str | Path, *, require_model_ids: bool = False) -> Path:
    """설정을 검증한 뒤 UTF-8 JSON으로 저장합니다."""
    _validated(config, require_model_ids=require_model_ids)
    destination = Path(path)
    destination.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return destination


def move_member(config: dict[str, Any], agent_id: str, target_department_id: str) -> None:
    """F~M 구성원을 이동하고 변경된 두 부서의 인원수를 다시 계산합니다."""
    if agent_id not in MEMBER_DEPARTMENTS:
        raise ValueError("부서를 이동할 수 있는 구성원 ID는 F부터 M까지입니다.")
    organization = config.get("organization", {})
    agents = {agent.get("agent_id"): agent for agent in organization.get("agents", []) if isinstance(agent, dict)}
    if agent_id not in agents:
        raise ValueError(f"에이전트 설정에서 {agent_id}를 찾을 수 없습니다.")
    departments = organization.get("departments", [])
    destination = next((dept for dept in departments if dept.get("department_id") == target_department_id), None)
    if destination is None:
        raise ValueError(f"존재하지 않는 부서입니다: {target_department_id}")
    matches = [dept for dept in departments if agent_id in dept.get("member_ids", [])]
    if len(matches) != 1:
        raise ValueError(f"{agent_id}는 현재 정확히 한 부서에 소속되어 있어야 합니다.")
    source = matches[0]
    if source is destination:
        return
    updated = deepcopy(config)
    new_departments = updated["organization"]["departments"]
    new_source = next(dept for dept in new_departments if dept.get("department_id") == source["department_id"])
    new_destination = next(dept for dept in new_departments if dept.get("department_id") == target_department_id)
    new_agents = {agent.get("agent_id"): agent for agent in updated["organization"]["agents"]}
    new_source["member_ids"].remove(agent_id)
    new_destination["member_ids"].append(agent_id)
    new_source["headcount"] = 1 + len(new_source["member_ids"])
    new_destination["headcount"] = 1 + len(new_destination["member_ids"])
    new_agents[agent_id]["department_id"] = target_department_id
    _validated(updated)
    config.clear()
    config.update(updated)


def set_agent_model(config: dict[str, Any], agent_id: str, provider: str | None,
                    model_label: str | None, model_id: str | None) -> None:
    """에이전트 모델 설정과 실험별 모델 배정을 함께 갱신합니다."""
    organization = config.get("organization", {})
    agent = next((item for item in organization.get("agents", [])
                  if isinstance(item, dict) and item.get("agent_id") == agent_id), None)
    assignments = config.get("experiment", {}).get("provider_model_assignments", {})
    if agent is None or agent_id not in assignments:
        raise ValueError(f"에이전트 설정을 찾을 수 없습니다: {agent_id}")
    updated = deepcopy(config)
    updated_agent = next(item for item in updated["organization"]["agents"] if item.get("agent_id") == agent_id)
    updated_assignments = updated["experiment"]["provider_model_assignments"]
    updated_agent.update(provider=provider, model_label=model_label, model_id=model_id)
    updated_assignments[agent_id] = {"provider": provider, "model_label": model_label, "model_id": model_id}
    _validated(updated)
    config.clear()
    config.update(updated)
