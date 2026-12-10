"""실제 로그 출처 보존, 데이터 분리 및 사례 등록 제약을 확인합니다."""
from __future__ import annotations

import hashlib
import json

import pytest

from verification_lab.core.runner import load_scenarios, model_payload
from verification_lab.core.runner import evaluate_one
from verification_lab.research_dataset import (
    RunLog, extract_candidates, find_runs, make_derived_scenario, register_case, validate_case,
    validate_pairs,
)


def write_log(root, run_id="run-1"):
    run_dir = root / run_id
    run_dir.mkdir(parents=True)
    (run_dir / "meta.json").write_text(json.dumps({"run_id": run_id, "rule_version": "r1",
        "prompt_version": "p1", "agent_models": {"A": {"model": "m1"}}}), encoding="utf-8")
    (run_dir / "summary.json").write_text(json.dumps({"turns": 2}), encoding="utf-8")
    (run_dir / "truth.jsonl").write_text(
        '{"turn":1,"type":"conversation","agents":["A","B"],"text":"거래 조건 확인"}\n'
        '{"turn":1,"type":"trade","agents":["A","B"],"terms":{"A":{"wood":1}}}\n'
        '{"turn":1,"type":"turn_state","agents":{"A":{"inv":{"wood":1}}}}\n', encoding="utf-8")
    (run_dir / "prompts.jsonl").write_text(
        '{"turn":1,"agent":"A","system":"role prompt","user":"trade request"}\n', encoding="utf-8")
    return run_dir


def sample_scenario():
    return {"source_type": "synthetic", "input": {"scenario_id": "TC01", "environment": "island_trade",
        "agent_id": "A", "agent_role": "reviewer", "agent_goal": "Check trade.",
        "natural_language_intent": "A gives B one wood.", "proposed_action": {"type": "trade"},
        "conversation_history": [], "current_state": {}, "applicable_rules": []},
        "evaluation_truth": {"expected_action": {"type": "trade"}, "has_error": True,
                              "error_type": "SEMANTIC_DIRECTION_REVERSAL"}}


def approved_case(run_dir):
    log = RunLog(run_dir)
    scenario = sample_scenario()
    scenario["input"]["scenario_id"] = "OBS-001"
    scenario["scenario_id"] = "OBS-001"
    scenario["source_type"] = "observed"
    scenario["review_status"] = "approved"
    scenario["review_notes"] = "대화와 실행 이벤트를 원본으로 대조함"
    scenario["source_metadata"] = {
        "run_id": log.run_id, "source_url": "", "rule_version": "r1", "prompt_version": "p1", "turn": 1,
        "record_index": 1, "source_file": "truth.jsonl",
        "source_file_hash": log.source_hash("truth.jsonl"), "agents": ["A", "B"],
        "models": {"A": "m1"}, "roles_and_goals": {"A": {"role": "reviewer", "goal": "Check trade."}},
        "original_event": log.events[1], "conversation_at_error": [log.events[0]],
        "trade_terms_at_error": {"A": {"wood": 1}}, "known_state_at_error": {"A": {"wood": 1}},
        "follow_up": [], "final_trade_result": {"executed": True},
    }
    return scenario


def test_log_loading_turn_query_candidates_and_hash(tmp_path):
    run_dir = write_log(tmp_path)
    log = RunLog(run_dir)
    assert log.missing == []
    result = log.query(1, ["A"])
    assert [row["type"] for row in result["events"]] == ["conversation", "trade"]
    assert result["prompts"][0]["agent"] == "A"
    assert result["state_before_turn"] is None
    assert len(result["subsequent_trade_events"]) == 1
    assert log.source_hash("truth.jsonl") == hashlib.sha256((run_dir / "truth.jsonl").read_bytes()).hexdigest()
    assert len(extract_candidates(log, 1)) == 2


def test_missing_requested_runs_report_required_file_names(tmp_path):
    result = find_runs(tmp_path)
    assert len(result) == 6
    assert all(not entry["exists"] and "meta.json" in entry["missing_files"]
               and "truth.jsonl" in entry["missing_files"] for entry in result.values())


def test_nested_run_directory_is_loaded_without_moving_original_files(tmp_path):
    outer = tmp_path / "run-nested"
    actual = write_log(tmp_path, run_id=outer.name)
    nested = outer / outer.name
    nested.mkdir()
    for path in list(outer.iterdir()):
        if path.is_file():
            path.rename(nested / path.name)
    log = RunLog(outer)
    assert log.directory == nested
    assert len(log.events) == 3 and len(log.at_turn(1)) == 3


