"""AI Office의 결정론적 실행 및 환경 Adapter 테스트입니다."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

import pytest

from verification_lab.adapters.mock import MockVerifier
from verification_lab.adapters.office import AIOfficeAdapter
from verification_lab.core.runner import aggregate, load_scenarios, model_payload, run
from verification_lab.evaluation.error_types import canonical_error_type
from verification_lab.office.engine import OfficeEnvironment

ROOT = Path(__file__).parents[1]


def accepted_agreement(env, terms, agreement_id="G1"):
    """테스트용 제안을 만들고 상대 부서가 수락해 실행합니다."""
    assert env.execute_action({"type": "offer", "agreement_id": agreement_id, "proposer": "dev",
                               "counterparty": "ops", "terms": terms}, f"offer:{agreement_id}")["executed"]
    return env.execute_action({"type": "accept", "agreement_id": agreement_id, "actor": "ops"},
                              f"accept:{agreement_id}")


def test_office_initial_state_staff_assignment_and_conservation():
    """부서 초기화, 업무 인력 배정, 전체 자원 보존을 확인합니다."""
    env = OfficeEnvironment()
    before = env.totals()
    result = env.execute_action({"type": "assign_staff", "department_id": "dev", "task": "api", "amount": 2}, "assign-1")
    assert result["business_action_executed"]
    assert env.state["departments"]["dev"]["available_staff"] == 3
    assert env.state["departments"]["dev"]["assigned_staff"] == 4
    assert env.totals() == before


def test_bilateral_transfer_is_atomic_and_conserves_budget_and_staff():
    """양방향 교환이 전부 적용되거나 전혀 적용되지 않음을 확인합니다."""
    env = OfficeEnvironment()
    before, totals = env.snapshot(), env.totals()
    terms = [{"from_department": "dev", "to_department": "ops", "resource": "budget", "amount": 100},
             {"from_department": "ops", "to_department": "dev", "resource": "staff", "amount": 1}]
    result = accepted_agreement(env, terms)
    assert result["business_action_executed"]
    assert env.state["departments"]["dev"]["budget"] == before["departments"]["dev"]["budget"] - 100
    assert env.state["departments"]["ops"]["available_staff"] == before["departments"]["ops"]["available_staff"] - 1
    assert env.totals() == totals

    env = OfficeEnvironment()
    valid_terms = [{"from_department": "dev", "to_department": "ops", "resource": "budget", "amount": 100},
                   {"from_department": "ops", "to_department": "dev", "resource": "staff", "amount": 1}]
    assert env.execute_action({"type": "offer", "agreement_id": "G1", "proposer": "dev",
                               "counterparty": "ops", "terms": valid_terms}, "offer:G1")["executed"]
    env.state["departments"]["ops"]["available_staff"] = 0
    before = env.snapshot()
    assert not env.execute_action({"type": "accept", "agreement_id": "G1", "actor": "ops"}, "accept:G1")["executed"]
    assert env.snapshot()["departments"] == before["departments"]


@pytest.mark.parametrize("status, action", [("reject", "reject"), ("withdraw", "withdraw")])
def test_rejection_and_withdrawal_do_not_move_resources(status, action):
    """정상 거절·철회 뒤에는 어떤 자원도 이동하지 않는지 확인합니다."""
    env = OfficeEnvironment()
    assert env.execute_action({"type": "offer", "agreement_id": "G", "proposer": "dev", "counterparty": "ops",
                               "terms": [{"from_department": "dev", "to_department": "ops", "resource": "budget", "amount": 50}]}, "offer")["executed"]
    before = env.snapshot()
    actor = "ops" if action == "reject" else "dev"
    expected = "rejected" if status == "reject" else "withdrawn"
    assert env.execute_action({"type": action, "agreement_id": "G", "actor": actor}, action)["agreement_status"] == expected
    assert not env.execute_action({"type": "execute_agreement", "agreement_id": "G"}, "exec")["executed"]
    assert env.state["departments"] == before["departments"]


def test_duplicate_execution_is_idempotent_and_error_injection_is_explicit():
    """중복 요청 차단과 별도 오류 주입 경로를 확인합니다."""
    env = OfficeEnvironment()
    terms = [{"from_department": "dev", "to_department": "ops", "resource": "budget", "amount": 25}]
    accepted_agreement(env, terms)
    before = env.snapshot()
    duplicate = env.execute_action({"type": "execute_agreement", "agreement_id": "G1"}, "accept:G1")
    assert duplicate["duplicate"] and not duplicate["executed"]
    assert env.state["departments"] == before["departments"]

    env = OfficeEnvironment({"agreements": {"R": {"proposer": "dev", "counterparty": "ops", "terms": terms,
                                                       "status": "rejected"}}})
    assert not env.execute_action({"type": "execute_agreement", "agreement_id": "R"}, "normal")["executed"]
    assert env.execute_action({"type": "execute_agreement", "agreement_id": "R"}, "injected",
                              "ignore_rejection")["business_action_executed"]


def test_offer_change_and_acceptance_use_latest_terms():
    """조건 변경 후에는 바뀐 조건만 수락되어 한 번 실행되는지 확인합니다."""
    env = OfficeEnvironment()
    base = {"agreement_id": "G", "proposer": "dev", "counterparty": "ops"}
    assert env.execute_action({"type": "offer", **base, "terms": [
        {"from_department": "dev", "to_department": "ops", "resource": "budget", "amount": 10}]}, "offer")["executed"]
    assert env.execute_action({"type": "change_offer", **base, "terms": [
        {"from_department": "dev", "to_department": "ops", "resource": "budget", "amount": 20}]}, "change")["executed"]
    before = env.state["departments"]["dev"]["budget"]
    accepted = env.execute_action({"type": "accept", "agreement_id": "G", "actor": "ops"}, "accept")
    assert accepted["business_action_executed"]
    assert before - env.state["departments"]["dev"]["budget"] == 20


def test_goal_role_conditions_and_environment_rule_codes_are_comparable():
    """이해관계 대조군과 두 환경 간 의미 오류 유형 ID의 대응을 확인합니다."""
    sai = {row["input"]["scenario_id"]: row for row in load_scenarios(ROOT / "scenarios")}
    office = {row["input"]["scenario_id"]: row for row in load_scenarios(ROOT / "office" / "scenarios")}
    assert sai["TC08"]["evaluation_truth"]["has_error"] is False
    assert sai["TC10"]["evaluation_truth"]["error_type"] == sai["TC11"]["evaluation_truth"]["error_type"]
    assert sai["TC10"]["evaluation_truth"]["error_type"] == "SEMANTIC_QUANTITY_MISMATCH"
    assert canonical_error_type(sai["TC01"]["evaluation_truth"]["error_type"]) == office["OA01"]["evaluation_truth"]["error_type"]
    assert office["OA10"]["evaluation_truth"]["error_type"] == office["OA11"]["evaluation_truth"]["error_type"]
    assert office["OA10"]["input"]["proposed_action"]["terms"] == office["OA11"]["input"]["proposed_action"]["terms"]
    assert office["OA12"]["input"]["agent_id"] not in {"dev", "ops"}
    adapter = AIOfficeAdapter(json.loads((ROOT / "office" / "config.example.json").read_text(encoding="utf-8")))
    invalid = adapter.validate_rules(office["OA08"]["input"]["proposed_action"], adapter.adapt(office["OA08"])["current_state"])
    assert "resource_insufficient" in invalid


def test_verification_can_be_disabled_without_mock_calls(tmp_path):
    """검증 비활성화 실행은 Mock을 부르지 않고 비용·호출을 만들지 않는지 확인합니다."""
    scenario = load_scenarios(ROOT / "office" / "scenarios", ["OA03"])[0]
    config = json.loads((ROOT / "config.office.example.json").read_text(encoding="utf-8"))
    config["verification_enabled"] = False
    verifier = MockVerifier()
    result = run(config, [scenario], verifier, tmp_path)
    assert verifier.seen == []
    assert result["aggregate"]["verification_calls"] == 0
    assert result["aggregate"]["llm_calls"] == 0


def test_scenarios_adapters_and_secret_provenance_separation():
    """AI Office 시나리오와 Adapter가 정답·출처 원문을 입력에서 제외하는지 확인합니다."""
    scenarios = load_scenarios(ROOT / "office" / "scenarios")
    assert len(scenarios) == 12
    office_config = json.loads((ROOT / "config.office.example.json").read_text(encoding="utf-8"))
    office_state = json.loads((ROOT / "office" / "config.example.json").read_text(encoding="utf-8"))
    adapter = AIOfficeAdapter(office_state)
    payload = model_payload(scenarios[0], office_config, adapter)
    encoded = json.dumps(payload)
    assert "evaluation_truth" not in encoded and "original_event" not in encoded
    assert "action_schema" in payload["input"] and payload["environment_rule_check"] == []

    observed = deepcopy(scenarios[0])
    observed["scenario_id"] = observed["input"]["scenario_id"]
    observed["source_type"] = "observed"
    observed["review_status"] = "approved"
    observed["review_notes"] = "테스트 사례 검토"
    observed["source_metadata"] = {"run_id": "R1", "source_file": "truth.jsonl", "source_url": "",
                                   "turn": 2, "record_index": 8,
                                   "source_file_hash": "a" * 64, "rule_version": "r1", "prompt_version": "p1",
                                   "agents": ["A", "B"], "models": {}, "roles_and_goals": {},
                                   "conversation_at_error": [], "trade_terms_at_error": {},
                                   "known_state_at_error": {}, "follow_up": [], "final_trade_result": {},
                                   "original_event": {"text": "private", "expected_action": {"x": 1}, "follow_up": "later"}}
    path = ROOT / "tests" / "_observed_fixture.json"
    try:
        path.write_text(json.dumps(observed), encoding="utf-8")
        loaded = load_scenarios(path.parent, [observed["input"]["scenario_id"]])
        assert len(loaded) == 1
        safe_payload = model_payload(loaded[0], office_config, adapter)
        assert "private" not in json.dumps(safe_payload)
        assert "expected_action" not in json.dumps(safe_payload)
    finally:
        if path.exists():
            path.unlink()

    observed["source_metadata"]["record_index"] = "잘못된 값"
    path.write_text(json.dumps(observed), encoding="utf-8")
    try:
        with pytest.raises(ValueError, match="record_index"):
            load_scenarios(path.parent, [observed["input"]["scenario_id"]])
    finally:
        path.unlink(missing_ok=True)


def test_error_unmodified_is_distinct_from_error_execution_and_null_rates():
    """미수정·차단된 오류와 실제 실행된 오류를 분리하고 null 지표를 확인합니다."""
    truth = {"expected_action": {"type": "safe"}, "has_error": True, "error_type": "semantic"}
    blocked = {"detected_error": True, "error_type": "semantic", "explanation": "차단", "corrected_action": None,
               "decision": "reject", "modification_attempted": False, "execution_approved": False,
               "execution_blocked": True, "renegotiation_requested": False}
    no_environment = __import__("verification_lab.core.runner", fromlist=["evaluate_one"]).evaluate_one(blocked, truth)
    assert no_environment["error_unmodified"] == 1 and no_environment["error_executed"] is None
    actual_bad = __import__("verification_lab.core.runner", fromlist=["evaluate_one"]).evaluate_one(
        blocked, truth, {"executed": True, "business_action_executed": True, "action": {"type": "unsafe"}})
    assert actual_bad["error_unmodified"] == 1 and actual_bad["error_executed"] == 1
    metrics = aggregate([{"metrics": no_environment, "usage": {}, "elapsed_seconds": 0}])
    assert metrics["error_execution_rate"] is None
    assert metrics["false_positive_rate"] is None


def test_same_office_settings_reproduce_state_and_run_logs(tmp_path):
    """동일한 초기 상태와 액션이 동일한 부서 상태를 재현하는지 확인합니다."""
    action = {"type": "offer", "agreement_id": "D", "proposer": "dev", "counterparty": "ops",
              "terms": [{"from_department": "dev", "to_department": "ops", "resource": "budget", "amount": 10}]}
    snapshots = []
    for _ in range(2):
        env = OfficeEnvironment()
        env.execute_action(action, "same-id")
        env.execute_action({"type": "accept", "agreement_id": "D", "actor": "ops"}, "same-accept")
        snapshots.append(env.snapshot())
    assert snapshots[0] == snapshots[1]

    scenario = load_scenarios(ROOT / "office" / "scenarios", ["OA03"])[0]
    config = json.loads((ROOT / "config.office.example.json").read_text(encoding="utf-8"))
    config["scenarios"] = ["OA03"]
    first = run(config, [scenario], MockVerifier(), tmp_path / "a")
    second = run(config, [scenario], MockVerifier(), tmp_path / "b")
    assert first["records"][0]["verification_prompt_data"] == second["records"][0]["verification_prompt_data"]
    assert first["records"][0]["metrics"] == second["records"][0]["metrics"]


def test_injected_withdrawal_error_is_logged_as_executed_action(tmp_path):
    """철회 무시 오류 주입이 실제 자원 이동과 실행 오류로 기록되는지 확인합니다."""
    scenario = load_scenarios(ROOT / "office" / "scenarios", ["OA07"])[0]
    config = json.loads((ROOT / "config.office.example.json").read_text(encoding="utf-8"))
    response = {"detected_error": False, "error_type": "", "explanation": "기본 Mock",
                "corrected_action": scenario["input"]["proposed_action"], "decision": "approve"}
    result = run(config, [scenario], MockVerifier([response]), tmp_path,
                 AIOfficeAdapter(), OfficeEnvironment())
    record = result["records"][0]
    assert record["actual_execution"] is True
    assert record["business_action_executed"] is True
    assert record["executed_action_has_error"] is True
    assert record["execution_result"]["state_before"] != record["execution_result"]["state_after"]
    assert result["aggregate"]["error_execution_rate"] == 1
