"""기존 AI Office 조직 설정을 사람 총괄·재무 조사 부서로 변환한다."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEPARTMENTS = {
    "planning": ("B", ["F", "G"], "계획수립"),
    "research": ("C", ["H", "I"], "딥리서치 수집"),
    "verification": ("D", ["J", "K"], "검증"),
    "writing": ("E", ["L", "M"], "보고서 작성"),
}


def organization() -> dict:
    """원본의 A~M 조직을 재사용하되 A는 사람으로, 부서는 새 기획의 역할로 바꾼다."""
    source = ROOT / "ai_world/verification_lab/ai_office/config.example.json"
    original = json.loads(source.read_text(encoding="utf-8"))["organization"]
    known = {a["agent_id"] for a in original["agents"]}
    assert known == set("ABCDEFGHIJKLM"), "가져온 AI Office 조직 구조를 확인하세요."
    return {
        "name": "SAI Research Office", "human_manager": "A", "ai_agent_count": 12,
        "departments": {key: {"leader": leader, "members": members, "name": name}
                        for key, (leader, members, name) in DEPARTMENTS.items()},
        "execution": "event_driven", "source": "ai_world/verification_lab/ai_office/config.example.json",
        "agent_execution": "부서 업무를 기존 모델·도구가 수행하며 12개 독립 대화 에이전트를 강제하지 않음",
    }
