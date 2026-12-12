"""구성원의 실제 업무 산출물을 부서장 취합과 다음 부서 입력으로 연결한다."""
from __future__ import annotations

from .agents import AgentRuntime, ARTIFACT_RULE
from .models import Issue, Verification
from .retry_policy import selected_for_kind, NON_SEARCH_CODES


def runtime_for(backend, run):
    """한 실행의 부서들이 같은 조직·기억·예산을 공유한다."""
    runtime = getattr(backend, 'runtime', None)
    if runtime is None or runtime.run is not run:
        runtime = AgentRuntime(run, getattr(backend, 'emit', lambda *a, **k: None), getattr(backend, 'budget', None))
        backend.runtime = runtime
    return runtime


# AI 발언 입력에는 원문 위치(sources)를 넣지 않는다. 같은 근거가 source_cards에 원문과 함께 한 번 들어간다.
# 검색 기록·시도 기록·재질문 문구는 조사 도구 내부 상태라 발언 판단에 필요 없다.
MEETING_OMIT = frozenset({'sources', 'search_memory', 'attempts', 'component_status', 'retry_question'})


def brief_finding(finding: dict) -> dict:
    """요약·숫자·설명·근거 ID·한계는 남기고 중복·내부 기록만 뺀 사본을 만든다."""
    out = {k: v for k, v in finding.items() if k not in MEETING_OMIT}
    if 'question_results' in finding:
        out['question_results'] = [{k: v for k, v in q.items() if k not in MEETING_OMIT}
                                   for q in finding.get('question_results') or []]
    return out


def brief_verification(verification: Verification | None) -> dict | None:
    """issues 전체와 일치하지 않은 판정만 남기고, 일치한 판정은 개수만 남긴다.

    전체 결과는 run.verification과 화면 기록에 그대로 남는다. 줄어드는 것은 AI가 읽는 입력뿐이다.
    """
    if verification is None:
        return None
    details = {}
    for key, value in verification.details.items():
        if isinstance(value, dict) and 'verdicts' in value:
            claims = {c['id']: c for c in value.get('claims') or []}
            verdicts = value.get('verdicts') or []
            details[key] = {
                'summary': value.get('summary'), 'coverage': value.get('coverage'),
                'errors': value.get('errors') or [], 'warnings': value.get('warnings') or [],
                'not_matched': [{'claim_id': v['claim_id'], 'item': claims.get(v['claim_id'], {}).get('item'),
                                 'text': claims.get(v['claim_id'], {}).get('text'), 'label': v['label'],
                                 'reason_code': v.get('reason_code'), 'explanation': v.get('explanation')}
                                for v in verdicts if v['label'] != 'match'],
                'matched_count': sum(v['label'] == 'match' for v in verdicts)}
        elif isinstance(value, dict) and value.get('method') == 'provenance':
            # 출처 대조 결과는 이미 요약 형태다. 큰 사실 장부·주석 사실만 뺀다(별도 입력으로 들어간다).
            details[key] = {k: v for k, v in value.items() if k not in ('fact_ledger', 'note_facts')}
        elif not isinstance(value, (dict, list)):
            details[key] = value  # 모의 실행 표시 같은 짧은 값
    return {'issues': [i.model_dump(mode='json') for i in verification.issues], 'details': details}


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
                          'table_layout_version':item.get('table_layout_version'),
                          'table_structure_hash':item.get('table_structure_hash'),
                          'text': text[:5000], 'truncated': len(text) > 5000})
    findings = {key: [brief_finding(f) for f in items] for key, items in run.findings.items()}
    if run.request.number_mode == 'cards':
        # 카드 경로: 루프 내부 한계·원값 요약 대신 카드 기준 요약·한계를 준다 (설계 22장)
        from .card_report import review_findings
        findings = {key: review_findings(run, key, items) for key, items in findings.items()}
    return {'plans': run.plans, 'source_cards': cards,
            'findings': findings,
            'fact_ledger':run.fact_ledger,'note_facts':run.note_facts,
            'verification': brief_verification(run.verification),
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
        chosen = selected_for_kind(run, selected, kind)
        if not chosen:
            backend.emit('research_skipped', agent_id=aid, task_kind=kind, reason='해당 담당자가 보완할 미완료 질문이나 수치 불일치가 없습니다.')
            continue
        await team.task(aid, f'{kind}_research_round_{run.research_round}',
                        lambda: backend._collect_tools(run, chosen),
                        {'selected': chosen, 'task_kind': kind, 'recent_meeting': run.meetings[-1:]})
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
        base = material(run)
        current = [r for r in run.department_reports
                   if (r.get('revision'), r.get('round')) == (run.revision, run.research_round)]
        data = {**base, 'drafts': run.drafts if final else {},
                # 지난 회차 보고는 재시도로 바뀌지 않는다. 이번 회차 보고와 나누어 옛 문구를 막지 않게 한다.
                'department_reports': current,
                'previous_round_reports': [r for r in base['department_reports'] if r not in current],
                # 이번 회차 판정은 numeric_verification뿐이다. 재시도 중이면 run.verification은 이전 회차 결과다.
                'verification': None,
                'previous_round_verification': base['verification'],
                'numeric_verification': brief_verification(result),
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
                    'numeric_verification만 이번 회차 결과다. previous_round_verification과 human_feedback의 '
                    '보완 요청은 이전 회차 기록이므로 이번 결과에 없는 오류를 issues로 옮기지 않는다. '
                    'previous_round_reports도 이전 회차 기록이다. ' + ARTIFACT_RULE,
                'required_research_topics':run.request.required_research_topics,
                'required_verification_items':run.request.required_verification_items}
        if run.request.number_mode == 'cards':
            # E에게는 카드 번호 대신 값이 채워진 초안과 카드 표를 준다. 해시 ID 사실 장부는 빼서 두 번호 체계가 섞이지 않게 한다.
            from .card_report import review_material
            cards = review_material(run)
            data.pop('fact_ledger', None)
            data['fact_cards'] = cards['fact_cards']
            # 수집 결과 요약도 같은 규칙으로 렌더링되므로 Guard ②에도 표기 규칙을 준다 (실행 46c85555)
            data['display_rules'] = cards['display_rules']
            if final:
                data['drafts'] = cards['drafts']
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
