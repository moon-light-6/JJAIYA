"""다중 모델 실험 관리기를 네트워크 없이 검사합니다."""
import copy
import json
from pathlib import Path

import pytest

from verification_lab.adapters.mock import MockVerifier
from verification_lab.core.runner import aggregate, load_scenarios
from verification_lab.experiments import prepare_plan, run_experiment


ROOT = Path(__file__).parents[1]


def config():
    return json.loads((ROOT / "experiment.example.json").read_text(encoding="utf-8"))


def scenarios(ids=None):
    return load_scenarios(ROOT / "scenarios", ids or ["TC01", "TC03", "TC07", "TC08"])


def test_plan_is_dry_and_hashes_are_stable():
    cfg = config()
    rows = scenarios(cfg["scenario_ids"])
    first = prepare_plan(cfg, rows)
    second = prepare_plan(copy.deepcopy(cfg), rows)
    assert first["condition_key"] == second["condition_key"]
    assert first["prompt_hash"] and first["configuration_hash"]
    assert set(first["input_hashes"]) == set(cfg["scenario_ids"])
    result = run_experiment(cfg, rows, ROOT / "unused", execute=False)
    assert result["status"] == "dry_run" and result["scenario_runs_planned"] == 16
    assert not (ROOT / "unused").exists()


def test_multiple_models_and_repetitions_record_conditions_and_comparison(tmp_path):
    cfg = config()
    rows = scenarios(cfg["scenario_ids"])
    result = run_experiment(cfg, rows, tmp_path, execute=True,
                            verifier_factory=lambda _: MockVerifier())
    assert len(result["model_reports"]) == 2
    for model_report in result["model_reports"]:
        assert len(model_report["records"]) == 8
        assert all(record["input_hash"] and record["prompt_hash"] and record["configuration_hash"] for record in model_report["records"])
    assert len(result["comparison"]) == 2
    assert Path(result["report_path"]).exists() and Path(result["result_path"]).exists()
    assert len(list((tmp_path / "runs").glob("*.jsonl"))) == 2


def test_duplicate_conditions_do_not_overwrite_or_rerun(tmp_path):
    cfg = config()
    rows = scenarios(cfg["scenario_ids"])
    run_experiment(cfg, rows, tmp_path, execute=True, verifier_factory=lambda _: MockVerifier())
    with pytest.raises(ValueError, match="동일한 실험 조건"):
        run_experiment(cfg, rows, tmp_path, execute=True, verifier_factory=lambda _: pytest.fail("중복 호출됨"))


def test_actual_api_requires_config_and_cli_approval(tmp_path):
    cfg = config()
    cfg["models"] = [{"provider": "openai", "model": "user-configured-model"}]
    rows = scenarios(cfg["scenario_ids"])
    with pytest.raises(PermissionError):
        run_experiment(cfg, rows, tmp_path, execute=True, allow_api_calls=True,
                       verifier_factory=lambda _: MockVerifier())
    cfg["api_calls_enabled"] = True
    with pytest.raises(PermissionError):
        run_experiment(cfg, rows, tmp_path, execute=True, allow_api_calls=False,
                       verifier_factory=lambda _: MockVerifier())


def test_unapproved_observed_data_is_rejected():
    cfg = config()
    row = scenarios(["TC01"])[0]
    cfg["scenario_ids"] = ["TC01"]
    row["source_type"] = "observed"
    row["review_status"] = "needs_review"
    with pytest.raises(ValueError, match="needs_review"):
        prepare_plan(cfg, [row])


def test_unknown_usage_and_cost_stay_null():
    row = {"metrics": {"tp": 0, "fp": 0, "fn": 0, "tn": 1, "error_unmodified": 0,
                        "error_occurred": False, "modification_succeeded": False,
                        "actual_execution": None, "error_executed": None,
                        "execution_blocked": False, "error_detected": False, "tp": 0},
           "verification_response": {}, "usage": {"calls": 1, "input_tokens": None,
                       "output_tokens": None, "cost_usd": None}, "elapsed_seconds": 0.2}
    result = aggregate([row])
    assert result["input_tokens"] is None and result["output_tokens"] is None and result["cost_usd"] is None
    assert result["error_detection_rate"] is None and result["error_execution_rate"] is None
    partial = copy.deepcopy(row)
    partial["usage"].update(input_tokens=8, output_tokens=3, cost_usd=0.01)
    result = aggregate([row, partial])
    assert result["input_tokens"] is None and result["cost_usd"] is None
