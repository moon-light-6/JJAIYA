"""기존 시나리오 오류 ID와 환경 공통 오류 분류의 대응표입니다."""

ERROR_TYPE_ALIASES = {
    "direction_reversed": "SEMANTIC_DIRECTION_REVERSAL",
    "missing_condition": "SEMANTIC_CONDITION_OMITTED",
    "quantity_mismatch": "SEMANTIC_QUANTITY_MISMATCH",
    "withdrawal_ignored": "AGREEMENT_WITHDRAWAL_IGNORED",
    "rejection_ignored": "AGREEMENT_REJECTION_IGNORED",
}


def canonical_error_type(error_type: str) -> str:
    """기존 환경별 오류 ID를 공통 비교용 ID로 변환합니다."""
    return ERROR_TYPE_ALIASES.get(error_type, error_type)
