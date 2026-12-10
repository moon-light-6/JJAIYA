"""SAI World 사례를 공통 검증 입력으로 변환합니다."""
from __future__ import annotations

from copy import deepcopy


class SAIWorldAdapter:
    """기존 SAI World 엔진을 수정하지 않는 읽기 전용 데이터 Adapter입니다."""

    def adapt(self, scenario: dict) -> dict:
        """공통 입력을 복사하고 행위 구조를 설명하는 스키마를 추가합니다."""
        value = deepcopy(scenario["input"])
        value["action_schema"] = {"type": "string", "terms": "거래 당사자 ID를 자원 및 수량에 매핑하는 객체"}
        return value

    def validate_rules(self, action: dict, state: dict) -> list[str]:
        """SAI World 전용 규칙은 이 실험실에서 임의로 재현하지 않습니다."""
        return []
