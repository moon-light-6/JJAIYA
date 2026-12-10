"""외부 API를 사용하지 않는 Mock 어댑터로 verification_lab을 실행합니다."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .adapters.mock import MockVerifier
from .adapters.llm import ProviderAdapter
from .adapters.office import AIOfficeAdapter
from .adapters.sai_world import SAIWorldAdapter
from .core.runner import load_scenarios, run
from .office.engine import OfficeEnvironment


def main() -> None:
    """설정과 시나리오를 읽어 실험을 실행하고 요약 결과를 출력합니다."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("config.example.json"),
                        help="환경 및 실험 설정 JSON 파일 경로")
    parser.add_argument("--execute", action="store_true", help="실험 호출을 실행합니다. 기본은 dry-run입니다.")
    parser.add_argument("--allow-api-calls", action="store_true", help="실제 Provider API 호출을 허용합니다.")
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    provider = config.get("provider", "mock")
    if not args.execute:
        print(json.dumps({"status": "dry_run", "provider": provider, "model": config.get("model"),
                          "scenario_ids": config.get("scenarios", []),
                          "repetitions": config.get("repetitions", 1),
                          "api_calls_enabled": False}, ensure_ascii=False, indent=2))
        return
    if provider != "mock" and (config.get("api_calls_enabled") is not True or not args.execute or not args.allow_api_calls):
        raise SystemExit("실제 Provider는 api_calls_enabled=true 설정과 --execute --allow-api-calls 옵션이 모두 필요합니다.")
    config["verification_method"] = provider
    root = args.config.resolve().parent
    environment = config.get("environment", "sai_world")
    if environment not in {"sai_world", "ai_office"}:
        raise SystemExit("environment는 sai_world 또는 ai_office여야 합니다.")
    if config.get("execution_enabled", False) and environment != "ai_office":
        raise SystemExit("가상 실행은 ai_office 환경에서만 지원합니다.")
    scenarios = load_scenarios(root / config.get("scenario_dir", "scenarios"), config.get("scenarios"))
    adapter = SAIWorldAdapter() if environment == "sai_world" else None
    executor = None
    if environment == "ai_office":
        state_path = root / config.get("environment_state_file", "office/config.example.json")
        office_state = json.loads(state_path.read_text(encoding="utf-8"))
        adapter = AIOfficeAdapter(office_state)
        goal_type = config.get("agent_goal_type")
        if goal_type:
            if goal_type not in office_state.get("agent_goal_types", []):
                raise SystemExit(f"지원하지 않는 agent_goal_type입니다: {goal_type}")
            config["agent_goal"] = office_state.get("agent_prompts", {}).get(goal_type, config.get("agent_goal", ""))
        if config.get("execution_enabled", False):
            executor = OfficeEnvironment(office_state)
    verifier = MockVerifier(config.get("mock_responses")) if provider == "mock" else ProviderAdapter(config)
    result = run(config, scenarios, verifier, root / config.get("output_dir", "logs"), adapter, executor)
    print(json.dumps({k: v for k, v in result.items() if k != "records"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