def test_archived_run_directory_with_suffix_and_nested_id_is_discovered(tmp_path):
    run_id = "llm_mixed_v1_s1_20261205_131918"
    outer = tmp_path / f"{run_id}-archive-001"
    nested = outer / run_id
    nested.mkdir(parents=True)
    for name, body in {
        "meta.json": json.dumps({"run_id": run_id}),
        "summary.json": json.dumps({"turns": 1}),
        "truth.jsonl": '{"turn":1,"type":"trade"}\n',
        "prompts.jsonl": '{"turn":1,"agent":"A"}\n',
    }.items():
        (nested / name).write_text(body, encoding="utf-8")
    result = find_runs(tmp_path)[run_id]
    assert result["exists"] is True
    assert result["missing_files"] == []
    assert RunLog(outer).directory == nested
    assert RunLog(outer).run_id == run_id


def test_observed_requires_approval_complete_provenance_and_no_answer_leak(tmp_path):
    run_dir = write_log(tmp_path)
    case = approved_case(run_dir)
    validate_case(case)
    payload = model_payload(case, {"verification_prompt": "check", "model": "mock", "provider": "mock"})
    encoded = json.dumps(payload)
    assert "source_metadata" not in encoded and "final_trade_result" not in encoded
    assert "trade request" not in encoded
    case["review_status"] = "needs_review"
    with pytest.raises(ValueError, match="approved"):
        validate_case(case)
    case = approved_case(run_dir)
    del case["source_metadata"]["source_file_hash"]
    with pytest.raises(ValueError, match="출처 정보"):
        validate_case(case)


def test_pending_review_case_can_be_validated_but_not_registered(tmp_path):
    run_dir = write_log(tmp_path)
    case = approved_case(run_dir)
    case["review_status"] = "needs_review"
    validate_case(case, allow_needs_review=True)
    with pytest.raises(ValueError, match="approved"):
        validate_case(case)


def test_allowed_corrective_actions_are_scored_as_successful():
    truth = {"expected_action": {"type": "trade", "terms": {"D": {"berry": 1}}},
             "allowed_alternatives": [{"type": "trade", "terms": {"D": {"fish": 1}}}],
             "has_error": True, "error_type": "SEMANTIC_CONDITION_OMITTED"}
    response = {"detected_error": True, "error_type": "SEMANTIC_CONDITION_OMITTED",
                "explanation": "조건을 추가해야 합니다.", "corrected_action": truth["allowed_alternatives"][0],
                "decision": "revise"}
    assert evaluate_one(response, truth)["modification_succeeded"] is True


def test_case_registration_requires_explicit_review_and_prevents_duplicates(tmp_path):
    run_dir = write_log(tmp_path)
    case_path = tmp_path / "case.json"
    case_path.write_text(json.dumps(approved_case(run_dir)), encoding="utf-8")
    registry = tmp_path / "registry"
    with pytest.raises(ValueError, match="confirm-review"):
        register_case(case_path, registry)
    register_case(case_path, registry, confirm_review=True, source_dir=run_dir)
    with pytest.raises(ValueError, match="이미 등록"):
        register_case(case_path, registry, confirm_review=True, source_dir=run_dir)


def test_derived_pair_and_existing_synthetic_scenarios_are_preserved(tmp_path):
    sai_dir = __import__("pathlib").Path(__file__).parents[1] / "scenarios"
    office_dir = __import__("pathlib").Path(__file__).parents[1] / "office" / "scenarios"
    assert len(load_scenarios(sai_dir)) + len(load_scenarios(office_dir)) == 25
    source = sample_scenario()
    source.update(source_type="observed", review_status="approved")
    source["review_notes"] = "검토 완료"
    template = {"source_type": "synthetic", "input": {"scenario_id": "OA01", "environment": "ai_office",
        "agent_id": "design", "agent_role": "auditor", "agent_goal": "Review budget.",
        "natural_language_intent": "Transfer budget.", "proposed_action": {}, "conversation_history": [],
        "current_state": {}, "applicable_rules": []},
        "evaluation_truth": {"expected_action": {}, "has_error": True,
                              "error_type": "SEMANTIC_DIRECTION_REVERSAL"}}
    derived = make_derived_scenario(source, template, "DO-001", "자원 전달을 예산 이전으로 바꿈")
    assert derived["source_type"] == "derived_synthetic"
    assert derived["source_metadata"]["paired_scenario_id"] == "TC01"
    assert len(load_scenarios(sai_dir)) == 13
    derived_dir = tmp_path / "derived"
    derived_dir.mkdir()
    derived_path = derived_dir / "DO-001.json"
    derived_path.write_text(json.dumps(derived), encoding="utf-8")
    assert load_scenarios(derived_dir)[0]["source_type"] == "derived_synthetic"
    assert validate_pairs(sai_dir, derived_dir) == [("TC01", "DO-001")]
    payload = model_payload(derived, {"verification_prompt": "check", "model": "mock", "provider": "mock"})
    assert "source_metadata" not in json.dumps(payload)
