"""구성원의 실제 업무 산출물을 부서장 취합과 다음 부서 입력으로 연결한다."""
from __future__ import annotations

import re

from pydantic import ValidationError

from ai_world.aiworld24.organization_engine import OrganizationPermissionError
from fin_research.llm.budget import BudgetExceeded
from fin_research.llm.output_parser import OutputParseError
from .agents import AgentRuntime
from .models import Issue, Verification
from .retry_policy import selected_for_kind, NON_SEARCH_CODES


def runtime_for(backend, run):
    """한 실행의 부서들이 같은 조직·기억·예산을 공유한다."""
    runtime = getattr(backend, 'runtime', None)
    if runtime is None or runtime.run is not run:
        runtime = AgentRuntime(run, getattr(backend, 'emit', lambda *a, **k: None), getattr(backend, 'budget', None))
        backend.runtime = runtime
    return runtime


async def optional_reply(team, phase, call):
    """AI의 발언·검토는 의견이다. 형식이 깨졌거나 승인 범위를 벗어난 답은 버리고 None을 돌려 실행을 계속한다.

    통신 장애·예산 초과는 여기서 처리하지 않는다.
    """
    try:
        return await call()
    except (OrganizationPermissionError, OutputParseError, ValidationError) as exc:
        team.emit('agent_reply_skipped', phase=phase, error_type=type(exc).__name__)
        return None


def review_unavailable():
    """AI 검토를 건너뛴 사실은 사람이 최종 승인 전에 볼 수 있게 경고로 남긴다."""
    return Issue(code='review_unavailable', category='review_required',
                 detail='검증 AI의 답변을 처리하지 못해 AI 의미 검토 없이 진행했습니다. 사람이 직접 확인해야 합니다.')


def material(run):
    """실제 산출물과 인용된 원문을 전달하며 전달 범위가 잘린 경우 명시한다."""
    cards, clipped = [], False
    for key, items in run.evidences.items():
        used = {eid for finding in run.findings.get(key, []) for eid in finding.get('evidence_ids', [])}
        # 보류 사유에만 언급한 근거도 보낸다. 빠지면 검토자가 장부에 없는 번호로 판단한다.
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
            'findings': {key: [brief_finding(f) for f in items] for key, items in run.findings.items()},
            'source_cards': cards,
            'fact_ledger': {key: [{k: v for k, v in fact.items() if k not in ('context', 'sources')} for fact in facts]
                            for key, facts in run.fact_ledger.items()},
            'note_facts':run.note_facts,
            'verification': brief_verification(run.verification),
            'source_text_truncated': clipped, 'human_feedback': run.feedback[-4:],
            'department_reports': current_reports(run.department_reports)[-4:]}


def overview(run):
    """회의·작성 보고용 요약. 원문과 수치 장부는 조사·검증 담당에게만 필요하다."""
    return {k: v for k, v in material(run).items() if k not in ('source_cards', 'fact_ledger', 'note_facts')}


def brief_finding(finding):
    """AI 호출마다 보내는 자료라 중복을 뺀다. 원문은 source_cards에 있고 검색 이력은 판단에 쓰지 않는다."""
    return {**{k: finding.get(k) for k in ('subtopic_id', 'status', 'summary', 'evidence_ids', 'limitations')},
            'question_results': [{**{k: q.get(k) for k in ('question', 'status', 'stop_reason', 'task_kind')},
                                  'numbers': [{k: n.get(k) for k in ('metric', 'value', 'unit', 'source_ids')}
                                              for n in q.get('numbers', [])]}
                                 for q in finding.get('question_results', [])]}


def brief_verification(verification):
    """지적 사항과 일치하지 않은 주장만 남긴다. 일치한 주장과 장부 사본은 크기만 키운다."""
    if verification is None:
        return None
    data = verification.model_dump(mode='json')
    details = {}
    for key, detail in data['details'].items():
        if key == 'guard_llm' or not isinstance(detail, dict):  # LLM 지적은 issues에 이미 있다
            continue
        claims = {c.get('id'): c.get('text') for c in detail.get('claims') or []}
        details[key] = {**{k: detail.get(k) for k in ('summary', 'coverage', 'errors', 'warnings')},
                        'unmatched': [{'text': claims.get(v.get('claim_id')), 'label': v.get('label'),
                                       'explanation': v.get('explanation')}
                                      for v in detail.get('verdicts') or [] if v.get('label') != 'match']}
    return {'issues': data['issues'], 'details': details}


