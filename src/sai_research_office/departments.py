"""구성원의 실제 업무 산출물을 부서장 취합과 다음 부서 입력으로 연결한다."""
from __future__ import annotations

from .agents import AgentRuntime
from .models import Issue, Verification


def runtime_for(backend, run):
    """한 실행의 부서들이 같은 조직·기억·예산을 공유한다."""
    runtime = getattr(backend, 'runtime', None)
    if runtime is None or runtime.run is not run:
        runtime = AgentRuntime(run, getattr(backend, 'emit', lambda *a, **k: None), getattr(backend, 'budget', None))
        backend.runtime = runtime
    return runtime


def material(run):
    """실제 산출물과 인용된 원문을 전달하며 전달 범위가 잘린 경우 명시한다."""
    cards, clipped = [], False
    for key, items in run.evidences.items():
        used = {eid for finding in run.findings.get(key, []) for eid in finding.get('evidence_ids', [])}
        for item in items:
            if item['evidence_id'] not in used:
                continue
            text = item.get('text', '')
            clipped |= len(text) > 5000
            cards.append({'id': f"{key}.{item['evidence_id']}", 'target_key': key,
                          'source_file': item['source_file'], 'chunk_id': item['chunk_id'],
                          'source_xpath': item.get('source_xpath'), 'pdf_page': item.get('pdf_page'),
                          'text': text[:5000], 'truncated': len(text) > 5000})
    return {'plans': run.plans, 'findings': run.findings, 'source_cards': cards,
            'verification': run.verification.model_dump(mode='json') if run.verification else None,
            'source_text_truncated': clipped, 'human_feedback': run.feedback[-4:],
            'department_reports': run.department_reports[-4:]}


async def planning(backend, run):
    """다섯 AI가 전체 회의에서 의견을 공유하고 B가 계획을 작성한다."""
    team = runtime_for(backend, run)
    discussion = await team.meeting('planning', {'request': run.request.request,
        'targets': [t.model_dump() for t in run.request.targets], 'feedback': run.feedback[-4:]})
    selected = await team.task('B', 'select_scope', lambda: backend._select_scope_tools(run),
                               {'request': run.request.request})
    backend.planning_material = {'discussion': discussion, 'feedback': run.feedback[-4:], 'only_subtopics': selected}
    return await team.task('B', 'build_plan', lambda: backend._plan_tools(run), backend.planning_material)


async def collecting(backend, run, selected):
    """같은 승인 주제를 C는 숫자, D는 설명 질문으로 나누어 중복 실행 없이 조사한다."""
    team = runtime_for(backend, run)
    reports = []
    for aid, kind in [('C', 'numeric'), ('D', 'document')]:
        await team.task(aid, f'{kind}_research_round_{run.research_round}',
                        lambda: backend._collect_tools(run, selected),
                        {'selected': selected, 'task_kind': kind, 'recent_meeting': run.meetings[-1:]})
        report = await team.note(aid, 'research_report', {'task_kind': kind, **material(run)})
        reports.append({'agent_id': aid, 'task_kind': kind, **report})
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
        data = {**material(run), 'drafts': run.drafts if final else {},
                'numeric_verification': result.model_dump(mode='json'),
                'review_rule': '실제 오류·필수 누락은 issues에 기록하고 단순 권고와 불확실성은 speech에 구분한다.'}
        review = await team.review('E', 'guard_report' if final else 'guard_collection', data)
        result.details['guard_llm'] = review
        if data['source_text_truncated']:
            result.issues.append(Issue(code='source_review_partial', detail='일부 긴 원문은 앞부분만 전달되어 추가 원문 검토가 필요합니다.'))
    result.issues = list({i.model_dump_json(): i for i in result.issues}.values())
    return result


async def writing(backend, run):
    """F가 초안을 작성·편집하고 E의 별도 Guard 검토를 기다린다."""
    team = runtime_for(backend, run)
    drafts = await team.task('F', 'write_report', lambda: backend._write_tools(run), material(run))
    report = await team.note('F', 'writing_report', {**material(run), 'drafts': drafts})
    run.department_reports.append({'agent_id': 'F', 'revision': run.revision,
                                   'round': run.research_round, **report})
    return drafts


async def meeting(backend, run, stage):
    """다섯 명이 검증 결과를 공유하고 B가 승인 범위 내 보완 과제를 제안한다."""
    team = runtime_for(backend, run)
    discussion = await team.meeting(stage, material(run))
    decision = await team.review('B', 'meeting_research_recommendations',
                                {**material(run), 'discussion': discussion})
    return [Issue.model_validate(i) for i in decision['issues']]
