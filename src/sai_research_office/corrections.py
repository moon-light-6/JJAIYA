"""Guard 보완 요청을 담당자와 협업자에게 전달하고 허용된 단계 안에서만 재실행한다."""
from hashlib import sha256
import json

AGENTS = ('B', 'C', 'D', 'E', 'F')


def owners_for(issue, stage):
    """명시된 담당자를 우선한다. 미지정 수집 오류는 C·D 모두에게 전달해 누락을 막는다."""
    if issue.responsible_agents:
        return list(dict.fromkeys(issue.responsible_agents))
    if stage == 'plan':
        return ['B']
    if stage == 'report':
        return ['F']
    if issue.code.startswith('fact_'):
        return ['C']
    return ['C', 'D']


def issue_identity(issue):
    """오류 문구가 조금 달라져도 같은 위치·항목의 보완 요청을 연결한다."""
    raw = [issue.code, issue.target_key, sorted(issue.subtopic_ids), issue.subject, issue.location]
    return sha256(json.dumps(raw, ensure_ascii=False).encode()).hexdigest()[:20]


def dispatch(run, stage, issues, emit):
    """구조화 오류·원문 위치·요청을 저장하고 모든 AI의 기억과 실행 로그에 공유한다."""
    for issue in issues:
        owners = owners_for(issue, stage)
        ticket = {'id': f'{run.revision}:{stage}:{issue_identity(issue)}',
            'revision': run.revision, 'stage': stage, 'status': 'pending',
            'responsible_agents': owners, 'notify_agents': [a for a in AGENTS if a not in owners],
            'issue': issue.model_dump(mode='json'),
            'instruction': '지적된 값·단위·근거와 원문을 대조해 담당 산출물을 수정한다. '
                '타당하지 않은 지적은 계산·출처 근거로 반박한다. 승인 범위를 넓히거나 검증 완료를 임의 선언하지 않는다.'}
        run.correction_requests = [t for t in run.correction_requests if t['id'] != ticket['id']]
        run.correction_requests.append(ticket)
        for aid in AGENTS:
            state = run.agent_states.setdefault(aid, {})
            memory = state.setdefault('memory', [])
            memory.append({'kind': 'guard_correction', 'role': 'owner' if aid in owners else 'observer', **ticket})
            del memory[:-12]
            emit('agent_correction_delivered', agent_id=aid,
                 role='owner' if aid in owners else 'observer', correction=ticket)


def pending_for(run, aid, stage=None):
    """현재 수정 회차의 담당 요청만 반환한다. 과거 회차 오류는 새 업무에 적용하지 않는다."""
    return [t for t in run.correction_requests if t['revision'] == run.revision
        and t['status'] == 'pending' and aid in t['responsible_agents']
        and (stage is None or t['stage'] == stage)]


def requested_topic(run, aid, key, topic):
    """대상·주제 미지정 오류는 승인된 현재 범위에만 적용한다. 없는 주제를 만들지 않는다."""
    return any((not t['issue']['target_key'] or t['issue']['target_key'] == key)
        and (not t['issue']['subtopic_ids'] or topic in t['issue']['subtopic_ids'])
        for t in pending_for(run, aid, 'collection'))


def record_recheck(run, stage, errors):
    """재검증에서 같은 지적이 사라졌는지 기록한다. 부재만으로 사실 검증 완료를 선언하지 않는다."""
    active = {issue_identity(i) for i in errors}
    for ticket in run.correction_requests:
        if ticket['revision'] == run.revision and ticket['stage'] == stage and ticket['status'] == 'pending':
            if ticket['id'].rsplit(':', 1)[-1] not in active:
                ticket['status'] = 'not_reported_again'
