"""검증의 한계와 검색으로 보완할 수 있는 문제를 구분해 불필요한 도구 재실행을 막는다."""
from __future__ import annotations

NON_SEARCH_CODES = {'verdict_unverifiable', 'verdict_not_found', 'semantic_review_required',
                    'claims_incomplete', 'no_numeric_verdict', 'source_review_partial', 'verification_error',
                    'number_citation_missing'}
# 문장 단위로 고칠 숫자 오류. D에게 해당 문장(location)을 고치도록 전달한다.
CORRECTION_CODES = {'verdict_mismatch', 'number_not_in_source'}
TERMINAL_REASONS = {'repeated_query', 'no_new_evidence', 'no_next_query', 'budget_exceeded',
                    'max_rounds',
                    'invalid_denominator', 'context_mismatch', 'needs_clarification'}


def pending_question(question, kind='document'):
    """완료·반복 종료·기준 오류 질문은 다시 검색하지 않고 미완료 질문만 선택한다."""
    return (question.get('task_kind', 'question') == 'numeric') == (kind == 'numeric') and (
        question.get('status') != 'draft' and question.get('retryable', True)
        and question.get('stop_reason') not in TERMINAL_REASONS)


def pending_finding(finding):
    """질문별 상태를 우선하고 질문 기록이 없는 기존 결과는 주제의 재시도 여부를 사용한다."""
    questions = finding.get('question_results', [])
    if questions:
        return any(pending_question(q, 'numeric' if q.get('task_kind') == 'numeric' else 'document') for q in questions)
    return finding.get('status') != 'draft' and finding.get('retryable', True)


def normalize_issue(run, issue, stage='collection'):
    """모델이 같은 경고를 재검색 대상으로 복사해도 코드의 재시도 정책을 유지한다. 오류 자체는 지우지 않는다."""
    from .verification_policy import classify_issue
    issue=classify_issue(run,issue,stage)
    retryable = issue.retryable
    if issue.code in NON_SEARCH_CODES:
        retryable = False
    elif issue.target_key and issue.subtopic_ids and (issue.code == 'research_incomplete' or
            (stage == 'collection' and issue.retryable and issue.severity == 'warning')):
        findings = {f['subtopic_id']: f for f in run.findings.get(issue.target_key, [])}
        retryable = retryable and any(topic not in findings or pending_finding(findings[topic]) for topic in issue.subtopic_ids)
    return issue.model_copy(update={'retryable': retryable})


def numeric_recheck(run, key, topic):
    """숫자 불일치가 해당 주제에 명시된 경우에만 완료한 숫자 조회를 다시 실행한다."""
    return any(i.code in ('verdict_mismatch','fact_mismatch') and i.target_key == key and topic in i.subtopic_ids
               for i in (run.verification.issues if run.verification else []))


def selected_for_kind(run, selected, kind):
    """재조사에서 숫자는 숫자 담당, 남은 설명 질문은 문서 담당에게만 전달한다."""
    chosen = {}
    for key, topics in selected.items():
        findings = {f['subtopic_id']: f for f in run.findings.get(key, [])}
        for topic in topics:
            previous = findings.get(topic)
            if previous is None:
                wanted = True
            elif kind == 'numeric':
                wanted = numeric_recheck(run, key, topic) or any(pending_question(q, 'numeric') for q in previous.get('question_results', []))
            elif previous.get('question_results'):
                from .card_collect import CARD_CODES
                issues = run.verification.issues if run.verification else []
                wanted = any(pending_question(q) for q in previous['question_results']) or any(
                    i.code in CORRECTION_CODES and i.location and i.target_key==key and topic in i.subtopic_ids
                    for i in issues) or any(
                    # 카드 지적(위치 '주제.q번호')은 답 상태가 완료여도 그 질문을 다시 열게 한다 (실행 b56dd40f)
                    i.code in CARD_CODES and i.target_key == key and (i.location or '').startswith(topic + '.q')
                    for i in issues)
            else:
                wanted = pending_finding(previous)
            if wanted:
                chosen.setdefault(key, []).append(topic)
    return chosen
