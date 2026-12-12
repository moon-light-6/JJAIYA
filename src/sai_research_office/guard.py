"""세 단계의 Python 검사·LLM 의미 검토를 분리하고 이전 업무 복귀를 최대 한 번만 허용한다."""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json

from pydantic import ValidationError
from fin_research.research.state import Brief
from .models import Issue, Verification, now
from .departments import runtime_for
from .agents import REVIEW_SCOPES, ARTIFACT_RULE
from .retry_policy import normalize_issue


class GuardRejected(RuntimeError):
    """한 번 보완 후에도 오류가 남으면 다음 단계 실행과 승인을 막는다."""


# Python 검사가 같은 회차에 직접 판정하는 항목. E가 같은 코드를 적어도 기준은 Python 결과다.
# E가 이 코드를 막음으로 적으면 이전 회차 기록을 옮긴 것일 수 있어, 화면에는 남기되 통과 여부에 쓰지 않는다.
PYTHON_OWNED_CODES = frozenset({
    'verification_error', 'no_numeric_verdict', 'claims_incomplete', 'required_verification_missing',
    'research_incomplete', 'semantic_review_required', 'source_review_partial', 'verification_scope_partial',
    'no_usable_result', 'missing_result', 'missing_draft', 'unplanned_result', 'plan_targets', 'invalid_plan',
    'invalid_stage_output', 'invalid_evidence_reference', 'unknown_evidence', 'context_mismatch',
    'fact_mismatch', 'fact_context_mismatch', 'fact_invalid_value', 'fact_missing_data',
    'fact_source_missing', 'fact_source_mismatch',
    'number_not_in_source', 'number_citation_missing',
    # 사실 카드 경로 (fact_checks.py, facts.py)
    'bare_number', 'unknown_fact', 'direction_mismatch', 'sign_wording',
    'quote_not_in_source', 'unit_unknown', 'unit_mismatch', 'quote_evidence_missing', 'quote_undeclared',
    'direction_missing', 'direction_conflict', 'foreign_currency'})


def python_owned(code: str) -> bool:
    return code in PYTHON_OWNED_CODES or code.startswith('verdict_')


# 단계별로 이번 재시도가 고칠 수 있는 산출물. 다른 곳의 문제는 재시도해도 그대로라 막지 않는다.
STAGE_ARTIFACT = {'plan': 'plan', 'collection': 'findings', 'report': 'draft'}
# 코드가 E에게 넘기는 산출물이 아닌 입력의 이름. E가 artifact를 비워도 위치가 이 이름이면 입력으로 본다.
INPUT_LOCATIONS = ('department_reports', 'previous_round_reports', 'previous_round_verification',
                   'numeric_verification', 'human_feedback', 'source_cards')


def fixable(issue: Issue, stage: str) -> bool:
    """이 단계의 재시도가 고칠 수 있는 곳을 가리키는가. 판단할 수 없으면 고칠 수 있다고 본다(막는 쪽)."""
    if issue.artifact:
        return issue.artifact == STAGE_ARTIFACT.get(stage)
    return not issue.location.strip().startswith(INPUT_LOCATIONS)


def plan_checks(run) -> Verification:
    """계획의 형식·기업·연도·기준·공시 범위와 실행할 질문을 검사한다."""
    result = Verification()
    expected = {t.key for t in run.request.targets}
    if set(run.plans) != expected:
        result.issues.append(Issue(code='plan_targets', severity='blocking', detail='계획의 기업·공시 범위가 요청과 다릅니다.'))
    for target in run.request.targets:
        try:
            plan = Brief.model_validate(run.plans.get(target.key, {}))
            if (plan.company, plan.corp_code, plan.years, plan.scope) != (target.company, target.corp_code, [target.fiscal_year], target.scope):
                raise ValueError('기업·기간·기준 불일치')
            if not plan.objective.strip() or len({s.id for s in plan.subtopics}) != len(plan.subtopics):
                raise ValueError('목적 누락 또는 중복 주제')
            if set(run.request.required_research_topics)-{s.id for s in plan.subtopics}:
                raise ValueError('필수 설명 주제가 계획에 없습니다.')
            if any(not (s.questions or s.db_items or s.db_ratios or s.account_items or s.changes) or any(not q.strip() for q in s.questions) for s in plan.subtopics):
                raise ValueError('실행할 업무 누락')
            from fin_research.research.loop.planner import ResearchPlan
            for topic in plan.subtopics:
                if topic.db_items or topic.db_ratios or topic.account_items or topic.changes:
                    ResearchPlan(status='ready',metrics=topic.db_items,ratios=topic.db_ratios,
                                 account_items=topic.account_items,changes=topic.changes,
                                 document_question=None,reason='계획 단계의 조회·계산 계약 검사')
        except (ValidationError, ValueError):
            result.issues.append(Issue(code='invalid_plan', severity='blocking', target_key=target.key,
                                       detail='조사 계획의 형식·대상·기간·기준 또는 질문을 확인해야 합니다.'))
    return result


