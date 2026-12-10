"""동일 시나리오를 Provider·모델별로 안전하게 비교합니다."""
from __future__ import annotations

import argparse
import hashlib
import json
import uuid
from pathlib import Path
from typing import Callable

from .adapters.llm import ProviderAdapter
from .adapters.mock import MockVerifier
from .adapters.office import AIOfficeAdapter
from .adapters.sai_world import SAIWorldAdapter
from .core.runner import _assert_public_data, model_payload, run


def canonical_hash(value) -> str:
    """UTF-8 정규 JSON 바이트의 SHA-256을 계산합니다."""
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def validate_experiment(config: dict) -> None:
    """비교 실험의 조건과 모델 목록을 검사합니다."""
    required = {"experiment_id", "models", "scenario_ids", "prompt_version", "rule_version",
                "evaluation_version", "repeat_count", "max_output_tokens", "temperature", "timeout",
                "retry_count", "max_calls", "max_concurrency", "verification_prompt"}
    missing = required - config.keys()
    if missing:
        raise ValueError(f"실험 설정 필수 항목이 없습니다: {sorted(missing)}")
    if not isinstance(config["experiment_id"], str) or not config["experiment_id"].strip():
        raise ValueError("experiment_id는 비어 있지 않은 문자열이어야 합니다.")
    if not isinstance(config["models"], list) or not config["models"]:
        raise ValueError("models에는 한 개 이상의 Provider·모델 항목이 필요합니다.")
    if not isinstance(config["scenario_ids"], list) or not config["scenario_ids"]:
        raise ValueError("scenario_ids에는 비교할 시나리오 ID가 필요합니다.")
    if len(set(config["scenario_ids"])) != len(config["scenario_ids"]):
        raise ValueError("scenario_ids에 중복 항목이 있습니다.")
    for key in ("repeat_count", "max_output_tokens", "max_calls", "retry_count", "max_concurrency"):
        if isinstance(config[key], bool) or not isinstance(config[key], int):
            raise ValueError(f"{key}는 정수여야 합니다.")
    if config["repeat_count"] < 1 or config["max_output_tokens"] < 1 or config["max_calls"] < 1:
        raise ValueError("반복 횟수, 출력 토큰 상한, 최대 호출 횟수는 1 이상이어야 합니다.")
    if config["retry_count"] < 0 or config["retry_count"] > 5 or config["timeout"] <= 0:
        raise ValueError("재시도는 0~5회, timeout은 0보다 커야 합니다.")
    if config["max_concurrency"] < 1:
        raise ValueError("max_concurrency는 1 이상이어야 합니다.")
    if config["max_output_tokens"] > int(config.get("hard_max_output_tokens", 8192)):
        raise ValueError("max_output_tokens가 실험의 hard_max_output_tokens 상한을 넘었습니다.")
    if isinstance(config["timeout"], bool) or not isinstance(config["timeout"], (int, float)) or config["timeout"] <= 0:
        raise ValueError("timeout은 0보다 큰 숫자여야 합니다.")
    if isinstance(config["temperature"], bool) or not isinstance(config["temperature"], (int, float)):
        raise ValueError("temperature는 숫자여야 합니다.")
    for key in ("prompt_version", "rule_version", "evaluation_version"):
        if not isinstance(config[key], str) or not config[key].strip():
            raise ValueError(f"{key}는 비어 있지 않은 문자열이어야 합니다.")
    seen = set()
    for item in config["models"]:
        if not isinstance(item, dict) or set(item) - {"provider", "model", "api_key_env", "verified_pricing"}:
            raise ValueError("모델별 조건 변경은 허용되지 않습니다. Provider·모델·인증 변수·검증 가격만 지정할 수 있습니다.")
        provider, model = item.get("provider"), item.get("model")
        if provider not in {"mock", "openai", "anthropic", "gemini", "xai"}:
            raise ValueError(f"지원하지 않는 Provider입니다: {provider}")
        if not isinstance(model, str) or not model:
            raise ValueError("모든 모델 항목에 사용자가 지정한 model 값이 필요합니다.")
        if (provider, model) in seen:
            raise ValueError("같은 Provider·모델이 실험 목록에 중복되었습니다.")
        seen.add((provider, model))