def current_reports(reports):
    """담당자가 정정 보고를 냈으면 그 담당자의 이전 보고는 전달하지 않는다. 고친 문장이 계속 오류로 잡히지 않게 한다."""
    corrected, kept = set(), []
    for report in reversed(reports):
        workers = report.get('worker_reports')
        if workers is not None:
            remaining = [w for w in workers if w['agent_id'] not in corrected]
            corrected |= {w['agent_id'] for w in workers if w.get('correction')}
            if not remaining:
                continue
            report = {**report, 'worker_reports': remaining}
        kept.append(report)
    return kept[::-1]


async def planning(backend, run):
    """다섯 AI가 전체 회의에서 의견을 공유하고 B가 계획을 작성한다."""
    team = runtime_for(backend, run)
    discussion = await optional_reply(team, 'planning', lambda: team.meeting('planning', {'request': run.request.request,
        'targets': [t.model_dump() for t in run.request.targets], 'feedback': run.feedback[-4:]}))
    selected = await team.task('B', 'select_scope', lambda: backend._select_scope_tools(run),
                               {'request': run.request.request})
    backend.planning_material = {'discussion': discussion, 'feedback': run.feedback[-4:], 'only_subtopics': selected}
    return await team.task('B', 'build_plan', lambda: backend._plan_tools(run), backend.planning_material)


async def collecting(backend, run, selected):
    """같은 승인 주제를 C는 숫자, D는 설명 질문으로 나누어 중복 실행 없이 조사한다."""
    team = runtime_for(backend, run)
    reports = []
    # Guard가 되돌린 경우에는 다시 조회할 것이 없는 담당자도 보고를 고쳐 써야 지적이 해소된다.
    correcting = bool(run.guard_retries.get(f'r{run.revision}:collection') and run.verification
                      and any(i.severity == 'blocking' for i in run.verification.issues))
    reported = {w['agent_id'] for r in run.department_reports for w in r.get('worker_reports', [])}
    for aid, kind in [('C', 'numeric'), ('D', 'document')]:
        chosen = selected_for_kind(run, selected, kind)
        if chosen:
            await team.task(aid, f'{kind}_research_round_{run.research_round}',
                            lambda: backend._collect_tools(run, chosen),
                            {'selected': chosen, 'task_kind': kind, 'recent_meeting': run.meetings[-1:]})
        else:
            backend.emit('research_skipped', agent_id=aid, task_kind=kind, reason='해당 담당자가 보완할 미완료 질문이나 수치 불일치가 없습니다.')
            if not (correcting and aid in reported):
                continue
        request = {'correction_request': '검증이 되돌린 상태다. human_feedback의 지적 중 이전 보고에서 틀린 부분을 '
                                         '현재 자료에 맞게 바로잡아 전체 보고를 다시 작성한다.'} if correcting else {}
        report = await optional_reply(team, 'research_report',
            lambda: team.note(aid, 'research_report', {'task_kind': kind, **request, **material(run)}))
        if report is None:
            continue
        reports.append({'agent_id': aid, 'task_kind': kind, **report, **({'correction': True} if correcting else {})})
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
    if run.request.agent_guard_enabled:
        base = material(run)
        data = {**base, 'drafts': run.drafts if final else {},
                # 이번 회차 판정은 numeric_verification뿐이다. 재시도 중이면 run.verification은 이전 회차 결과다.
                'verification': None,
                'previous_round_verification': base['verification'],
                'numeric_verification': brief_verification(result),
                **({'appended_after_review': '검증 지적 전체는 검토 후 보고서 끝의 "검증 결과와 한계" 절에 코드가 붙인다.'} if final else {}),
                'non_searchable_issue_codes': sorted(NON_SEARCH_CODES),
                'document_retryable_topics': selected_for_kind(run,
                    {key: [f['subtopic_id'] for f in items] for key, items in run.findings.items()}, 'document'),
                'review_rule': '실제 오류·필수 누락은 issues에 기록한다. 미지원·DB 미적재·사람 검토 경고는 '
                    '문서 재검색으로 해결되지 않는다. 완료 또는 반복 종료 질문을 다시 검색하도록 지시하지 않는다. '
                    '보완 가능한 미완료 질문이 있을 때만 retryable=true로 한다. 단순 권고·불확실성은 경고로 남긴다. '
                    'category는 실제 불일치 actual_error, 자료 부족 missing_data, 기능 미지원 unsupported, '
                    '기준 불명확 unclear_basis, 해석 검토 review_required로 구분한다. subject에 해당 항목명을 적는다. '
                    '검증 불가를 숫자가 틀렸다는 의미로 표현하거나 검증 완료로 바꾸지 않는다. '
                    '선택 설명 질문이 미완료라는 이유만으로 실제 오류라고 판정하지 않는다. '
                    '표 헤더·단위·열 의미를 확인하지 못하면 원문 오류로 단정하지 않고 기준 불명확으로 남긴다. '
                    'human_feedback의 이전 지적은 현재 자료에서 다시 확인하고, 이미 정정됐으면 issues에 넣지 않는다. '
                    '구성원 발언이나 부서 보고에만 있는 실수는 found_in=agent_statement로 표시한다. '
                    '같은 실수가 findings·fact_ledger·drafts에도 있으면 found_in=artifact로 한다.'
                    ' numeric_verification만 이번 회차 결과다. previous_round_verification과 human_feedback의 '
                    '보완 요청은 이전 회차 기록이므로 이번 결과에 없는 오류를 issues로 옮기지 않는다.',
                'required_research_topics':run.request.required_research_topics,
                'required_verification_items':run.request.required_verification_items}
        phase = 'guard_report' if final else 'guard_collection'
        review = await optional_reply(team, phase, lambda: team.review('E', phase, data))
        if review is None:
            result.issues.append(review_unavailable())
        else:
            result.details['guard_llm'] = review
        if data['source_text_truncated']:
            result.issues.append(Issue(code='source_review_partial', detail='일부 긴 원문은 앞부분만 전달되어 추가 원문 검토가 필요합니다.'))
    result.issues = list({i.model_dump_json(): i for i in result.issues}.values())
    return result


