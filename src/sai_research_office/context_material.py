"""역할별로 필요한 자료만 전달한다. 원문·숫자는 조각내지 않고 생략 범위를 기록한다."""
from .feedback import human_feedback, automatic_feedback
import json
import re


def short_text(text, limit=600):
    """완전한 줄만 남긴다. 중간에서 잘린 숫자·표 행을 새로운 근거로 만들지 않는다."""
    lines, size = [], 0
    for line in str(text or '').splitlines():
        if size + len(line) > limit:
            continue
        lines.append(line)
        size += len(line) + 1
    return '\n'.join(lines)


def compact_issue(issue):
    """검토할 오류의 대상·위치·담당·분류를 남기고 과거 검증 자료의 중복을 제외한다."""
    return {k: issue.get(k) for k in ('code', 'category', 'severity', 'subject', 'location',
        'target_key', 'subtopic_ids', 'responsible_agents', 'retryable', 'detail') if issue.get(k) not in (None, '', [])}


def scope_plans(plans):
    """업무 명령과 기준을 유지하되 원문이나 이전 대화는 계획에 복사하지 않는다."""
    return {key: {k: plan.get(k) for k in ('company','corp_code','years','scope','objective','subtopics')}
            for key, plan in (plans or {}).items()}


def compact_verification(value):
    """정량 판정의 요약·범위·실패 항목을 전달하고 원문·숫자 장부 중복은 제거한다."""
    result = {'issues': [compact_issue(i) for i in value.get('issues', [])]}
    details = {}
    for key, info in value.get('details', {}).items():
        if key == 'guard_llm' or not isinstance(info, dict):
            continue
        claims = {c['id']: c for c in info.get('claims', [])}
        details[key] = {'summary': info.get('summary'), 'coverage': info.get('coverage'),
            'outcomes': [{'claim_id': v.get('claim_id'), 'item': claims.get(v.get('claim_id'),{}).get('item'),
                'label': v.get('label'), 'reason': v.get('explanation') if v.get('label') != 'match' else '',
                'text': claims.get(v.get('claim_id'),{}).get('text') if v.get('label') != 'match' else ''}
                for v in info.get('verdicts', []) if v.get('label') != 'match']}
    result['details'] = details
    return result


def narrative_only(text):
    """코드가 생성·검사한 표는 다시 LLM에 복사하지 않고 사람이 읽는 서술을 추린다."""
    lines, skip = [], False
    for line in text.splitlines():
        if line.startswith('## '):
            skip = line[3:].strip() in ('분석 범위','재무제표 원문','검증된 수치 장부')
        if not skip:
            lines.append(line)
    return '\n'.join(lines)


