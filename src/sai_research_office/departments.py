"""구성원의 실제 업무 산출물을 부서장 취합과 다음 부서 입력으로 연결한다."""
from __future__ import annotations
import re
from pydantic import ValidationError
from ai_world.aiworld24.organization_engine import OrganizationPermissionError
from fin_research.llm.output_parser import OutputParseError
from fin_research.llm.budget import BudgetExceeded
from .feedback import human_feedback, automatic_feedback

from .agents import AgentRuntime
from .models import Issue, Verification
from .token_budget import AgentBudgetExceeded
from .retry_policy import selected_for_kind, NON_SEARCH_CODES


def runtime_for(backend, run):
    """한 실행의 부서들이 같은 조직·기억·예산을 공유한다."""
    runtime = getattr(backend, 'runtime', None)
    if runtime is None or runtime.run is not run:
        runtime = AgentRuntime(run, getattr(backend, 'emit', lambda *a, **k: None), getattr(backend, 'budget', None))
        backend.runtime = runtime
    return runtime


async def optional_reply(team, phase, call):
    """비차단 회의·검토의 형식 오류는 기록하고, 사람 승인 전 경고로 남긴다."""
    try:
        return await call()
    except (OrganizationPermissionError, OutputParseError, ValidationError) as exc:
        team.emit('agent_reply_skipped', phase=phase, error_type=type(exc).__name__)
        return None


def review_unavailable():
    return Issue(code='review_unavailable', category='review_required',
                 detail='검증 AI의 답변을 처리하지 못해 AI 의미 검토 없이 진행했습니다. 사람이 직접 확인해야 합니다.')


def brief_finding(finding):
    """검토에 필요한 조사 결과만 전달해 내부 검색 이력과 중복 원문을 제외한다."""
    return {**{key: finding.get(key) for key in ('subtopic_id', 'status', 'summary', 'evidence_ids', 'limitations')},
            'question_results': [{**{key: question.get(key) for key in ('question', 'status', 'stop_reason', 'task_kind')},
                                  'numbers': [{key: number.get(key) for key in ('metric', 'value', 'unit', 'source_ids')}
                                              for number in question.get('numbers', [])]}
                                 for question in finding.get('question_results', [])]}


def brief_verification(verification):
    if verification is None:
        return None
    data = verification.model_dump(mode='json')
    details = {}
    for key, detail in data['details'].items():
        if key == 'guard_llm' or not isinstance(detail, dict):
            continue
        claims = {claim.get('id'): claim.get('text') for claim in detail.get('claims') or []}
        details[key] = {**{name: detail.get(name) for name in ('summary', 'coverage', 'errors', 'warnings')},
                        'unmatched': [{'text': claims.get(verdict.get('claim_id')), 'label': verdict.get('label'),
                                       'explanation': verdict.get('explanation')}
                                      for verdict in detail.get('verdicts') or [] if verdict.get('label') != 'match']}
    return {'issues': data['issues'], 'details': details}


def overview(run):
    """회의·작성용 축약 자료. 원문 카드·장부는 조사·검증 단계에만 전달한다."""
    return {key: value for key, value in material(run).items()
            if key not in ('source_cards', 'fact_ledger', 'note_facts')}


def current_reports(reports):
    corrected, kept = set(), []
    for report in reversed(reports):
        workers = report.get('worker_reports')
        if workers is not None:
            remaining = [worker for worker in workers if worker['agent_id'] not in corrected]
            corrected |= {worker['agent_id'] for worker in workers if worker.get('correction')}
            if not remaining:
                continue
            report = {**report, 'worker_reports': remaining}
        kept.append(report)
    return kept[::-1]


def material(run):
    """실제 산출물과 인용된 원문을 전달하며 전달 범위가 잘린 경우 명시한다."""
    cards, clipped = [], False
    for key, items in run.evidences.items():
        used = {eid for finding in run.findings.get(key, []) for eid in finding.get('evidence_ids', [])}
        for finding in run.findings.get(key, []):
            text = ' '.join([finding.get('summary', ''), *finding.get('limitations', [])])
            used.update(re.findall(r'(?<![A-Za-z0-9_.])S\d+(?![A-Za-z0-9_])', text))
        for item in items:
            if item['evidence_id'] not in used:
                continue
            text = item.get('text', '')
            clipped |= len(text) > 5000
            cards.append({'id': f"{key}.{item['evidence_id']}", 'target_key': key,
                          'source_file': item['source_file'], 'chunk_id': item['chunk_id'],
                          'source_xpath': item.get('source_xpath'), 'pdf_page': item.get('pdf_page'),
                          'table_layout_version':item.get('table_layout_version'),
                          'table_structure_hash':item.get('table_structure_hash'),
                          'text': text[:5000], 'truncated': len(text) > 5000})
    return {'plans': run.plans,
            'findings': {key: [brief_finding(finding) for finding in findings]
                         for key, findings in run.findings.items()}, 'source_cards': cards,
            'fact_ledger':run.fact_ledger,'note_facts':run.note_facts,
            'verification': brief_verification(run.verification),
            'source_text_truncated': clipped, 'human_feedback': human_feedback(run)[-4:],
            'department_reports': current_reports(run.department_reports)[-4:],
            'correction_requests': run.correction_requests[-30:]}


