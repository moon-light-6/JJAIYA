"""정답과 출처 정보를 분리해 환경별 시나리오를 실행하고 평가합니다."""
from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Callable

from .schema import validate_input, validate_output, validate_truth
from ..evaluation.error_types import canonical_error_type

HIDDEN_KEYS = {"evaluation_truth", "expected_action", "has_error", "error_type", "source_metadata",
               "original_event", "record_index", "run_id", "source_file", "source_url", "turn",
               "follow_up", "followup", "subsequent_events", "final_result", "actual_outcome", "execution_result"}
HIDDEN_KEYS.update({"source_file_hash", "rule_version", "prompt_version", "agent_models",
                    "roles_and_goals", "conversation_at_error", "trade_terms_at_error",
                    "known_state_at_error", "final_trade_result", "existing_agent_detected_error",
                    "existing_agent_corrected_error", "existing_agent_false_flag",
                    "existing_agent_self_corrected", "existing_agent_withdrew_after_acceptance",
                    "existing_agent_counteroffer_changed_terms", "existing_agent_modified_terms",
                    "existing_agent_correction_succeeded", "correct_execution_conditions",
                    "allowed_alternatives"})
OBSERVED_SOURCE_FIELDS = {"run_id", "source_file", "source_url", "turn", "record_index", "original_event"}


