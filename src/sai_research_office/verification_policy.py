"""검증의 한계와 실제 오류를 별도 분류한다. 모델이 결정론적 불일치를 경고로 낮추지 못한다."""
from fin_research.verify.accounts import normalize_name

LIMIT_CATEGORIES={'missing_data','unsupported','unclear_basis','review_required'}
ACTUAL_CODES={'verdict_mismatch','fact_mismatch','fact_context_mismatch','fact_source_missing',
              'unknown_evidence','context_mismatch','invalid_plan','invalid_permission',
              'invalid_evidence_reference','invalid_stage_output','plan_targets','missing_draft'}
CODE_CATEGORIES={'verdict_not_found':'missing_data','verdict_unverifiable':'unsupported',
                 'semantic_review_required':'review_required','source_review_partial':'missing_data',
                 'claims_incomplete':'missing_data','no_numeric_verdict':'missing_data',
                 'fact_missing_data':'missing_data','fact_unclear_basis':'unclear_basis',
                 'note_unverified':'unclear_basis'}


def classify_issue(run, issue):
    """기존 코드도 수용하며 필수 검증의 누락은 차단하고 선택 항목의 한계는 경고로 남긴다."""
    category=issue.category if issue.category!='unspecified' else CODE_CATEGORIES.get(issue.code,'unspecified')
    if issue.code in ACTUAL_CODES:
        return issue.model_copy(update={'category':'actual_error','severity':'blocking'})
    if category=='unspecified' and '검증 지원 항목이 아닙니다' in issue.detail:
        category='unsupported'
    if category in LIMIT_CATEGORIES:
        required={normalize_name(name) for name in run.request.required_verification_items}
        mandatory=bool(issue.subject and normalize_name(issue.subject) in required)
        return issue.model_copy(update={'category':category,'severity':'blocking' if mandatory else 'warning','retryable':False})
    return issue.model_copy(update={'category':category})