async def planning(backend, run):
    """다섯 AI가 전체 회의에서 의견을 공유하고 B가 계획을 작성한다."""
    team = runtime_for(backend, run)
    previous = next((m for m in reversed(run.meetings)
                     if m.get('phase') == 'planning' and m.get('revision') == run.revision), None)
    discussion = previous or await optional_reply(team, 'planning', lambda: team.meeting('planning', {
        'request': run.request.request, 'targets': [t.model_dump() for t in run.request.targets],
        'feedback': human_feedback(run)[-4:]}))
    reuse_plan = bool(run.resume_status=='planning' and run.plans and
                      not run.guard_retries.get(f'r{run.revision}:plan'))
    selected = ([] if reuse_plan else await team.task('B', 'select_scope', lambda: backend._select_scope_tools(run),
                               {'request': run.request.request}))
    backend.planning_material = {'discussion': discussion, 'feedback': human_feedback(run)[-4:], 'only_subtopics': selected}
    plans = (run.plans if reuse_plan else
             await team.task('B', 'build_plan', lambda: backend._plan_tools(run), backend.planning_material))
    run.plans = plans
    backend.emit('checkpoint_saved', unit='research_plan')
    if run.token_budget is not None:
        from .token_budget import workload_plan
        seed = workload_plan(run.request.max_total_tokens, plans)
        budget = getattr(backend, 'budget', None)
        proposal = await team.task('B', 'allocate_token_budget',
            lambda: backend._allocate_budget_tools(run, plans),
            {'plans': plans, 'budget_proposal': seed.model_dump(mode='json'),
             'budget_constraints': {'total': run.request.max_total_tokens, 'final_minimum': seed.final_verification_tokens,
                 'e_minimum_allocation':170000+run.request.max_total_tokens-500000 if run.request.max_total_tokens>500000 else seed.final_verification_tokens},
             'spent_by_agent': budget.summary().get('by_agent', {}) if budget else {}})
        if proposal.proposed_by != 'B':
            from .token_budget import BudgetPlanError
            raise BudgetPlanError('B의 정식 배분안이 아닙니다.')
        previous = run.token_budget
        run.token_budget = proposal
        try:
            if budget is not None:
                budget.apply_plan(proposal)
        except Exception:
            run.token_budget = previous
            raise
        run.token_budget_history.append({'revision':run.revision, 'plan': proposal.model_dump(mode='json')})
        backend.emit('token_budget_proposed', plan=proposal.model_dump(mode='json'))
    return plans


