"""사람의 의사결정과 시스템 보완 지시를 구분해 전달한다."""


def record_feedback(run, text, origin, **context):
    """기존 이력은 유지하되 신규 의견에는 실제 작성 주체를 기록한다."""
    if text.strip():
        run.feedback.append(text)
        run.feedback_records.append({'text': text, 'origin': origin, **context})


def human_feedback(run):
    """승인 기록·실제 사람 메시지로 확인된 내용만 사람의 의견으로 제공한다."""
    verified = [d.get('comment', '') for d in run.decisions.values()]
    verified += [f"사람 총괄 의견: {m.get('text', '')}" for m in run.human_messages.values()]
    verified += [r['text'] for r in run.feedback_records if r.get('origin') == 'human']
    return list(dict.fromkeys(t for t in [*run.feedback, *verified] if t.strip() and t in verified))


def automatic_feedback(run):
    """자동 요청은 재검토 지시이며 사람 승인이나 확정된 오류로 취급하지 않는다."""
    records = [r for r in run.feedback_records if r.get('origin') != 'human']
    known = {r['text'] for r in run.feedback_records}
    humans = set(human_feedback(run))
    # 이전 체크포인트의 혼합 이력도 사람의 발언으로 승격하지 않는다.
    legacy = [{'text': t, 'origin': 'agent_guard' if t.startswith('Agent Guard 보완 요청')
                 else 'legacy_unattributed'} for t in run.feedback if t not in known and t not in humans]
    return legacy + records
