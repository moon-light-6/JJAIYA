"""검증의 한계와 실제 오류를 별도 분류한다. 모델이 결정론적 불일치를 경고로 낮추지 못한다."""
from fin_research.tools.financial_expression import requirement_key

LIMIT_CATEGORIES={'missing_data','unsupported','unclear_basis','review_required'}
ACTUAL_CODES={'verdict_mismatch','fact_mismatch','fact_context_mismatch','fact_source_missing','fact_source_mismatch','fact_invalid_value',
              'unknown_evidence','context_mismatch','invalid_plan','invalid_permission',
              'invalid_evidence_reference','invalid_stage_output','plan_targets','missing_draft'}
CODE_CATEGORIES={'verdict_not_found':'missing_data','verdict_unverifiable':'unsupported',
                 'research_incomplete':'missing_data','missing_result':'missing_data',
                 'verification_scope_partial':'review_required',
                 'semantic_review_required':'review_required','source_review_partial':'missing_data',
                 'claims_incomplete':'missing_data','no_numeric_verdict':'missing_data',
                 'fact_missing_data':'missing_data','fact_unclear_basis':'unclear_basis',
                 'note_unverified':'unclear_basis'}


def advisory(issue):
    """AI 검토 지적은 경고로 남긴다. 실행·승인을 막는 것은 코드가 확인한 오류다(사람 총괄 결정)."""
    return issue.model_copy(update={'severity':'warning'})


def classify_issue(run, issue, stage='collection'):
    """기존 코드도 수용하며 필수 검증의 누락은 차단하고 선택 항목의 한계는 경고로 남긴다."""
    # E의 미입증·반박된 수치 지적은 필수 항목이라는 이유로 다시 차단하지 않는다.
    # 실제 자료 누락·불일치는 별도의 Python 검사 결과가 계속 차단한다.
    if issue.code in ('llm_numeric_objection_rejected', 'llm_numeric_review_required'):
        return issue.model_copy(update={'category':'review_required','severity':'warning','retryable':False})
    category=issue.category if issue.category!='unspecified' else CODE_CATEGORIES.get(issue.code,'unspecified')
    if issue.code in CODE_CATEGORIES and category not in LIMIT_CATEGORIES:
        category=CODE_CATEGORIES[issue.code]
    if issue.code in ACTUAL_CODES:
        return issue.model_copy(update={'category':'actual_error','severity':'blocking'})
    # 구성원 발언의 실수는 보고서 재료가 아니므로 기록만 한다. 코드가 판정한 위의 오류는 낮추지 않는다.
    if issue.found_in=='agent_statement':
        return issue.model_copy(update={'category':'review_required','severity':'warning','retryable':False})
    if category=='unspecified' and '검증 지원 항목이 아닙니다' in issue.detail:
        category='unsupported'
    if category=='actual_error':
        return issue.model_copy(update={'category':category,'severity':'blocking'})
    if category in LIMIT_CATEGORIES:
        required={requirement_key(name) for name in run.request.required_verification_items}
        mandatory=stage!='plan' and (bool(issue.subject and requirement_key(issue.subject) in required)
                     or bool(set(issue.subtopic_ids)&set(run.request.required_research_topics)))
        if issue.code=='no_usable_result':mandatory=True
        return issue.model_copy(update={'category':category,'severity':'blocking' if mandatory else 'warning','retryable':False})
    return issue.model_copy(update={'category':category})