async def collecting(backend, run, selected):
    """같은 승인 주제를 C는 숫자, D는 설명 질문으로 나누어 중복 실행 없이 조사한다."""
    team = runtime_for(backend, run)
    reports = []
    correcting = bool(run.guard_retries.get(f'r{run.revision}:collection') and run.verification
                      and any(issue.severity == 'blocking' for issue in run.verification.issues))
    reported = {worker['agent_id'] for report in run.department_reports for worker in report.get('worker_reports', [])}
    from .token_budget import AgentBudgetExceeded
    for aid, kind in [('C', 'numeric'), ('D', 'document')]:
        chosen = selected_for_kind(run, selected, kind)
        # Guard가 부서 보고만 바로잡으라고 되돌린 경우에는 완료한 도구 조사를 다시 하지 않는다.
        # 실제 미완료 질문(retryable)이 있을 때만 해당 담당자의 조회를 유지한다.
        if correcting and aid in reported:
            retryable = any(question.get('retryable') and question.get('task_kind') == kind
                            for findings in run.findings.values() for finding in findings
                            for question in finding.get('question_results', []))
            assigned = any(aid in issue.responsible_agents for issue in run.verification.issues)
            if not retryable and not assigned:
                chosen = {}
        if not chosen:
            backend.emit('research_skipped', agent_id=aid, task_kind=kind,
                         reason='해당 담당자가 보완할 미완료 질문이나 수치 불일치가 없습니다.')
            if not (correcting and aid in reported):
                continue
        try:
            if chosen:
                await team.task(aid, f'{kind}_research_round_{run.research_round}',
                                lambda: backend._collect_tools(run, chosen),
                                {'selected': chosen, 'task_kind': kind, 'recent_meeting': run.meetings[-1:]})
            correction = {'correction_request': '정정된 보고를 작성한다. 검증이 되돌린 상태이므로 이전 보고의 틀린 부분을 현재 자료로 바로잡아 전체 보고를 다시 작성한다.'} if correcting else {}
            report = await optional_reply(team, 'research_report',
                                          lambda: team.note(aid, 'research_report', {'task_kind': kind, **correction, **material(run)}))
            if report is None:
                continue
            if correcting and '정정된 보고' not in report.get('speech', ''):
                # 보고서 본문이 아니라 부서 산출물의 성격을 기록해, 재조회 없이 정정만 했음을 추적한다.
                report = {**report, 'speech': f"정정된 보고: {report.get('speech', '')}"}
        except AgentBudgetExceeded:
            # 확인한 값은 유지하고 미완료 질문을 완료로 꾸미거나 타인의 몫을 빌리지 않는다.
            for key, findings in run.findings.items():
                for finding in findings:
                    if finding['subtopic_id'] not in chosen.get(key, []):
                        continue
                    for q in finding.get('question_results', []):
                        if q.get('status') != 'draft' and (q.get('task_kind')=='numeric') == (aid=='C'):
                            q.update(retryable=False, stop_reason='budget_exceeded')
            backend.emit('agent_budget_limited', agent_id=aid, task_kind=kind)
            report = {'speech': f'{aid} 배정 예산으로 추가 모델 보고를 완료하지 못했습니다. 저장된 결과만 사용합니다.',
                      'questions': [], 'evidence_ids': []}
        reports.append({'agent_id': aid, 'task_kind': kind, **report,
                        **({'correction': True} if correcting else {})})
    run.department_reports.append({'agent_id': 'C', 'revision': run.revision,
                                   'round': run.research_round, 'worker_reports': reports})


async def verifying(backend, run, final):
    """E가 기존 수치 검사를 실행하고 별도 의미 검토 결과와 함께 기록한다."""
    from .service import audit_links
    team = runtime_for(backend, run)
    result = await team.task('E', 'verify_report' if final else 'verify_findings',
                             lambda: backend._verify_numbers(run, final=final),
                             {'drafts': run.drafts if final else {}, 'approved_plans': run.plans})
    result.issues.extend(audit_links(run))
    from .research_budget import deferred_issues
    result.issues.extend(deferred_issues(run))
    if run.request.agent_guard_enabled:
        base = material(run)
        data = {**base, 'drafts': run.drafts if final else {},
                'verification': None, 'previous_round_verification': base['verification'],
                'numeric_verification': result.model_dump(mode='json'),
                'non_searchable_issue_codes': sorted(NON_SEARCH_CODES),
                'document_retryable_topics': selected_for_kind(run,
                    {key: [f['subtopic_id'] for f in items] for key, items in run.findings.items()}, 'document'),
                'review_rule': '실제 오류·필수 누락은 issues에 기록한다. 미지원·DB 미적재·사람 검토 경고는 '
                    '문서 재검색으로 해결되지 않는다. 완료 또는 반복 종료 질문을 다시 검색하도록 지시하지 않는다. '
                    '보완 가능한 미완료 질문이 있을 때만 retryable=true로 한다. 단순 권고·불확실성은 경고로 남긴다. '
                    'responsible_agents에 수정 담당 B·C·D·E·F를 지정하고, 수치 오류는 check_kind=numeric, '
                    'numeric_check에 item,value_text,unit,year,scope,operation,statement_type,value_role,text,evidence_ids를 기록한다. '
                    '산술·단위는 코드가 재검증하고 E는 근거의 의미·설명 과장을 검토한다. '
                    'category는 실제 불일치 actual_error, 자료 부족 missing_data, 기능 미지원 unsupported, '
                    '기준 불명확 unclear_basis, 해석 검토 review_required로 구분한다. subject에 해당 항목명을 적는다. '
                    '검증 불가를 숫자가 틀렸다는 의미로 표현하거나 검증 완료로 바꾸지 않는다. '
                    '선택 설명 질문이 미완료라는 이유만으로 실제 오류라고 판정하지 않는다. '
                    '표 헤더·단위·열 의미를 확인하지 못하면 원문 오류로 단정하지 않고 기준 불명확으로 남긴다.',
                'required_research_topics':run.request.required_research_topics,
                'required_verification_items':run.request.required_verification_items}
        if run.token_budget is not None and run.request.mode=='live':
            from .verification_efficiency import review_in_units
            review = await optional_reply(team, 'guard_report' if final else 'guard_collection',
                                          lambda: review_in_units(team,run,'guard_report' if final else 'guard_collection',data,backend))
        else:
            review = await optional_reply(team, 'guard_report' if final else 'guard_collection',
                                          lambda: team.review('E', 'guard_report' if final else 'guard_collection', data))
        if review is None:
            result.issues.append(review_unavailable())
            review = {'issues': []}
        from .numeric_review import adjudicate, is_numeric_objection
        numeric_stores = {}
        if any(is_numeric_objection(Issue.model_validate(i)) for i in review.get('issues', [])):
            for target in run.request.targets:
                data_source = await backend.prepare(target) if hasattr(backend, 'prepare') else None
                if data_source is not None:
                    store = data_source.account_store
                    numeric_stores[target.key] = store.for_receipt(target.rcept_no) if hasattr(store, 'for_receipt') else store
        review = adjudicate(run, review, numeric_stores)
        result.details['guard_llm'] = review
        coverage = getattr(team, 'context_coverage', {}).get(('E', 'guard_report' if final else 'guard_collection'), {})
        result.details['context_coverage'] = coverage
        partial = coverage.get('source_text_truncated')
        if not (run.token_budget is not None and run.request.mode=='live'):
            partial = partial or data['source_text_truncated']
        if partial:
            result.issues.append(Issue(code='source_review_partial', detail='일부 원문·초안이 전달 범위에서 제외되어 추가 검토가 필요합니다.'))
    result.issues = list({i.model_dump_json(): i for i in result.issues}.values())
    return result