def for_agent(run, aid, phase, value):
    """현재 담당·단계의 투영본과 전달 범위를 만든다. 원래 실행 자료는 변경하지 않는다."""
    value = value or {}
    wrapped = value.get('material') if isinstance(value.get('material'), dict) else value
    plans = wrapped.get('plans') or value.get('plans') or run.plans
    slim = {}
    coverage = {'agent_id': aid, 'phase': phase, 'omitted_source_count': 0,
                'source_text_truncated': False, 'omitted_draft_count': 0}
    if phase in ('meeting','meeting_summary','meeting_reply','meeting_research_recommendations'):
        from .communication import meeting_packet
        packet = meeting_packet(run,aid,value)
        packet['human_feedback'] = human_feedback(run)[-2:]
        packet['assigned_corrections'] = [compact_issue(c['issue']) for c in run.correction_requests
            if c.get('revision')==run.revision and c.get('status')=='pending' and aid in c.get('responsible_agents',[])]
        return packet, coverage
    if aid=='E' and phase in ('guard_collection','guard_report') and 'review_packet' in value:
        # 별도 주제의 원문·과거 전체 검증 로그를 다시 합치지 않는다.
        packet = value['review_packet']
        coverage.update(packet.get('coverage',{}))
        coverage['source_text_truncated'] = bool(coverage['omitted_source_count'] or coverage['omitted_draft_count'])
        return {'review_packet':packet,'coverage_rule':'제공된 범위만 검토한다. 미제공 근거는 검증 완료로 표시하지 않는다.'}, coverage
    tool_task = phase.startswith(('numeric_research_round_', 'document_research_round_'))
    if phase in ('write_report', 'verify_report', 'verify_findings') or tool_task:
        # 작업별 본문 프롬프트가 원문/초안을 직접 전달한다. 시스템 지시에 재복사하지 않는다.
        slim = {'approved_scope': {k: {x:p.get(x) for x in ('company','years','scope','objective')}
                                  for k,p in plans.items()},
                'task': phase, 'rule': '다음 업무 메시지의 해당 절·질문 자료만 사용한다.'}
        if tool_task:
            slim['selected'] = value.get('selected', {})
            slim['task_kind'] = value.get('task_kind')
    else:
        slim['plans'] = scope_plans(plans)
        if aid == 'B' and (phase.startswith('meeting') or phase == 'meeting_research_recommendations'):
            slim['plans'] = {k:{'company':p.get('company'),'years':p.get('years'),'scope':p.get('scope'),
                'topics':[{'id':s['id'],'title':s.get('title')} for s in p.get('subtopics',[])]} for k,p in plans.items()}
        slim['request'] = wrapped.get('request', run.request.request)
        for key in ('selected', 'task_kind', 'only_subtopics', 'human_question', 'question',
                    'validation_stage', 'review_scope', 'collection_plan', 'review_rule',
                    'required_research_topics', 'required_verification_items', 'budget_proposal',
                    'budget_constraints', 'spent_by_agent', 'response_validation_feedback'):
            if key in value or key in wrapped:
                slim[key] = value.get(key, wrapped.get(key))
        if 'python_check_result' in value:
            slim['python_check_result'] = compact_verification(value['python_check_result'])
        if 'numeric_verification' in value:
            slim['numeric_verification'] = compact_verification(value['numeric_verification'])
        if phase not in ('allocate_token_budget', 'select_scope', 'build_plan', 'guard_plan'):
            slim['findings'] = {}
            for key, findings in run.findings.items():
                slim['findings'][key] = [{
                    'subtopic_id': f['subtopic_id'], 'status': f['status'],
                    'summary': short_text(f.get('summary',''), 160 if aid=='B' else 1600 if phase.startswith('guard_') else 1000),
                    'evidence_ids': f.get('evidence_ids', []),
                    'limitations': list(dict.fromkeys(f.get('limitations', [])))[:6]}
                    for f in findings]
            if aid in 'CEF':
                slim['fact_ledger'] = {key: [{k:f.get(k) for k in ('id','metric','label','value','unit','source_ids','subtopic_id')}
                    for f in facts] for key, facts in run.fact_ledger.items()}
            if aid == 'E':
                slim['note_facts'] = run.note_facts
            if run.verification and 'numeric_verification' not in value:
                slim['current_issues'] = [compact_issue(i.model_dump(mode='json')) for i in run.verification.issues]
                if aid == 'B':
                    slim['current_issues'] = [{k:i.get(k) for k in ('code','subject','severity','subtopic_ids','retryable')}
                                             for i in slim['current_issues']]
        if phase == 'guard_report' and aid == 'E':
            # 초안 전체를 검토하되 길어서 전달하지 못하면 통과로 가장하지 않는다.
            slim['drafts'] = {}
            for key, full_text in run.drafts.items():
                text = narrative_only(full_text) if run.token_budget else full_text
                if len(text) <= 26000:
                    slim['drafts'][key] = text
                else:
                    coverage['omitted_draft_count'] += 1
            if run.token_budget:
                coverage['code_checked_sections_not_resent'] = ['분석 범위','재무제표 원문','검증된 수치 장부']
                slim['findings'] = {key:[{'subtopic_id':f['subtopic_id'],'status':f['status'],
                    'evidence_ids':f.get('evidence_ids',[])} for f in values] for key,values in run.findings.items()}
                slim['fact_ledger'] = {key:[{k:f.get(k) for k in ('label','value','unit','source_ids')}
                    for f in values] for key,values in run.fact_ledger.items()}
                verified = {f['metric'] for values in run.fact_ledger.values() for f in values}
                slim['unverified_structured_numbers'] = [
                    {k:n.get(k) for k in ('metric','account_name','statement_type','value','unit','context','source_ids')}
                    for values in run.findings.values() for f in values for q in f.get('question_results',[])
                    for n in q.get('numbers',[]) if n['metric'] not in verified]
        if aid in 'CDE' and phase not in ('guard_plan','allocate_token_budget','select_scope','build_plan') and not phase.startswith('meeting'):
            candidates = wrapped.get('source_cards', [])
            if aid in 'DE':
                priority_text = json.dumps(wrapped.get('numeric_verification',{}).get('issues',[]),ensure_ascii=False)
                priority = set(re.findall(r'(?<!\w)S\d+', priority_text))
                candidates = sorted(candidates,key=lambda c:(c['id'].rsplit('.',1)[-1] not in priority,
                    c.get('source_file')=='fin.dart_financial_accounts'))
            source_limit = 5000 if aid == 'E' else 6000
            selected, size = [], 0
            for card in candidates:
                if aid == 'C' and card.get('source_file') != 'fin.dart_financial_accounts':
                    continue
                full = next((e for key, values in run.evidences.items() for e in values
                    if card.get('id') == key+'.'+e['evidence_id']), None)
                text = full.get('text', '') if full else card.get('text','')
                if len(selected) >= 12 or size + len(text) > source_limit:
                    coverage['omitted_source_count'] += 1
                    continue
                selected.append({**card, 'text': text, 'truncated': False})
                size += len(text)
            slim['source_cards'] = selected
        if 'transcript' in value:
            slim['transcript'] = [{k: row.get(k) for k in ('agent_id','questions','evidence_ids')}
                | {'speech': short_text(row.get('speech',''), 500)} for row in value['transcript'][-5:]]
    corrections = [t for t in run.correction_requests if t['revision']==run.revision and t['status']=='pending']
    slim['assigned_corrections'] = [{'id': t['id'], 'issue': compact_issue(t['issue'])}
        for t in corrections if aid in t['responsible_agents']]
    if phase in ('write_report','verify_report','verify_findings'):
        slim['assigned_corrections'] = [{'id':t['id'], 'code':t['issue']['code'], 'subject':t['issue'].get('subject')}
            for t in corrections if aid in t['responsible_agents']]
    slim['shared_correction_status'] = [{'id':t['id'],'owners':t['responsible_agents'],'code':t['issue']['code']}
        for t in corrections]
    slim['human_feedback'] = [short_text(x, 800) for x in human_feedback(run)[-2:]]
    if phase == 'writing_report':
        slim = {'report_outline': {k:re.findall(r'^#{1,3}\s+(.+)$', text, re.M)
                                  for k,text in run.drafts.items()},
                'verified_fact_count':sum(map(len,run.fact_ledger.values())),
                'current_issue_count':len(run.verification.issues) if run.verification else 0,
                'assigned_corrections':slim['assigned_corrections'],
                'rule':'작성 결과의 상태·남은 보완만 보고한다. 수치를 다시 작성하거나 미검토 범위를 확정하지 않는다.'}
    if run.token_budget:
        slim['token_budget'] = {'total':run.token_budget.total_tokens,
            'assigned': run.usage.get('by_agent',{}).get(aid,{}).get('limit',run.token_budget.allocations[aid].tokens),
            'common_pool_remaining':run.usage.get('contingency_tokens',run.token_budget.contingency_tokens),
            'final_verification_reserved':run.token_budget.final_verification_tokens,
            'rule':'예산 부족 시 코드가 공통 예비분에서 필요한 만큼 보충한다. 모델이 총액·다른 담당자의 몫·E 보호분을 임의 변경하지 않는다.'}
    coverage['source_text_truncated'] = bool(coverage['omitted_source_count'] or coverage['omitted_draft_count'])
    slim['context_coverage'] = coverage
    slim['coverage_rule'] = '생략된 원문·초안은 검토하지 않았다. 전체 검증 완료를 선언하거나 없는 값을 만들지 않는다.'
    coverage['original_material_bytes'] = len(json.dumps(value, ensure_ascii=False, default=str).encode('utf-8'))
    coverage['delivered_material_bytes'] = len(json.dumps(slim, ensure_ascii=False, default=str).encode('utf-8'))
    return slim, coverage