async def inspect(backend, run, stage: str) -> Verification:
    """추가 의미 Guard를 꺼도 기본 형식·권한·재무 수치·근거 검사는 유지한다."""
    if stage == 'plan':
        result = plan_checks(run)
        if not result.issues and run.request.agent_guard_enabled:
            result.details['guard_llm'] = await runtime_for(backend, run).review('E', 'guard_plan', {
                'request': run.request.request, 'targets': [t.model_dump() for t in run.request.targets],
                'plans': run.plans, 'commands': {'B': '계획', 'C': '숫자 조회·계산', 'D': '문서 검색', 'E': '독립 검증', 'F': '보고서 작성'},
                'validation_stage': 'plan_before_collection',
                'review_scope': REVIEW_SCOPES['guard_plan'],
                'python_check_result': result.model_dump(mode='json'),
                'collection_plan': {'timing': '사람의 계획 승인 후 실행',
                    'C': '지정 공시의 재무 DB 계정 조회·재무비율 계산',
                    'D': 'DART 원문 및 XML 색인에서 주석·경영진 분석·감사의견 검색'},
                'review_rule': '계획의 누락·모순·권한 위반만 issues에 기록한다. '
                               '자료 수집은 승인 후 업무이므로 현재 원문과 수치가 없는 것을 오류로 기록하지 않는다. '
                               + ARTIFACT_RULE})
    else:
        result = await backend.verify(run, final=stage == 'report')
        from .service import audit_links
        result.issues.extend(audit_links(run))
        if stage=='collection' and not any(f.get('evidence_ids') and f.get('summary','').strip()
                for findings in run.findings.values() for f in findings):
            result.issues.append(Issue(code='no_usable_result',detail='인용 가능한 조사 결과가 없어 빈 보고서를 생성하지 않습니다.',
                category='missing_data',severity='blocking'))
        result.issues = list({i.model_dump_json(): i for i in result.issues}.values())
        if stage == 'report' and any(not run.drafts.get(t.key, '').strip() for t in run.request.targets):
            result.issues.append(Issue(code='missing_draft', severity='blocking', detail='대상 기업의 보고서가 누락되었습니다.'))
    return result


def record(run, stage, result, emit) -> list[Issue]:
    """검증별 판정·오류·산출물 해시와 수정 전후 원문을 영구 기록한다."""
    result.issues = [normalize_issue(run, i, stage) for i in result.issues]
    python_issues = list(result.issues)
    llm = result.details.get('guard_llm')
    llm_issues = [normalize_issue(run, Issue.model_validate(i), stage) for i in (llm or {}).get('issues', [])]
    llm_issues = [i.model_copy(update={'severity': 'warning', 'retryable': False})
                  if python_owned(i.code) or not fixable(i, stage) else i for i in llm_issues]
    if llm is not None:
        llm = {**llm, 'issues': [i.model_dump(mode='json') for i in llm_issues]}
    def blocks(issue):
        # 수집 단계의 '추가 검색 가능'과 '진행 금지'를 분리한다. 실제 오류·필수 누락만 차단한다.
        return issue.severity=='blocking' or (stage!='collection' and issue.retryable)
    errors = [i for i in python_issues if blocks(i)] + [i for i in llm_issues if blocks(i)]
    # LLM 오류도 현재 검증 결과와 사람 화면에 남기며 Python 불일치를 제거하지 않는다.
    result.issues.extend(llm_issues)
    result.issues = list({i.model_dump_json(): i for i in result.issues}.values())
    artifact = deepcopy(run.plans if stage == 'plan' else run.findings if stage == 'collection' else run.drafts)
    serialized = json.dumps(artifact, ensure_ascii=False, sort_keys=True, default=str)
    entry = {'stage': stage, 'revision': run.revision, 'round': run.research_round,
             'attempt': run.guard_retries.get(f'r{run.revision}:{stage}', 0) + 1,
             'checked_at': now(), 'mode': run.request.mode, 'python': {'passed': not any(blocks(i) for i in python_issues),
                 'issues': [i.model_dump() for i in python_issues]},
             'llm': {'enabled': run.request.agent_guard_enabled, 'executed': llm is not None,
                 'passed': not any(blocks(i) for i in llm_issues) if llm is not None else None, 'reviewer': 'E', 'origin': 'mock' if run.request.mode == 'mock' else 'llm', 'review': llm},
             'passed': not errors, 'artifact_sha256': sha256(serialized.encode()).hexdigest(), 'artifact': artifact}
    run.guard_history.append(entry)
    emit('guard_checked', stage=stage, attempt=entry['attempt'], passed=entry['passed'],
         python=entry['python'], llm=entry['llm'], artifact_sha256=entry['artifact_sha256'])
    return errors
