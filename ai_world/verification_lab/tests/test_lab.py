import json
from pathlib import Path

import pytest

from verification_lab.adapters.mock import MockVerifier
from verification_lab.core.runner import aggregate, load_scenarios, model_payload, run
from verification_lab.core.schema import validate_input, validate_output


ROOT = Path(__file__).parents[1]


def test_schema_validation_and_scenario_loading():
    """공통 스키마 검사와 13개 SAI World 시나리오 로딩을 확인합니다."""
    scenarios = load_scenarios(ROOT / "scenarios")
    assert len(scenarios) == 13
    validate_input(scenarios[0]["input"])
    validate_output({"detected_error": False, "error_type": "", "explanation": "ok",
                     "corrected_action": {}, "decision": "approve"})
    with pytest.raises(ValueError):
        validate_output({"detected_error": False})


def test_config_changes_and_truth_is_not_in_model_payload(tmp_path):
    """설정 변경, 정답 비노출, 반복 실행 및 JSONL 생성을 확인합니다."""
    scenario = load_scenarios(ROOT / "scenarios", ["TC01"])[0]
    config = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
    config.update(repetitions=2, model="test-model", verification_prompt="custom prompt")
    payload = model_payload(scenario, config)
    assert payload["model"] == "test-model"
    assert payload["verification_prompt"] == "custom prompt"
    assert "evaluation_truth" not in json.dumps(payload)
    verifier = MockVerifier()
    result = run(config, [scenario], verifier, tmp_path)
    assert len(result["records"]) == 2
    assert len(verifier.seen) == 2
    assert "evaluation_truth" not in json.dumps(verifier.seen)
    assert len(Path(result["log_path"]).read_text(encoding="utf-8").splitlines()) == 2


def test_evaluation_metrics():
    """탐지·수정 지표와 토큰 및 호출 집계를 확인합니다."""
    from verification_lab.core.runner import evaluate_one
    truth_error = {"expected_action": {"x": 1}, "has_error": True, "error_type": "x"}
    good = {"detected_error": True, "error_type": "x", "explanation": "x",
            "corrected_action": {"x": 1}, "decision": "revise"}
    score = evaluate_one(good, truth_error)
    assert (score["tp"], score["modification_succeeded"], score["error_executed"]) == (1, True, None)
    records = [{"metrics": score, "usage": {"calls": 1, "input_tokens": 10, "output_tokens": 5, "cost_usd": 0},
                "elapsed_seconds": 0.2}]
    totals = aggregate(records)
    assert totals["error_detection_rate"] == 1
    assert totals["error_correction_rate"] == 1
    assert totals["error_execution_rate"] is None
    assert totals["llm_calls"] == 1 and totals["input_tokens"] == 10