def prepare_plan(config: dict, scenarios: list[dict], adapter=None) -> dict:
    """모델 공개 입력, 프롬프트 및 고정 실험 조건의 해시를 계산합니다."""
    validate_experiment(config)
    by_id = {scenario["input"]["scenario_id"]: scenario for scenario in scenarios}
    absent = set(config["scenario_ids"]) - by_id.keys()
    if absent:
        raise ValueError(f"선택한 시나리오를 찾을 수 없습니다: {sorted(absent)}")
    selected = [by_id[scenario_id] for scenario_id in config["scenario_ids"]]
    for scenario in selected:
        _assert_public_data(scenario["input"])
        if scenario.get("source_type") == "observed" and scenario.get("review_status") != "approved":
            raise ValueError("needs_review observed 초안은 비교 평가 데이터로 사용할 수 없습니다.")
    prompt_data = {"system_prompt": config.get("system_prompt", ""),
                   "verification_prompt": config["verification_prompt"],
                   "role_prompts": config.get("role_prompts", {})}
    input_hashes = {}
    for scenario in selected:
        base_payload = model_payload(scenario, {**config, "model": "plan", "provider": "plan"}, adapter)
        input_hashes[scenario["input"]["scenario_id"]] = canonical_hash({
            "input": base_payload["input"], "environment_rule_check": base_payload["environment_rule_check"]})
    stable_config = {key: value for key, value in config.items()
                     if key not in {"output_dir", "api_calls_enabled", "mock_responses"}}
    prompt_hash = canonical_hash(prompt_data)
    config_hash = canonical_hash(stable_config)
    condition_key = canonical_hash({"experiment_id": config["experiment_id"],
                                    "config_hash": config_hash, "input_hashes": input_hashes,
                                    "prompt_hash": prompt_hash})
    return {"experiment_id": config["experiment_id"], "condition_key": condition_key,
            "configuration_hash": config_hash, "prompt_hash": prompt_hash,
            "input_hashes": input_hashes, "scenario_ids": list(config["scenario_ids"]),
            "source_types": {item["input"]["scenario_id"]: item.get("source_type", "synthetic") for item in selected},
            "models": config["models"], "repeat_count": config["repeat_count"],
            "prompt_version": config["prompt_version"], "rule_version": config["rule_version"],
            "evaluation_version": config["evaluation_version"], "dry_run": True}


def _factory_for(model_config: dict, config: dict, verifier_factory: Callable | None):
    merged = {**config, **model_config, "model": model_config["model"],
              "provider": model_config["provider"], "retry_attempts": config["retry_count"],
              "max_output_tokens": config["max_output_tokens"], "max_calls": config["max_calls"],
              "timeout": config["timeout"], "temperature": config["temperature"],
              "api_calls_enabled": config.get("api_calls_enabled") is True}
    if verifier_factory:
        return verifier_factory(merged)
    if merged["provider"] == "mock":
        return MockVerifier(config.get("mock_responses"))
    return ProviderAdapter(merged)


