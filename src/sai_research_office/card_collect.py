"""사실 카드 경로의 수집 단계: D 카드 답변 등록, Guard ② 지적을 질문별 칸으로, 사람 의견 칸 (설계 12장)."""
from __future__ import annotations

import re
from typing import Callable

from .facts import DocAnswer, Fact, FactBook, register_answer

CARD_CODES = frozenset({'bare_number', 'unknown_fact', 'direction_mismatch', 'unknown_evidence', 'quote_not_in_source',
                        'unit_unknown', 'unit_mismatch', 'quote_evidence_missing', 'quote_undeclared'})
_QUESTION_LOCATION = re.compile(r'^(\w+)\.q(\d+)\b')
GUARD_FEEDBACK = 'Agent Guard 보완 요청'


def register_cards(run, target_key: str, earlier_chunks: Callable[[str], list[str]] = lambda chunk_id: []) -> None:
    """기업 하나의 D 카드 답변을 모두 다시 등록한다. 카드 번호는 유지되고 문장·이슈·답 상태는 새로 만든다.

    - run.statements: 위치 '주제.q질문번호#문장번호', 문장 끝에 근거 [S#]
    - run.quote_issues: 위치 앞에 '주제.q질문번호'를 붙여 재시도할 질문을 찾을 수 있게 한다
    - run.answer_gaps: 질문별 상태와 찾지 못한 부분
    질문 요약(summary)은 카드 번호가 든 문장으로 바꿔 E·회의가 읽게 한다.
    """
    book = FactBook(target_key, [Fact.model_validate(f) for f in run.facts.get(target_key, [])])
    evidences = {e['evidence_id']: e for e in run.evidences.get(target_key, [])}
    statements, issues, gaps = [], [], []
    for finding in run.findings.get(target_key, []):
        topic = finding['subtopic_id']
        for number, question in enumerate(finding.get('question_results') or [], 1):
            if question.get('task_kind') == 'numeric':
                continue
            card = question.get('card_answer')
            if not card:
                gaps.append({'subtopic_id': topic, 'question': question['question'], 'status': 'not_found', 'missing': []})
                continue
            answer = DocAnswer.model_validate(card)
            converted, found = register_answer(answer, evidences, book, topic, earlier_chunks)
            prefix = f'{topic}.q{number}'
            lines = []
            for index, statement in enumerate(converted, 1):
                text = statement.text.strip() + ''.join(f'[{e}]' for e in statement.evidence_ids)
                statements.append({'location': f'{prefix}#{index}', 'subtopic_id': topic, 'text': text,
                                   'evidence_ids': statement.evidence_ids})
                lines.append(text)
            issues += [i.model_copy(update={'location': f'{prefix} {i.location}'}) for i in found]
            gaps.append({'subtopic_id': topic, 'question': question['question'], 'status': answer.status,
                         'missing': answer.missing})
            if lines:
                question['summary'] = '\n'.join(lines)
            if answer.status == 'partial' and question.get('status') == 'draft':
                question['status'] = 'partial'
    run.facts[target_key] = [f.model_dump(mode='json') for f in book.facts]
    run.statements[target_key] = statements
    run.quote_issues[target_key] = [i.model_dump(mode='json') for i in issues]
    run.answer_gaps[target_key] = gaps


def question_notes(issues, target_key: str, topic_id: str) -> dict[int, list[str]]:
    """Guard ② 지적을 질문 순번(0부터)별 이유 목록으로. 위치가 '주제.q번호'인 카드 이슈만 쓴다."""
    notes: dict[int, list[str]] = {}
    for issue in issues:
        match = _QUESTION_LOCATION.match(issue.location or '')
        if issue.code in CARD_CODES and issue.target_key == target_key and match and match.group(1) == topic_id:
            notes.setdefault(int(match.group(2)) - 1, []).append(issue.detail)
    return {k: list(dict.fromkeys(v)) for k, v in notes.items()}


def human_feedback(feedback: list[str]) -> str:
    """사람이 쓴 가장 최근 의견(반려 사유·질의). Guard 보완 요청은 질문별 지적 칸으로 따로 간다."""
    human = [f for f in feedback if not f.startswith(GUARD_FEEDBACK)]
    return human[-1] if human else ''