async def writing(backend, run):
    """F가 초안을 작성·편집하고 E의 별도 Guard 검토를 기다린다."""
    team = runtime_for(backend, run)
    # 작성 모델은 절마다 필요한 조사 결과를 따로 받는다. 여기 담은 자료는 모든 호출에 반복되므로 작게 둔다.
    fixes = [i.model_dump(mode='json') for i in (run.verification.issues if run.verification else [])
             if i.severity == 'blocking' or i.retryable]
    drafts = await team.task('F', 'write_report', lambda: backend._write_tools(run),
                             {'plans': run.plans, 'verification_issues_to_fix': fixes})
    report = await optional_reply(team, 'writing_report',
        lambda: team.note('F', 'writing_report', {**overview(run), 'drafts': drafts}))
    if report is not None:
        run.department_reports.append({'agent_id': 'F', 'revision': run.revision,
                                       'round': run.research_round, **report})
    return drafts


REVISED_MARK = '[보고서에 반영함·재검토 전]'
PARTLY_REVISED_MARK = '[일부만 반영함·재검토 전]'  # 지적에 대한 수정 중 일부가 근거 확인을 통과하지 못함


async def revising(backend, run, verification):
    """E가 보고서에서 지적한 문제를 F가 한 번 고친다. 실패해도 검증을 통과한 보고서는 그대로 남는다."""
    team = runtime_for(backend, run)
    review = (verification.details.get('guard_llm') or {}).get('issues', [])
    marks = {}
    for target in run.request.targets:
        issues = [i for i in review if i.get('found_in') != 'agent_statement'
                  and i.get('target_key') in (None, '', target.key)]
        if not issues or target.key not in run.report_checks:
            continue
        try:
            outcome = await optional_reply(team, 'revise_report', lambda: team.task(
                'F', 'revise_report', lambda: backend._revise_tools(run, target, issues)))
        except BudgetExceeded as exc:
            team.emit('agent_reply_skipped', phase='revise_report', error_type=type(exc).__name__)
            break
        if outcome is None:
            continue
        applied, rejected = outcome
        team.emit('review_applied', target_key=target.key, applied=applied, rejected=rejected)
        dropped = {r['issue'] for r in rejected}
        for number in {a['issue'] for a in applied}:
            issue = issues[number - 1]
            marks[issue['code'], issue['detail']] = PARTLY_REVISED_MARK if number in dropped else REVISED_MARK
    verification.issues = [i.model_copy(update={'detail': f'{marks[i.code, i.detail]} {i.detail}'})
                           if (i.code, i.detail) in marks else i for i in verification.issues]


async def meeting(backend, run, stage):
    """다섯 명이 검증 결과를 공유하고 B가 승인 범위 내 보완 과제를 제안한다.

    회의는 권고 단계라 AI 답변을 처리하지 못하면 권고 없이 진행한다. Guard 검증은 그대로 적용된다.
    """
    team = runtime_for(backend, run)
    try:
        discussion = await team.meeting(stage, overview(run))
        decision = await team.review('B', 'meeting_research_recommendations',
                                    {**overview(run), 'discussion': discussion})
        return [Issue.model_validate(i) for i in decision['issues']]
    except (OrganizationPermissionError, OutputParseError, ValidationError) as exc:
        backend.emit('meeting_failed', phase=stage, error_type=type(exc).__name__)
        return [Issue(code='meeting_unavailable', category='review_required',
                      detail='회의 AI의 답변을 처리하지 못해 회의 권고 없이 진행했습니다.')]
