"""검토 이력은 재무 주장과 다른 경로로 보관하고 코드가 별도로 표시한다."""
TITLE = '검토 메모 (재무 주장 아님)'


def render_notes(notes):
    """검토 내용을 손실 없이 표시한다. 미검증 수치를 확정값으로 요약하지 않는다."""
    if not notes:
        return ''
    return '## ' + TITLE + '\n\n아래 내용은 검사 당시의 의견이며 확정된 재무 수치가 아닙니다.\n\n' + '\n'.join(
        '- ' + str(note).replace('\n', '\n  ') for note in notes)


def verified_note_section(run, target):
    """작성 시 저장된 별도 메모와 정확히 같은 절만 추출 제외 대상으로 돌려준다."""
    return render_notes(run.report_verification_notes.get(target.key, []))


def assertion_report(run, target):
    """E에게도 검사 이력과 실제 주장을 구분해 전달한다. 미등록·변경 메모는 본문에 남긴다."""
    from .report_parts import sections, heading
    expected = verified_note_section(run, target)
    return '\n\n'.join(part for part in sections(run.drafts.get(target.key, ''))
        if not (expected and heading(part) == TITLE and part.strip() == expected.strip()))