async def writing(backend, run):
    """F가 초안을 작성·편집하고 E의 별도 Guard 검토를 기다린다."""
    team = runtime_for(backend, run)
    drafts = await team.task('F', 'write_report', lambda: backend._write_tools(run), material(run))
    try:
        report = await optional_reply(team, 'writing_report',
                                      lambda: team.note('F', 'writing_report', {**material(run), 'drafts': drafts}))
        if report is None:
            return drafts
    except AgentBudgetExceeded:
        backend.emit('agent_budget_limited', agent_id='F', task_kind='writing_report')
        report = {'speech':'F의 추가 보고 예산이 부족합니다. 저장한 초안은 E가 별도로 검증해야 합니다.',
                  'questions':[], 'evidence_ids':[]}
    run.department_reports.append({'agent_id': 'F', 'revision': run.revision,
                                   'round': run.research_round, **report})
    return drafts


async def meeting(backend, run, stage):
    """다섯 명이 검증 결과를 공유하고 B가 승인 범위 내 보완 과제를 제안한다."""
    team = runtime_for(backend, run)
    previous = next((m for m in reversed(run.meetings)
                     if m.get('phase') == stage and m.get('revision') == run.revision
                     and m.get('research_round') == run.research_round), None)
    try:
        discussion = previous or await team.meeting(stage, overview(run))
        decision = await team.review('B', 'meeting_research_recommendations',
                                     {**overview(run), 'discussion': discussion})
        return [Issue.model_validate(i) for i in decision['issues']]
    except (OrganizationPermissionError, OutputParseError, ValidationError) as exc:
        backend.emit('meeting_failed', phase=stage, error_type=type(exc).__name__)
        return [Issue(code='meeting_unavailable', category='review_required',
                      detail='회의 AI의 답변을 처리하지 못해 회의 권고 없이 진행했습니다.')]


REVISED_MARK = '[보고서에 반영함·재검토 전]'
PARTLY_REVISED_MARK = '[일부만 반영함·재검토 전]'


async def revising(backend, run, verification):
    team = runtime_for(backend, run)
    review, marks = (verification.details.get('guard_llm') or {}).get('issues', []), {}
    for target in run.request.targets:
        issues = [issue for issue in review if issue.get('found_in') != 'agent_statement'
                  and issue.get('target_key') in (None, '', target.key)]
        if not issues or target.key not in run.report_checks:
            continue
        try:
            outcome = await optional_reply(team, 'revise_report', lambda: team.task(
                'F', 'revise_report', lambda: backend._revise_tools(run, target, issues)))
        except BudgetExceeded:
            break
        if outcome is None:
            continue
        applied, rejected = outcome
        team.emit('review_applied', target_key=target.key, applied=applied, rejected=rejected)
        dropped = {item['issue'] for item in rejected}
        for number in {item['issue'] for item in applied}:
            issue = issues[number - 1]
            marks[issue['code'], issue['detail']] = PARTLY_REVISED_MARK if number in dropped else REVISED_MARK
    verification.issues = [issue.model_copy(update={'detail': f'{marks[issue.code, issue.detail]} {issue.detail}'})
                           if (issue.code, issue.detail) in marks else issue for issue in verification.issues]
