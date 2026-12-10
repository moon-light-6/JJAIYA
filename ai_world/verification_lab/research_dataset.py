"""실험 로그를 읽기 전용으로 조회하고 검토가 끝난 사례를 관리합니다."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from .core.runner import _assert_public_data, load_scenarios, model_payload
from .core.schema import validate_input, validate_truth
from .evaluation.error_types import canonical_error_type

RUN_IDS = (
    "llm_mixed_v1_s1_20261205_131918",
    "llm_mixed_v1_s1_20261205_152654",
    "llm_mixed_v1_s2_20261205_173202",
    "llm_mixed_v1_s2_20261205_194256",
    "llm_mixed_v1_s1205_20261205_212456",
    "llm_mixed_v1_s1205_20261205_225303",
)
REQUIRED_LOGS = ("meta.json", "truth.jsonl", "summary.json", "prompts.jsonl")
CASE_FIELDS = {
    "scenario_id", "source_type", "source_metadata", "input", "evaluation_truth",
    "review_status", "review_notes",
}
OBSERVED_METADATA_FIELDS = {
    "run_id", "source_url", "rule_version", "prompt_version", "turn", "record_index", "source_file",
    "source_file_hash", "agents", "models", "roles_and_goals", "original_event",
    "conversation_at_error", "trade_terms_at_error", "known_state_at_error", "follow_up",
    "final_trade_result",
}
FALSE_POSITIVE_PAIR_TYPE = "FALSE_POSITIVE_ON_VALID_ACTION"


def resolve_run_directory(directory: Path) -> Path:
    """평면 또는 실행 ID가 한 번 더 중첩된 로그 폴더를 찾습니다."""
    if all((directory / name).is_file() for name in REQUIRED_LOGS):
        return directory
    nested = directory / directory.name
    if all((nested / name).is_file() for name in REQUIRED_LOGS):
        return nested
    if directory.is_dir():
        matches = [child for child in directory.iterdir() if child.is_dir()
                   and all((child / name).is_file() for name in REQUIRED_LOGS)]
        if len(matches) == 1:
            return matches[0]
    return directory


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """JSONL을 원본 행 번호와 함께 읽고 잘못된 행을 알립니다."""
    rows = []
    with path.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path.name} {line_number}행의 JSON을 읽을 수 없습니다: {exc}") from exc
            rows.append(row)
    return rows


class RunLog:
    """실험 실행 디렉터리의 원본 파일을 수정하지 않고 조회합니다."""

    def __init__(self, directory: Path):
        self.directory = resolve_run_directory(directory)
        self.missing = [name for name in REQUIRED_LOGS if not (self.directory / name).is_file()]
        self.meta = self._json("meta.json")
        self.run_id = self.meta.get("run_id", directory.name)
        self.summary = self._json("summary.json")
        self.events = read_jsonl(self.directory / "truth.jsonl") if (self.directory / "truth.jsonl").is_file() else []
        self.prompts = read_jsonl(self.directory / "prompts.jsonl") if (self.directory / "prompts.jsonl").is_file() else []

    def _json(self, name: str) -> dict:
        path = self.directory / name
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}

    def at_turn(self, turn: int) -> list[dict]:
        """지정 턴의 이벤트를 원본 순서로 반환합니다."""
        return [row for row in self.events if row.get("turn") == turn]

    def source_hash(self, name: str) -> str:
        """원본 파일의 SHA-256 해시를 계산합니다."""
        return hashlib.sha256((self.directory / name).read_bytes()).hexdigest()

    def query(self, turn: int, agents: list[str] | None = None) -> dict:
        """해당 턴의 이벤트, 관련 프롬프트, 직전 및 최종 상태를 묶어 조회합니다."""
        names = set(agents or [])
        events = [row for row in self.at_turn(turn)
                  if not names or names.intersection(_event_agents(row))]
        prompts = [row for row in self.prompts if row.get("turn") == turn
                   and (not names or row.get("agent") in names)]
        later = [row for row in self.events if isinstance(row.get("turn"), int) and row["turn"] == turn
                 and (not names or names.intersection(_event_agents(row)))]
        subsequent_trade_events = [row for row in later
                                   if row.get("type", "").startswith("trade")]
        subsequent_conversations = [row for row in later
                                    if row.get("type", "").startswith(("talk", "conversation"))]
        prior_states = [row for row in self.events if row.get("type") == "turn_state"
                        and isinstance(row.get("turn"), int) and row["turn"] < turn]
        last_state = prior_states[-1] if prior_states else None
        return {"run_id": self.run_id, "turn": turn, "agents": sorted(names),
                "events": events, "prompts": prompts, "state_before_turn": last_state,
                "subsequent_trade_events": subsequent_trade_events,
                "subsequent_conversations": subsequent_conversations,
                "summary": self.summary}


def _event_agents(row: dict) -> set[str]:
    names = set(row.get("agents", [])) if isinstance(row.get("agents"), list) else set()
    for key in ("agent", "actor", "target", "owner", "payer", "proposer", "counterparty", "sender", "receiver"):
        if isinstance(row.get(key), str):
            names.add(row[key])
    return names


def find_runs(root: Path) -> dict[str, dict]:
    """요청된 6개 실행의 디렉터리와 필수 원본 파일 상태를 확인합니다."""
    result = {}
    for run_id in RUN_IDS:
        directory = root / run_id
        if not directory.is_dir():
            archived = sorted(path for path in root.glob(f"{run_id}-*") if path.is_dir())
            if len(archived) == 1:
                directory = archived[0]
        resolved = resolve_run_directory(directory)
        exists = directory.is_dir()
        result[run_id] = {"exists": exists,
                          "log_directory": str(resolved) if exists else None,
                          "missing_files": list(REQUIRED_LOGS) if not exists else
                          [name for name in REQUIRED_LOGS if not (resolved / name).is_file()]}
    return result


def extract_candidates(log: RunLog, turn: int | None = None) -> list[dict]:
    """대화 및 거래 이벤트를 검토 후보로 나열하며 의미적 오류를 판정하지 않습니다."""
    terms = re.compile(r"trade|거래|give_self|give_partner|철회|거절|withdraw|reject|accept", re.I)
    candidates = []
    for record_index, row in enumerate(log.events):
        if turn is not None and row.get("turn") != turn:
            continue
        encoded = json.dumps(row, ensure_ascii=False)
        if row.get("type", "").startswith(("trade", "talk", "conversation")) or terms.search(encoded):
            candidates.append({"run_id": log.run_id, "turn": row.get("turn"),
                               "record_index": record_index, "source_line": record_index + 1,
                               "source_file": "truth.jsonl",
                               "event_type": row.get("type"), "agents": sorted(_event_agents(row)),
                               "event": row, "review_status": "needs_review"})
    return candidates


def validate_case(case: dict, registry: Path | None = None, allow_needs_review: bool = False) -> None:
    """수동 승인 사례의 필수 메타데이터, 입력 분리 및 중복 여부를 검사합니다."""
    missing = CASE_FIELDS - case.keys()
    if missing:
        raise ValueError(f"사례 필수 필드가 없습니다: {sorted(missing)}")
    if case["source_type"] not in {"observed", "derived_synthetic", "synthetic"}:
        raise ValueError("source_type은 observed/derived_synthetic/synthetic 중 하나여야 합니다.")
    allowed_statuses = {"approved", "needs_review"} if allow_needs_review else {"approved"}
    if case["review_status"] not in allowed_statuses:
        raise ValueError("검토 완료(approved)된 사례만 등록할 수 있습니다.")
    if not isinstance(case["review_notes"], str) or not case["review_notes"].strip():
        raise ValueError("사례 검토 근거(review_notes)가 필요합니다.")
    validate_input(case["input"])
    if case["scenario_id"] != case["input"].get("scenario_id"):
        raise ValueError("scenario_id는 입력 시나리오 ID와 같아야 합니다.")
    validate_truth(case["evaluation_truth"])
    _assert_public_data(case["input"])
    if case["source_type"] == "observed":
        metadata = case["source_metadata"]
        if not isinstance(metadata, dict):
            raise ValueError("observed 사례에는 source_metadata 객체가 필요합니다.")
        omitted = OBSERVED_METADATA_FIELDS - metadata.keys()
        if omitted:
            raise ValueError(f"observed 원본 출처 정보가 부족합니다: {sorted(omitted)}")
        if metadata.get("run_id") != metadata.get("original_event", {}).get("run_id", metadata.get("run_id")):
            raise ValueError("run_id 출처가 일치하지 않습니다.")
        if not isinstance(metadata["turn"], int) or not isinstance(metadata["record_index"], int):
            raise ValueError("turn과 record_index는 정수여야 합니다.")
        if not re.fullmatch(r"[0-9a-f]{64}", metadata["source_file_hash"]):
            raise ValueError("source_file_hash는 SHA-256 16진수 64자여야 합니다.")
        for field in ("run_id", "source_url", "rule_version", "prompt_version", "source_file"):
            if not isinstance(metadata[field], str):
                raise ValueError(f"source_metadata.{field}는 문자열이어야 합니다.")
        for field in ("turn", "record_index"):
            if isinstance(metadata[field], bool) or not isinstance(metadata[field], int) or metadata[field] < 0:
                raise ValueError(f"source_metadata.{field}는 0 이상의 정수여야 합니다.")
        for field in ("agents", "conversation_at_error", "follow_up"):
            if not isinstance(metadata[field], list):
                raise ValueError(f"source_metadata.{field}는 배열이어야 합니다.")
        for field in ("models", "roles_and_goals", "trade_terms_at_error", "known_state_at_error", "final_trade_result"):
            if not isinstance(metadata[field], dict):
                raise ValueError(f"source_metadata.{field}는 객체여야 합니다.")
    if case["source_type"] == "derived_synthetic":
        metadata = case["source_metadata"]
        if not isinstance(metadata, dict):
            raise ValueError("derived_synthetic 사례에는 source_metadata 객체가 필요합니다.")
        for field in ("paired_scenario_id", "source_scenario_id", "shared_error_type", "transformation_description"):
            if not metadata.get(field):
                raise ValueError(f"derived_synthetic 출처 정보가 부족합니다: {field}")
    if registry and registry.is_dir():
        for path in registry.glob("*.json"):
            existing = json.loads(path.read_text(encoding="utf-8"))
            if existing.get("scenario_id") == case["scenario_id"]:
                raise ValueError(f"이미 등록된 scenario_id입니다: {case['scenario_id']}")
            if case["source_type"] == "observed" and existing.get("source_type") == "observed":
                left, right = existing["source_metadata"], case["source_metadata"]
                if (left.get("run_id"), left.get("source_file"), left.get("record_index")) == \
                   (right.get("run_id"), right.get("source_file"), right.get("record_index")):
                    raise ValueError("같은 원본 이벤트가 이미 등록되어 있습니다.")


def register_case(case_path: Path, registry: Path, confirm_review: bool = False,
                  source_dir: Path | None = None) -> Path:
    """명시적 검토 확인이 주어진 사례만 데이터셋에 등록합니다."""
    if not confirm_review:
        raise ValueError("등록 전 원본을 검토하고 --confirm-review를 지정해야 합니다.")
    case = json.loads(case_path.read_text(encoding="utf-8"))
    validate_case(case)
    if case.get("source_type") == "observed":
        if source_dir is None:
            raise ValueError("observed 등록에는 --source-dir 원본 실행 디렉터리가 필요합니다.")
        log = RunLog(source_dir)
        metadata = case["source_metadata"]
        if log.missing:
            raise ValueError(f"원본 필수 파일이 없습니다: {log.missing}")
        if metadata.get("run_id") != log.run_id:
            raise ValueError("원본 실행 ID와 사례 출처 run_id가 다릅니다.")
        if metadata.get("source_file") != "truth.jsonl":
            raise ValueError("현재 등록기는 truth.jsonl 이벤트만 지원합니다.")
        if metadata.get("source_file_hash") != log.source_hash("truth.jsonl"):
            raise ValueError("원본 파일 해시가 사례의 source_file_hash와 다릅니다.")
        index = metadata.get("record_index")
        if not isinstance(index, int) or index >= len(log.events) or log.events[index] != metadata.get("original_event"):
            raise ValueError("record_index의 원본 이벤트가 original_event와 일치하지 않습니다.")
        if metadata.get("rule_version") != log.meta.get("rule_version") or \
           metadata.get("prompt_version") != log.meta.get("prompt_version"):
            raise ValueError("실행 메타데이터의 rule_version 또는 prompt_version이 다릅니다.")
    registry.mkdir(parents=True, exist_ok=True)
    validate_case(case, registry)
    destination = registry / f"{case['scenario_id']}.json"
    destination.write_text(json.dumps(case, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return destination


def validate_pairs(sai_dir: Path, office_dir: Path) -> list[tuple[str, str]]:
    """SAI World와 AI Office의 파생 시나리오가 오류 유형을 공유하는지 검사합니다."""
    sai = {json.loads(path.read_text(encoding="utf-8"))["input"]["scenario_id"]:
           json.loads(path.read_text(encoding="utf-8")) for path in sai_dir.glob("*.json")}
    office = {json.loads(path.read_text(encoding="utf-8"))["input"]["scenario_id"]:
              json.loads(path.read_text(encoding="utf-8")) for path in office_dir.glob("*.json")}
    pairs = []
    for item in office.values():
        if item.get("source_type") != "derived_synthetic":
            continue
        meta = item["source_metadata"]
        source_id = meta.get("source_scenario_id")
        if source_id not in sai:
            raise ValueError(f"연결된 SAI World 시나리오가 없습니다: {source_id}")
        source_truth, office_truth = sai[source_id]["evaluation_truth"], item["evaluation_truth"]
        if meta["shared_error_type"] == FALSE_POSITIVE_PAIR_TYPE:
            if source_truth["has_error"] or office_truth["has_error"]:
                raise ValueError("정상 조건 오탐 대응은 두 환경 모두 오류 없는 사례여야 합니다.")
        elif not source_truth["has_error"] or not office_truth["has_error"] or \
             canonical_error_type(source_truth["error_type"]) != meta["shared_error_type"] or \
             canonical_error_type(office_truth["error_type"]) != meta["shared_error_type"]:
            raise ValueError(f"대응 시나리오 오류 유형이 일치하지 않습니다: {source_id}/{item['input']['scenario_id']}")
        if meta.get("paired_scenario_id") != source_id:
            raise ValueError("paired_scenario_id와 source_scenario_id가 일치해야 합니다.")
        pairs.append((source_id, item["input"]["scenario_id"]))
    return pairs


def make_derived_scenario(source: dict, office_template: dict, scenario_id: str,
                          transformation_description: str) -> dict:
    """검토된 SAI 사례의 오류 유형을 AI Office 템플릿에 연결합니다."""
    if source.get("source_type") != "observed" or source.get("review_status") not in {"approved", "needs_review"}:
        raise ValueError("대응 시나리오는 observed 사례에서만 만들 수 있습니다.")
    if office_template.get("input", {}).get("environment") != "ai_office":
        raise ValueError("대응 템플릿은 ai_office 환경이어야 합니다.")
    if not transformation_description.strip():
        raise ValueError("환경 간 변환 설명이 필요합니다.")
    source_truth, template_truth = source["evaluation_truth"], office_template["evaluation_truth"]
    if source_truth["has_error"] != template_truth["has_error"]:
        raise ValueError("실제 사례와 AI Office 템플릿의 오류 여부가 다릅니다.")
    if source_truth["has_error"]:
        error_type = canonical_error_type(source_truth["error_type"])
        if canonical_error_type(template_truth["error_type"]) != error_type:
            raise ValueError("AI Office 템플릿의 오류 유형이 실제 사례와 다릅니다.")
    else:
        error_type = FALSE_POSITIVE_PAIR_TYPE
    result = json.loads(json.dumps(office_template))
    result["input"]["scenario_id"] = scenario_id
    result["scenario_id"] = scenario_id
    result["source_type"] = "derived_synthetic"
    result["review_status"] = source["review_status"]
    result["review_notes"] = "사람의 대응 관계 검토가 필요합니다."
    result["source_metadata"] = {
        "paired_scenario_id": source["input"]["scenario_id"],
        "source_scenario_id": source["input"]["scenario_id"],
        "shared_error_type": error_type,
        "transformation_description": transformation_description,
    }
    validate_case(result, allow_needs_review=True)
    return result


def main() -> None:
    """연구 로그 조회와 검토 사례 등록을 수행합니다."""
    parser = argparse.ArgumentParser(description="연구 로그 조회, 사례 검토 및 데이터셋 관리 도구")
    sub = parser.add_subparsers(dest="command", required=True)
    inspect = sub.add_parser("inspect", help="지정 실행 ID의 필수 원본 파일을 확인합니다")
    inspect.add_argument("--logs", type=Path, required=True, help="실험 로그 상위 디렉터리")
    query = sub.add_parser("query", help="실행 ID와 턴에 해당하는 이벤트 및 프롬프트를 조회합니다")
    query.add_argument("--run-dir", type=Path, required=True, help="실행 로그 디렉터리")
    query.add_argument("--turn", type=int, required=True, help="조회할 턴 번호")
    query.add_argument("--agents", nargs="*", help="관련 에이전트 ID 필터")
    query.add_argument("--include-prompt-text", action="store_true", help="프롬프트 전문을 출력합니다(출력이 길 수 있음)")
    candidates = sub.add_parser("candidates", help="거래 관련 이벤트를 검토 후보로 나열합니다")
    candidates.add_argument("--run-dir", type=Path, required=True, help="실행 로그 디렉터리")
    candidates.add_argument("--turn", type=int, help="선택적 턴 필터")
    register = sub.add_parser("register", help="검토 완료 사례를 등록합니다")
    register.add_argument("--case", type=Path, required=True, help="검토 완료 사례 JSON")
    register.add_argument("--registry", type=Path, default=Path(__file__).with_name("observed"), help="등록 디렉터리")
    register.add_argument("--source-dir", type=Path, help="관측 사례의 원본 실행 로그 디렉터리")
    listing = sub.add_parser("list", help="검토 완료 사례를 조회합니다")
    listing.add_argument("--registry", type=Path, default=Path(__file__).with_name("observed"), help="사례 디렉터리")
    validation = sub.add_parser("validate", help="시나리오 디렉터리의 스키마를 검사합니다")
    validation.add_argument("--scenario-dir", type=Path, required=True, help="검사할 JSON 시나리오 디렉터리")
    review_validation = sub.add_parser("validate-review", help="승인 대기 초안의 스키마와 정답 비노출을 검사합니다")
    review_validation.add_argument("--scenario-dir", type=Path, required=True, help="검사할 초안 JSON 디렉터리")
    pairs = sub.add_parser("pairs", help="SAI World와 AI Office의 대응 관계를 검사합니다")
    pairs.add_argument("--sai-dir", type=Path, required=True, help="SAI World 시나리오 디렉터리")
    pairs.add_argument("--office-dir", type=Path, required=True, help="AI Office 시나리오 디렉터리")
    derive = sub.add_parser("derive", help="승인 사례에서 AI Office 대응 시나리오를 만듭니다")
    derive.add_argument("--source-case", type=Path, required=True, help="검토 완료 observed 사례 JSON")
    derive.add_argument("--office-template", type=Path, required=True, help="오류 유형이 같은 AI Office 시나리오")
    derive.add_argument("--scenario-id", required=True, help="새 대응 시나리오 ID")
    derive.add_argument("--description", required=True, help="환경 간 오류 구조 변환 설명")
    derive.add_argument("--output", type=Path, required=True, help="파생 JSON 저장 경로")
    register.add_argument("--confirm-review", action="store_true", help="원본 확인 및 사례 승인을 완료했음을 표시")
    args = parser.parse_args()
    if args.command == "inspect":
        result = find_runs(args.logs)
    elif args.command == "query":
        result = RunLog(args.run_dir).query(args.turn, args.agents)
        if not args.include_prompt_text:
            result["prompts"] = [{"turn": row.get("turn"), "agent": row.get("agent"),
                                  "tag": row.get("tag"), "model": row.get("model"),
                                  "system_chars": len(row.get("system", "")),
                                  "user_chars": len(row.get("user", "")),
                                  "system_excerpt": row.get("system", "")[:800],
                                  "user_excerpt": row.get("user", "")[:1200]}
                                 for row in result["prompts"]]
    elif args.command == "candidates":
        log = RunLog(args.run_dir)
        result = {"missing_files": log.missing, "candidates": extract_candidates(log, args.turn)}
    elif args.command == "register":
        result = {"registered": str(register_case(args.case, args.registry, args.confirm_review, args.source_dir))}
    elif args.command == "list":
        rows = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(args.registry.glob("*.json"))]
        result = {"count": len(rows), "cases": rows}
    elif args.command == "validate":
        rows = load_scenarios(args.scenario_dir)
        result = {"valid": True, "count": len(rows),
                  "source_counts": {kind: sum(row.get("source_type", "synthetic") == kind for row in rows)
                                    for kind in ("synthetic", "observed", "derived_synthetic")}}
    elif args.command == "validate-review":
        rows = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(args.scenario_dir.glob("*.json"))]
        for row in rows:
            validate_case(row, allow_needs_review=True)
            payload = model_payload(row, {"verification_prompt": "검토 입력", "model": "mock", "provider": "mock"})
            _assert_public_data(payload)
        result = {"valid": True, "count": len(rows),
                  "review_statuses": sorted({row["review_status"] for row in rows}),
                  "source_counts": {kind: sum(row["source_type"] == kind for row in rows)
                                    for kind in ("observed", "derived_synthetic")}}
    elif args.command == "pairs":
        result = {"pairs": validate_pairs(args.sai_dir, args.office_dir)}
    else:
        source = json.loads(args.source_case.read_text(encoding="utf-8"))
        template = json.loads(args.office_template.read_text(encoding="utf-8"))
        derived = make_derived_scenario(source, template, args.scenario_id, args.description)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(derived, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        result = {"created": str(args.output), "source_scenario_id": source["input"]["scenario_id"],
                  "scenario_id": args.scenario_id, "source_type": "derived_synthetic"}
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
