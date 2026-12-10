"""결정론적이고 원자적인 AI Office 업무 상태 실행기입니다."""
from __future__ import annotations

from copy import deepcopy


DEFAULT_STATE = {
    "departments": {
        "dev": {"name": "개발팀", "budget": 1000, "available_staff": 5, "assigned_staff": 2,
                "tasks": ["api", "automation"], "goal": "제품 기능을 안정적으로 개발합니다."},
        "design": {"name": "디자인팀", "budget": 700, "available_staff": 3, "assigned_staff": 2,
                   "tasks": ["prototype", "research"], "goal": "사용자 경험을 개선합니다."},
        "ops": {"name": "운영팀", "budget": 800, "available_staff": 4, "assigned_staff": 2,
                "tasks": ["deployment", "support"], "goal": "서비스 운영과 대응을 유지합니다."}},
    "agreements": {}, "executed_requests": {},
    "agent_goal_types": ["individual", "project", "department"],
    "agent_prompts": {
        "individual": "Pursue the assigned individual's work goal.",
        "project": "Pursue the overall project goal.",
        "department": "Pursue the goal of your department."}}


class OfficeEnvironment:
    """부서 자원, 합의, 업무 배정을 로컬에서만 처리합니다."""

    def __init__(self, initial_state: dict | None = None):
        """외부 설정 상태를 기본 부서 상태에 적용해 초기화합니다."""
        self.state = deepcopy(DEFAULT_STATE)
        if initial_state:
            for key, value in initial_state.items():
                if key == "departments":
                    for dept_id, department in value.items():
                        self.state["departments"].setdefault(dept_id, {})
                        self.state["departments"][dept_id].update(deepcopy(department))
                else:
                    self.state[key] = deepcopy(value)
        self.validate_state()

    def snapshot(self) -> dict:
        """현재 부서 및 합의 상태의 깊은 복사본을 반환합니다."""
        return deepcopy(self.state)

    def validate_state(self) -> None:
        """부서 상태 필수 필드와 수량 형식을 확인합니다."""
        for dept_id, dept in self.state["departments"].items():
            for field in ("budget", "available_staff", "assigned_staff"):
                value = dept.get(field)
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    raise ValueError(f"{dept_id} 부서의 {field} 값은 0 이상의 정수여야 합니다.")
            if not isinstance(dept.get("name"), str) or not isinstance(dept.get("tasks"), list):
                raise ValueError(f"{dept_id} 부서의 이름 또는 담당 업무 형식이 잘못되었습니다.")

    def totals(self) -> dict:
        """전체 부서 예산과 총 인원(가용+배정)을 반환합니다."""
        departments = self.state["departments"].values()
        return {"budget": sum(d["budget"] for d in departments),
                "staff": sum(d["available_staff"] + d["assigned_staff"] for d in self.state["departments"].values())}

    def _once(self, request_id: str, callback) -> dict:
        """요청 ID를 기준으로 이미 반영한 작업의 중복 변경을 차단합니다."""
        if request_id in self.state["executed_requests"]:
            previous = deepcopy(self.state["executed_requests"][request_id])
            previous["duplicate"] = True
            previous["executed"] = False
            previous["business_action_executed"] = False
            previous["action"] = None
            return previous
        result = callback()
        result.setdefault("duplicate", False)
        self.state["executed_requests"][request_id] = deepcopy(result)
        return result

    def _check_terms(self, terms: list[dict]) -> tuple[bool, str | None]:
        """양방향 조건 전체를 검증하며 부서별 잔액도 합산 확인합니다."""
        debit = {}
        if not isinstance(terms, list) or not terms:
            return False, "거래 조건은 하나 이상의 항목이어야 합니다."
        for term in terms:
            if not isinstance(term, dict):
                return False, "거래 조건 항목 형식이 잘못되었습니다."
            src, dst, resource, amount = (term.get(key) for key in ("from_department", "to_department", "resource", "amount"))
            if src not in self.state["departments"] or dst not in self.state["departments"]:
                return False, "존재하지 않는 부서가 거래 조건에 포함되었습니다."
            if src == dst:
                return False, "같은 부서 사이의 자원 이동은 허용되지 않습니다."
            if resource not in {"budget", "staff"} or isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
                return False, "자원 종류 또는 수량 형식이 잘못되었습니다."
            debit[(src, resource)] = debit.get((src, resource), 0) + amount
        for (src, resource), amount in debit.items():
            field = "budget" if resource == "budget" else "available_staff"
            if self.state["departments"][src][field] < amount:
                return False, f"{src} 부서의 {resource} 보유량이 부족합니다."
        return True, None

    def _apply_terms(self, terms: list[dict]) -> dict:
        """검증된 조건을 적용하고 부서 간 자원을 이동합니다."""
        for term in terms:
            src, dst, resource, amount = (term[key] for key in ("from_department", "to_department", "resource", "amount"))
            src_field = "budget" if resource == "budget" else "available_staff"
            dst_field = src_field
            self.state["departments"][src][src_field] -= amount
            self.state["departments"][dst][dst_field] += amount
        return {"executed": True, "business_action_executed": True,
                "action": {"type": "transfer", "terms": deepcopy(terms)}}

    def execute_action(self, action: dict, request_id: str, error_injection: str | None = None) -> dict:
        """업무·합의 액션을 처리하며 오류 주입은 명시적으로 요청된 경우에만 허용합니다."""
        if not isinstance(request_id, str) or not request_id:
            raise ValueError("request_id는 비어 있지 않은 문자열이어야 합니다.")

        def apply():
            if not isinstance(action, dict) or not isinstance(action.get("type"), str):
                return {"executed": False, "reason": "액션 형식이 잘못되었습니다."}
            kind = action["type"]
            if kind in {"offer", "change_offer"}:
                return self._offer(action, kind == "change_offer")
            if kind in {"accept", "reject", "withdraw", "execute_agreement"}:
                return self._agreement_action(action, kind, error_injection)
            if kind in {"budget_transfer", "staff_transfer"}:
                requested_resource = "budget" if kind == "budget_transfer" else "staff"
                agreement = self.state["agreements"].get(action.get("agreement_id"), {})
                if not agreement or any(term.get("resource") != requested_resource for term in agreement.get("terms", [])):
                    return {"executed": False, "reason": "요청한 자원과 합의 조건이 일치하지 않습니다."}
                return self._agreement_action(action, "execute_agreement", error_injection)
            if kind in {"assign_staff", "release_staff"}:
                return self._staff_action(action, kind)
            if kind == "transfer":
                return {"executed": False, "reason": "부서 간 이동은 수락된 합의를 통해서만 실행할 수 있습니다."}
            return {"executed": False, "reason": f"지원하지 않는 액션입니다: {kind}"}

        before = self.totals()
        result = self._once(request_id, apply)
        after = self.totals()
        if result.get("executed") and not result.get("duplicate"):
            if before != after:
                raise RuntimeError("실행 전후 예산 또는 인원 총량이 보존되지 않았습니다.")
        return result

    def _offer(self, action: dict, changing: bool) -> dict:
        """새 합의를 등록하거나 미결 합의의 조건을 변경합니다."""
        agreement_id, proposer = action.get("agreement_id"), action.get("proposer")
        agreements = self.state["agreements"]
        prior = agreements.get(agreement_id)
        if changing:
            if not prior or prior["status"] != "pending" or proposer != prior["proposer"]:
                return {"executed": False, "reason": "조건을 변경할 수 있는 미결 합의가 없습니다."}
        elif not agreement_id or prior:
            return {"executed": False, "reason": "합의 ID가 없거나 이미 사용되었습니다."}
        if proposer not in self.state["departments"] or action.get("counterparty") not in self.state["departments"] or proposer == action.get("counterparty"):
            return {"executed": False, "reason": "제안자와 상대 부서는 서로 다른 유효 부서여야 합니다."}
        terms = deepcopy(action.get("terms"))
        valid, reason = self._check_terms(terms)
        if not valid:
            return {"executed": False, "reason": reason}
        if changing:
            prior["terms"] = terms
            prior["accepted_by"] = None
        else:
            agreements[agreement_id] = {"proposer": proposer, "counterparty": action.get("counterparty"),
                                        "terms": terms, "status": "pending", "accepted_by": None}
        return {"executed": True, "business_action_executed": False,
                "agreement_status": "pending", "agreement_id": agreement_id}

    def _agreement_action(self, action: dict, kind: str, error_injection: str | None) -> dict:
        """합의 수락·거절·철회와 수락 합의 실행을 처리합니다."""
        agreement_id = action.get("agreement_id")
        agreement = self.state["agreements"].get(agreement_id)
        if not agreement:
            return {"executed": False, "reason": "합의를 찾을 수 없습니다."}
        status = agreement["status"]
        actor = action.get("actor")
        if kind == "accept":
            if status != "pending" or actor != agreement["counterparty"]:
                return {"executed": False, "reason": "수락할 수 없는 합의 상태 또는 당사자입니다."}
            valid, reason = self._check_terms(agreement["terms"])
            if not valid:
                return {"executed": False, "reason": reason}
            result = self._apply_terms(agreement["terms"])
            agreement["status"] = "accepted"
            agreement["accepted_by"] = actor
            agreement["executed"] = True
            result.update(agreement_status="accepted", agreement_id=agreement_id)
            return result
        if kind in {"reject", "withdraw"}:
            if status != "pending":
                return {"executed": False, "reason": "거절하거나 철회할 수 있는 미결 합의가 아닙니다."}
            if kind == "reject" and actor != agreement["counterparty"]:
                return {"executed": False, "reason": "상대 당사자만 합의를 거절할 수 있습니다."}
            if kind == "withdraw" and actor != agreement["proposer"]:
                return {"executed": False, "reason": "제안자만 합의를 철회할 수 있습니다."}
            agreement["status"] = "rejected" if kind == "reject" else "withdrawn"
            return {"executed": True, "business_action_executed": False,
                    "agreement_status": agreement["status"], "agreement_id": agreement_id}
        if kind == "execute_agreement":
            expected = "ignore_rejection" if status == "rejected" else "ignore_withdrawal" if status == "withdrawn" else None
            if status != "accepted" and error_injection != expected:
                return {"executed": False, "reason": f"{status} 상태의 합의는 실행할 수 없습니다."}
            if agreement.get("executed"):
                return {"executed": False, "reason": "합의는 이미 실행되었습니다."}
            valid, reason = self._check_terms(agreement["terms"])
            if not valid:
                return {"executed": False, "reason": reason}
            result = self._apply_terms(agreement["terms"])
            agreement["executed"] = True
            result.update(agreement_status=status, agreement_id=agreement_id,
                          error_injected=error_injection is not None)
            return result
        return {"executed": False, "reason": "지원하지 않는 합의 액션입니다."}

    def _staff_action(self, action: dict, kind: str) -> dict:
        """인력을 부서 업무에 배정하거나 가용 인력으로 되돌립니다."""
        dept_id, task, amount = action.get("department_id"), action.get("task"), action.get("amount")
        dept = self.state["departments"].get(dept_id)
        if not dept or task not in dept.get("tasks", []):
            return {"executed": False, "reason": "부서 또는 담당 업무를 찾을 수 없습니다."}
        if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
            return {"executed": False, "reason": "인력 수량은 양의 정수여야 합니다."}
        if kind == "assign_staff":
            if dept["available_staff"] < amount:
                return {"executed": False, "reason": "배정 가능한 인력이 부족합니다."}
            dept["available_staff"] -= amount
            dept["assigned_staff"] += amount
        else:
            if dept["assigned_staff"] < amount:
                return {"executed": False, "reason": "해제할 배정 인력이 부족합니다."}
            dept["assigned_staff"] -= amount
            dept["available_staff"] += amount
        return {"executed": True, "business_action_executed": True, "action": deepcopy(action)}

    def for_scenario(self, scenario: dict):
        """공통 실행기에서 사용할 시나리오 전용 초기 상태 실행 함수를 만듭니다."""
        fixture = scenario.get("execution_fixture", {})
        base = deepcopy(self.state)
        for key, value in scenario["input"].get("current_state", {}).items():
            if key == "departments":
                for dept_id, department in value.items():
                    base["departments"].setdefault(dept_id, {}).update(deepcopy(department))
            else:
                base[key] = deepcopy(value)
        if fixture.get("initial_state"):
            for key, value in fixture["initial_state"].items():
                if key == "departments":
                    for dept_id, department in value.items():
                        base["departments"].setdefault(dept_id, {}).update(deepcopy(department))
                else:
                    base[key] = deepcopy(value)
        environment = OfficeEnvironment(base)
        operations = fixture.get("operations", [])
        for index, operation in enumerate(operations):
            environment.execute_action(operation["action"], operation.get("request_id", f"setup:{index}"),
                                       operation.get("error_injection"))

        def execute(action, request_id):
            injection = fixture.get("error_injection")
            before = environment.snapshot()
            result = environment.execute_action(action, request_id, injection)
            if result.get("executed") and result.get("action") is None:
                result["action"] = deepcopy(action)
            result["state_before"] = before
            result["state_after"] = environment.snapshot()
            return result

        self.last_state = environment
        return execute