def run_experiment(config: dict, scenarios: list[dict], output_dir: Path, *,
                   execute: bool = False, allow_api_calls: bool = False,
                   verifier_factory: Callable | None = None, adapter=None) -> dict:
    """기본은 dry-run이며, 실제 실행은 설정과 호출 옵션이 모두 있어야 허용합니다."""
    plan = prepare_plan(config, scenarios, adapter)
    if not execute:
        return {"plan": plan, "status": "dry_run", "models_planned": len(config["models"]),
                "scenario_runs_planned": len(config["models"]) * len(config["scenario_ids"]) * config["repeat_count"]}
    requires_api = any(item["provider"] != "mock" for item in config["models"])
    if requires_api and (config.get("api_calls_enabled") is not True or not allow_api_calls):
        raise PermissionError("실제 Provider는 설정 api_calls_enabled=true와 --execute --allow-api-calls가 모두 필요합니다.")
    output_dir.mkdir(parents=True, exist_ok=True)
    key_dir = output_dir / ".experiment_keys"
    key_dir.mkdir(exist_ok=True)
    key_path = key_dir / f"{plan['condition_key']}.json"
    try:
        with key_path.open("x", encoding="utf-8") as stream:
            json.dump({"experiment_id": plan["experiment_id"], "status": "reserved"}, stream, ensure_ascii=False)
    except FileExistsError as exc:
        raise ValueError("동일한 실험 조건의 실행 기록이 이미 있습니다. 결과 덮어쓰기를 막기 위해 중단합니다.") from exc

    selected = [next(row for row in scenarios if row["input"]["scenario_id"] == scenario_id)
                for scenario_id in config["scenario_ids"]]
    model_reports = []
    try:
        for model_config in config["models"]:
            run_config = {**config, **model_config, "provider": model_config["provider"],
                          "model": model_config["model"], "repetitions": config["repeat_count"],
                          "retry_attempts": config["retry_count"], "verification_enabled": True,
                          "execution_enabled": False, "verification_method": model_config["provider"]}
            model_output = output_dir / "runs"
            verifier = _factory_for(model_config, config, verifier_factory)
            result = run(run_config, selected, verifier, model_output, adapter=adapter)
            prompt_hash = plan["prompt_hash"]
            records = []
            for item in result["records"]:
                sid = item["scenario_id"]
                records.append({"experiment_id": config["experiment_id"], "run_id": result["run_id"],
                                "provider": model_config["provider"], "model": model_config["model"],
                                "scenario_id": sid, "repeat": item["repeat"],
                                "condition_key": plan["condition_key"],
                                "configuration_hash": plan["configuration_hash"],
                                "input_hash": plan["input_hashes"][sid], "prompt_hash": prompt_hash,
                                "prompt_version": config["prompt_version"], "rule_version": config["rule_version"],
                                "evaluation_version": config["evaluation_version"],
                                "source_type": item["source_type"], "source_metadata": item["source_metadata"],
                                "verification_response": item["verification_response"], "metrics": item["metrics"],
                                "deterministic_rule_result": item["deterministic_rule_result"],
                                "provider_result": item["provider_result"], "usage": item["usage"],
                                "elapsed_seconds": item["elapsed_seconds"]})
            model_reports.append({"provider": model_config["provider"], "model": model_config["model"],
                              "conditions": {"max_output_tokens": config["max_output_tokens"],
                                             "temperature": config["temperature"], "timeout": config["timeout"],
                                             "retry_count": config["retry_count"], "max_calls": config["max_calls"],
                                             "max_concurrency": config["max_concurrency"], "repeat_count": config["repeat_count"],
                                             "prompt_version": config["prompt_version"], "rule_version": config["rule_version"],
                                             "evaluation_version": config["evaluation_version"],
                                             "structured_response_requested": bool(config.get("response_schema")),
                                             "structured_response_model_support": "모델별 실제 지원 여부는 호출 결과로 확인 필요"},
                                  "run_id": result["run_id"], "run_log": result["log_path"],
                                  "aggregate": result["aggregate"], "records": records})

        report_id = str(uuid.uuid4())
        report_path = output_dir / f"{config['experiment_id']}-{report_id}.json"
        result_path = output_dir / f"{config['experiment_id']}-{report_id}.jsonl"
        report = {"experiment_run_id": report_id, "status": "complete", "plan": {**plan, "dry_run": False},
                  "started_models": len(model_reports), "model_reports": [
                      {key: value for key, value in item.items() if key != "records"} for item in model_reports],
                  "comparison": compare_models(model_reports)}
        with report_path.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
        with result_path.open("x", encoding="utf-8") as stream:
            for model_report in model_reports:
                for record in model_report["records"]:
                    stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        key_path.write_text(json.dumps({"experiment_id": config["experiment_id"], "status": "complete",
                                        "report": report_path.name}, ensure_ascii=False), encoding="utf-8")
        return {**report, "model_reports": model_reports,
                "report_path": str(report_path), "result_path": str(result_path)}
    except Exception:
        key_path.write_text(json.dumps({"experiment_id": config["experiment_id"], "status": "failed_or_interrupted",
                                        "note": "예약 기록을 유지하여 같은 조건의 재호출을 막았습니다."}, ensure_ascii=False),
                            encoding="utf-8")
        raise


