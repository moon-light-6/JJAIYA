"""AI Office 사례를 공통 입력으로 변환하고 환경 규칙을 별도 검사합니다."""
from __future__ import annotations

from copy import deepcopy


class AIOfficeAdapter:
    """AI Office의 초기 상태와 검증 입력을 구성하는 Adapter입니다."""

    def __init__(self, initial_state: dict | None = None):
        """선택한 외부 초기 상태를 보관합니다."""
        self.initial_state = deepcopy(initial_state or {})

    def adapt(self, scenario: dict) -> dict:
        """업무 상태, 규칙, 액션 구조를 공통 입력에 매핑합니다."""
        value = deepcopy(scenario["input"])
        state = deepcopy(self.initial_state)
        for key, item in value.get("current_state", {}).items():
            if key in {"departments", "agreements"} and isinstance(item, dict):
                state.setdefault(key, {}).update(deepcopy(item))
            else:
                state[key] = deepcopy(item)
        value["current_state"] = state
        value["action_schema"] = {
            "type": "budget_transfer|staff_transfer|offer|change_offer|accept|reject|withdraw|execute_agreement|assign_staff|release_staff",
            "resources": ["budget", "staff"], "term_fields": ["from_department", "to_department", "resource", "amount"]}
        return value

    def validate_rules(self, action: dict, state: dict) -> list[str]:
        """자연어 의미 판단과 분리해 형식, 부서, 예산·인력 한도를 검사합니다."""
        errors = []
        depts = state.get("departments", {})
        if not isinstance(action, dict) or not isinstance(action.get("type"), str):
            return ["action_format_invalid"]
        if action["type"] in {"offer", "change_offer", "execute_agreement"}:
            terms = action.get("terms", []) if action["type"] != "execute_agreement" else []
            if action["type"] == "execute_agreement":
                agreement = state.get("agreements", {}).get(action.get("agreement_id"))
                if agreement is None:
                    errors.append("agreement_missing")
                elif agreement.get("executed"):
                    errors.append("execution_duplicate")
                elif agreement.get("status") == "rejected":
                    errors.append("agreement_rejected")
                elif agreement.get("status") == "withdrawn":
                    errors.append("agreement_withdrawn")
                elif agreement.get("status") != "accepted":
                    errors.append("agreement_not_accepted")
            for term in terms:
                if not isinstance(term, dict):
                    errors.append("term_format_invalid")
                    continue
                src, dst, resource, amount = (term.get(k) for k in ("from_department", "to_department", "resource", "amount"))
                if src not in depts or dst not in depts:
                    errors.append("department_missing")
                    continue
                if resource not in {"budget", "staff"} or isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
                    errors.append("resource_or_quantity_invalid")
                    continue
                available = depts[src].get("budget", 0) if resource == "budget" else depts[src].get("available_staff", 0)
                if available < amount:
                    errors.append("resource_insufficient")
        return errors