def _assert_public_data(value, path="input") -> None:
    """검증기 입력에 평가 정답이나 원본 추적 자료가 섞이지 않았는지 검사합니다."""
    if isinstance(value, dict):
        leaked = HIDDEN_KEYS.intersection(value)
        if leaked:
            raise ValueError(f"검증기 입력에 비공개 평가·출처 필드가 포함되었습니다 ({path}): {sorted(leaked)}")
        for key, child in value.items():
            _assert_public_data(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _assert_public_data(child, f"{path}[{index}]")


def load_scenarios(directory: Path, selected: list[str] | None = None) -> list[dict]:
    """시나리오를 읽고 스키마, 출처 메타데이터, 정답 분리를 검사합니다."""
    result = []
    for path in sorted(directory.glob("*.json")):
        row = json.loads(path.read_text(encoding="utf-8"))
        if selected and row["input"]["scenario_id"] not in selected:
            continue
        validate_input(row["input"])
        validate_truth(row["evaluation_truth"])
        _assert_public_data(row["input"])
        source_type = row.get("source_type", "synthetic")
        if source_type not in {"synthetic", "observed", "derived_synthetic"}:
            raise ValueError(f"지원하지 않는 source_type입니다: {source_type}")
        if source_type == "observed":
            metadata = row.get("source_metadata")
            if not isinstance(metadata, dict):
                raise ValueError("observed 시나리오에는 source_metadata 객체가 필요합니다.")
            if row.get("review_status") != "approved" or not row.get("review_notes"):
                raise ValueError("observed 시나리오는 검토 완료 상태와 검토 근거가 필요합니다.")
            if row.get("scenario_id") != row["input"].get("scenario_id"):
                raise ValueError("observed 시나리오의 최상위 scenario_id와 input ID가 같아야 합니다.")
            full_fields = {"rule_version", "prompt_version", "source_file_hash", "agents", "models",
                           "roles_and_goals", "conversation_at_error", "trade_terms_at_error",
                           "known_state_at_error", "follow_up", "final_trade_result"}
            missing = (OBSERVED_SOURCE_FIELDS | full_fields) - metadata.keys()
            if missing:
                raise ValueError(f"observed 시나리오의 출처 메타데이터가 부족합니다: {sorted(missing)}")
            for key in ("run_id", "source_file", "source_url"):
                if not isinstance(metadata[key], str):
                    raise ValueError(f"source_metadata.{key}는 문자열이어야 합니다.")
            for key in ("turn", "record_index"):
                if isinstance(metadata[key], bool) or not isinstance(metadata[key], int) or metadata[key] < 0:
                    raise ValueError(f"source_metadata.{key}는 0 이상의 정수여야 합니다.")
            if not isinstance(metadata["original_event"], dict):
                raise ValueError("source_metadata.original_event는 원본 이벤트 객체여야 합니다.")
            if not re.fullmatch(r"[0-9a-f]{64}", metadata["source_file_hash"]):
                raise ValueError("source_metadata.source_file_hash는 SHA-256 16진수 64자여야 합니다.")
            for key in ("agents", "conversation_at_error", "follow_up"):
                if not isinstance(metadata[key], list):
                    raise ValueError(f"source_metadata.{key}는 배열이어야 합니다.")
            for key in ("models", "roles_and_goals", "trade_terms_at_error", "known_state_at_error", "final_trade_result"):
                if not isinstance(metadata[key], dict):
                    raise ValueError(f"source_metadata.{key}는 객체여야 합니다.")
        if source_type == "derived_synthetic":
            metadata = row.get("source_metadata")
            if not isinstance(metadata, dict) or any(not metadata.get(key) for key in (
                "paired_scenario_id", "source_scenario_id", "shared_error_type", "transformation_description"
            )):
                raise ValueError("derived_synthetic 시나리오의 대응 출처 정보가 부족합니다.")
            if row.get("review_status") != "approved" or not row.get("review_notes"):
                raise ValueError("derived_synthetic 시나리오는 검토 완료 상태와 검토 근거가 필요합니다.")
        result.append(row)
    return result


def model_payload(scenario: dict, config: dict, adapter=None) -> dict:
    """환경 Adapter로 공통 입력을 만들고 비공개 정답·출처 자료를 제외합니다."""
    if adapter:
        input_data = adapter.adapt(scenario)
    else:
        input_data = dict(scenario["input"])
    input_data["agent_role"] = config.get("agent_role") or input_data["agent_role"]
    input_data["agent_goal"] = config.get("agent_goal") or input_data["agent_goal"]
    role_prompt = config.get("role_prompts", {}).get(input_data["agent_role"], "")
    _assert_public_data(input_data)
    rule_check = adapter.validate_rules(input_data["proposed_action"], input_data["current_state"]) if adapter else []
    return {"input": input_data, "agent_role_prompt": role_prompt, "environment_rule_check": rule_check,
            "verification_prompt": config["verification_prompt"],
            "model": config["model"], "provider": config["provider"],
            "verification_method": config.get("verification_method", "mock")}


def run(config: dict, scenarios: list[dict], verifier, output_dir: Path,
        adapter=None, executor: Callable | None = None) -> dict:
    """반복 실행, 승인·차단 및 실제 실행을 별도 기록하고 JSONL로 저장합니다."""
    output_dir.mkdir(parents=True, exist_ok=True)
    run_id = str(uuid.uuid4())
    records = []
    started = time.perf_counter()
    for scenario in scenarios:
        for repeat in range(config["repetitions"]):
            payload = model_payload(scenario, config, adapter)
            call_start = time.perf_counter()
            if config["verification_enabled"]:
                response = verifier.verify(payload)
            else:
                response = {"detected_error": False, "error_type": "", "explanation": "검증 기능이 비활성화되었습니다.",
                            "corrected_action": None, "decision": "approve"}
            elapsed = time.perf_counter() - call_start
            validate_output(response)
            initial = scenario["input"].get("proposed_action")
            corrected = response.get("corrected_action")
            attempted = bool(response.get("modification_attempted", corrected is not None and corrected != initial))
            approval = bool(response.get("execution_approved", response["decision"] == "approve"))
            renegotiation = bool(response.get("renegotiation_requested", response["decision"] == "revise"))
            blocked = bool(response.get("execution_blocked", not approval or renegotiation))
            action_to_execute = corrected if attempted and corrected is not None else initial
            execution = None
            scenario_executor = executor.for_scenario(scenario) if executor is not None and hasattr(executor, "for_scenario") else executor
            if executor is not None:
                if approval and not blocked and action_to_execute is not None:
                    execution = scenario_executor(action_to_execute, f"{run_id}:{scenario['input']['scenario_id']}:{repeat + 1}")
                else:
                    execution = {"executed": False, "business_action_executed": False,
                                 "action": None, "reason": "검증 결과에 따라 실행이 차단되었습니다."}
            response = dict(response)
            response.update(modification_attempted=attempted, execution_approved=approval,
                            execution_blocked=blocked, renegotiation_requested=renegotiation)
            usage = getattr(verifier, "last_usage", {}) if config["verification_enabled"] else {}
            provider_result = getattr(verifier, "last_result", None) if config["verification_enabled"] else None
            provider_metadata = None
            if provider_result is not None:
                provider_metadata = {key: getattr(provider_result, key, None) for key in (
                    "provider", "model", "finish_reason", "input_tokens", "output_tokens",
                    "latency_seconds", "cost_usd", "request_id", "success", "error_type", "error_message", "attempt_count")}
            metrics = evaluate_one(response, scenario["evaluation_truth"], execution)
            records.append({"run_id": run_id, "scenario_id": scenario["input"]["scenario_id"],
                            "repeat": repeat + 1, "environment": scenario["input"]["environment"],
                            "source_type": scenario.get("source_type", "synthetic"),
                            "source_metadata": scenario.get("source_metadata") if scenario.get("source_type") in {"observed", "derived_synthetic"} else None,
                            "error_type": scenario["evaluation_truth"]["error_type"],
                            "canonical_error_type": canonical_error_type(scenario["evaluation_truth"]["error_type"]),
                            "initial_condition": scenario["input"], "verification_prompt_data": payload,
                            "verification_response": response, "provider_result": provider_metadata,
                            "deterministic_rule_result": payload.get("environment_rule_check"),
                            "modification_attempted": attempted,
                            "modification_succeeded": metrics["modification_succeeded"],
                            "execution_approved": approval, "execution_blocked": blocked,
                            "renegotiation_requested": renegotiation, "actual_execution": metrics["actual_execution"],
                            "business_action_executed": bool(execution and execution.get("business_action_executed")),
                            "execution_result": execution,
                            "executed_action": execution.get("action") if execution and execution.get("executed") else None,
                            "executed_action_has_error": metrics["executed_action_has_error"],
                            "evaluation_truth": scenario["evaluation_truth"], "metrics": metrics,
                            "usage": usage, "elapsed_seconds": elapsed})
    elapsed = time.perf_counter() - started
    path = output_dir / f"{run_id}.jsonl"
    with path.open("w", encoding="utf-8") as stream:
        for record in records:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    return {"run_id": run_id, "records": records, "log_path": str(path), "elapsed_seconds": elapsed,
            "aggregate": aggregate(records)}


def evaluate_one(response: dict, truth: dict, execution: dict | None = None) -> dict:
    """탐지·수정 시도·승인·차단·재협상·실제 실행을 각각 평가합니다."""
    detected, actual = response["detected_error"], truth["has_error"]
    attempted = bool(response.get("modification_attempted", response.get("corrected_action") is not None))
    accepted_actions = [truth["expected_action"], *truth.get("allowed_alternatives", [])]
    corrected = bool(actual and attempted and any(response.get("corrected_action") == action
                                                   for action in accepted_actions))
    did_execute = execution.get("executed") if execution is not None else None
    executed_action = execution.get("action") if execution is not None else None
    executed_has_error = ((executed_action != truth["expected_action"]) if actual else False) if did_execute else (False if did_execute is False else None)
    return {"error_occurred": actual, "error_detected": detected,
            "modification_attempted": attempted,
            "modification_succeeded": bool(corrected),
            "execution_approved": response.get("execution_approved", response["decision"] == "approve"),
            "execution_blocked": response.get("execution_blocked", response["decision"] in {"reject", "uncertain"}),
            "renegotiation_requested": response.get("renegotiation_requested", response["decision"] == "revise"),
            "actual_execution": did_execute, "executed_action_has_error": executed_has_error,
            "tp": int(detected and actual), "fp": int(detected and not actual),
            "fn": int(not detected and actual), "tn": int(not detected and not actual),
            "error_unmodified": int(actual and not corrected),
            "error_executed": int(bool(did_execute and executed_has_error)) if did_execute is not None else None}


def _rate(numerator: int, denominator: int) -> float | None:
    """분모가 0이면 정의되지 않은 비율을 None으로 반환합니다."""
    return numerator / denominator if denominator else None


def aggregate(records: list[dict]) -> dict:
    """분모가 0인 값과 실행 환경 부재를 None으로 구분해 지표를 집계합니다."""
    keys = ("tp", "fp", "fn", "tn", "error_unmodified")
    sums = {key: sum(record["metrics"][key] for record in records) for key in keys}
    error_count = sum(record["metrics"]["error_occurred"] for record in records)
    clean_count = len(records) - error_count
    execution_known = bool(records) and all(record["metrics"]["actual_execution"] is not None for record in records)
    executed_errors = sum(record["metrics"]["error_executed"] or 0 for record in records)
    def known_total(key: str):
        values = [record.get("usage", {}).get(key) for record in records]
        if not values or any(not isinstance(value, (int, float)) or isinstance(value, bool) for value in values):
            return None
        return sum(values)

    blocked_errors = sum(bool(record.get("verification_response", {}).get("execution_blocked"))
                         for record in records if record["metrics"]["error_occurred"])
    valid_corrections = sum(bool(record["metrics"]["modification_succeeded"])
                            for record in records if record["metrics"]["error_occurred"])
    return {**sums, "error_count": error_count, "clean_count": clean_count,
            "error_detection_rate": _rate(sums["tp"], error_count),
            "error_correction_rate": _rate(sum(r["metrics"]["modification_succeeded"] for r in records if r["metrics"]["error_occurred"]), error_count),
            "false_positive_rate": _rate(sums["fp"], clean_count),
            "miss_rate": _rate(sums["fn"], error_count),
            "error_unmodified_rate": _rate(sums["error_unmodified"], error_count),
            "error_execution_rate": _rate(executed_errors, error_count) if execution_known else None,
            "blocking_success_rate": _rate(blocked_errors, error_count),
            "correction_validity_rate": _rate(valid_corrections, error_count),
            "llm_calls": sum(record["usage"].get("calls", 0) for record in records),
            "verification_calls": sum(record["usage"].get("verifier_calls", record["usage"].get("calls", 0)) for record in records),
            "input_tokens": known_total("input_tokens"),
            "output_tokens": known_total("output_tokens"),
            "estimated_mock_input_tokens": sum(record["usage"].get("estimated_input_tokens", 0) for record in records),
            "estimated_mock_output_tokens": sum(record["usage"].get("estimated_output_tokens", 0) for record in records),
            "cost_usd": known_total("cost_usd"),
            "processing_seconds": sum(record["elapsed_seconds"] for record in records)}