def compare_models(model_reports: list[dict]) -> dict:
    """Provider와 모델별 기존 지표, 호출·토큰·비용·시간을 비교합니다."""
    comparison = {}
    for item in model_reports:
        grouped = {}
        for record in item["records"]:
            grouped.setdefault(record["scenario_id"], []).append(record)
        scenario_results = {}
        for scenario_id, records in grouped.items():
            metric_rows = [record["metrics"] for record in records]
            scenario_results[scenario_id] = {
                "repeat_count": len(records),
                "error_detected": sum(bool(row["error_detected"]) for row in metric_rows),
                "valid_corrections": sum(bool(row["modification_succeeded"]) for row in metric_rows),
                "false_positives": sum(bool(row["fp"]) for row in metric_rows),
                "misses": sum(bool(row["fn"]) for row in metric_rows),
                "blocked": sum(bool(row["execution_blocked"]) for row in metric_rows),
                "run_ids": sorted({record["run_id"] for record in records})}
        rule_checks = [record.get("deterministic_rule_result") for record in item["records"]]
        reported_count = sum(len(value) for value in rule_checks if isinstance(value, list))
        comparison[f"{item['provider']}:{item['model']}"] = {
            "conditions": item["conditions"], "aggregate": item["aggregate"],
            "scenario_results": scenario_results,
            "python_guard": {"status": "rules_reported_not_scored" if reported_count else "not_available",
                             "reported_rule_count": reported_count,
                             "performance_metrics": None}}
    return comparison


def main() -> None:
    """실험 설정을 dry-run으로 확인하거나 이중 허용 조건으로 실행합니다."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True, help="실험 설정 JSON 파일 경로")
    parser.add_argument("--execute", action="store_true", help="실험 실행을 요청합니다. 기본은 dry-run입니다.")
    parser.add_argument("--allow-api-calls", action="store_true", help="실제 API 호출을 명시적으로 허용합니다.")
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    root = args.config.resolve().parent
    from .core.runner import load_scenarios
    scenarios = load_scenarios(root / config.get("scenario_dir", "scenarios"), config["scenario_ids"])
    output = root / config.get("output_dir", "experiment_results")
    environment = config.get("environment", "sai_world")
    if environment == "sai_world":
        adapter = SAIWorldAdapter()
    elif environment == "ai_office":
        state_path = root / config.get("environment_state_file", "office/config.example.json")
        office_state = json.loads(state_path.read_text(encoding="utf-8"))
        adapter = AIOfficeAdapter(office_state)
    else:
        raise SystemExit("environment는 sai_world 또는 ai_office여야 합니다.")
    try:
        result = run_experiment(config, scenarios, output, execute=args.execute,
                                allow_api_calls=args.allow_api_calls, adapter=adapter)
    except (ValueError, PermissionError, FileNotFoundError) as exc:
        raise SystemExit(str(exc)) from exc
    printable = {key: value for key, value in result.items() if key not in {"model_reports"}}
    print(json.dumps(printable, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
