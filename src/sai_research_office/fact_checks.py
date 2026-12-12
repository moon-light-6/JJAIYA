"""사실 카드 경로의 Guard ②③ Python 문장 검사 (docs/office_redesign_draft.md 10장).

숫자 값은 카드가 될 때 이미 검증된다(원문 글자 일치·DB 재조회). 여기서는 문장만 본다.
- bare_number: 카드 번호 밖에 숫자가 남아 있음
- unknown_fact: 없는 카드 번호
- direction_mismatch: 증감 카드의 부호와 '증가·감소' 낱말이 반대
- sign_wording: 음수 증감 카드를 |abs 없이 '감소'와 씀 (경고)
- unknown_evidence: 없는 근거 번호
"""
from __future__ import annotations

import re
from typing import Iterable

from .facts import FactBook
from .models import Issue

FACT_REF = re.compile(r'\{(F\d+)(\|abs)?\}')
EVIDENCE_REF = re.compile(r'\[([^\]\n]*)\]')
EVIDENCE_ID = re.compile(r'(?:\d{8}_\d{4}_(?:consolidated|separate)_\d{14}\.)?(S\d+)')

# 숫자가 들어 있어도 데이터가 아닌 표기. 저장된 실행 22개의 D·F 문장에서 남는 숫자를 모아 정했다.
_ALLOWED = re.compile('|'.join([
    r'(?:19|20)\d{2}\s*년대?(?:\s*\d{1,2}\s*월(?:\s*\d{1,2}\s*일)?)?',          # 2025년, 2025년 12월 31일, 2030년대
    r'(?:19|20)\d{2}\s*[.\-/]\s*\d{1,2}(?:\s*[.\-/]\s*\d{1,2})?\.?',            # 2025.12.31, 2025-12
    r'(?<!\d)\d{1,2}\s*월(?:\s*\d{1,2}\s*일)?',                                 # 12월 31일
    r'(?<!\d)[1-4]\s*분기',                                                    # 1분기
    r'제\s*\d+\s*(?:기|호|조|항|종|차)',                                        # 제15기, 제1116호, 제1종, 제2차
    r'(?<![\d,.])\d+(?:-\d+)?\s*회(?:차)?(?=\s*(?:무보증|공모|사모|해외|전환|신주|교환|사채|채권|기업어음|$))',  # 28회 무보증사채
    r'주석\s*["“‘\']?\s*\d+(?:\.\d+)*\.?',                                     # 주석 41, 주석 "17.
    r'\(\s*\*\s*\d+\s*\)',                                                     # (*3)
    r'K-?IFRS\s*(?:제\s*)?\d+\s*호?',                                          # K-IFRS 1116호
    r'(?<![\d,.])\d{1,3}\s*개월',                                               # 3개월
    r'(?<![\d,.])\d{1,2}\s*년(?:간|\s*(?:이내|초과|미만|이상|이하))?(?!\s*\d)',   # 만기 5년, 10년간
    r'(?<![\w.])\d+\s*[MY](?![a-zA-Z])',                                        # 3M LIBOR
    r'^\s*\d+\s*[.)]\s',                                                       # 목차 번호 '1. '
    r'(?<=[A-Za-z])\d+[+-]?(?![\d,.]|\s*(?:원|%|억|조|만|천|백|배|건|명))',          # 신용등급·코드 B0, A2+, Baa1 (실행 b88eec8c)
]), re.M)
_DIGIT_RUN = re.compile(r'\d[\d,.]*')

_UP = ('증가', '늘', '확대', '개선', '상승')
_DOWN = ('감소', '줄', '축소', '악화', '하락')
_DIRECTION = re.compile(r'\{(F\d+)(\|abs)?\}\s*(?:이|가|을|를|만큼|으로|로|의)?\s*(?:각각\s*)?'
                        rf'({"|".join(_UP + _DOWN)})')


def bare_numbers(text: str) -> list[str]:
    """카드 번호·근거 표기·허용 표기를 지운 뒤 남는 숫자."""
    text = FACT_REF.sub(' ', text)
    text = EVIDENCE_REF.sub(' ', text)
    text = re.sub(r'\{q\d+(?:\|abs)?\}', ' ', text)   # 실패한 인용은 인용 검사가 이미 이슈로 남겼다
    text = _ALLOWED.sub(' ', text)
    return [m.group(0).rstrip('.,') for m in _DIGIT_RUN.finditer(text)]


def check_texts(items: Iterable[tuple[str, str, str]], book: FactBook, *, artifact: str,
                known_evidence: set[str] | None = None) -> list[Issue]:
    """(위치, 주제 ID, 문장) 목록을 검사한다. 위치는 'profitability#3'처럼 문장 번호만 담는다."""
    issues: list[Issue] = []
    facts = {f.fact_id: f for f in book.facts}
    common = dict(target_key=book.target_key, artifact=artifact)
    for location, topic, text in items:
        where = dict(location=location, subtopic_ids=[topic] if topic else [], **common)
        found = bare_numbers(text)
        if found:
            shown = ', '.join(dict.fromkeys(found))
            issues.append(Issue(code='bare_number', severity='blocking', retryable=True, category='actual_error',
                                subject=shown, detail=f'{location}: 카드 번호 밖에 숫자가 있습니다({shown}). '
                                '숫자는 {F#}로만 쓰고, 카드가 없으면 원문을 인용해 카드를 만드세요.', **where))
        for fact_id in dict.fromkeys(m.group(1) for m in FACT_REF.finditer(text)):
            if fact_id not in facts:
                issues.append(Issue(code='unknown_fact', severity='blocking', retryable=True, category='actual_error',
                                    subject=fact_id, detail=f'{location}: 카드 {fact_id}가 없습니다.', **where))
        for match in _DIRECTION.finditer(text):
            fact = facts.get(match.group(1))
            if not fact or fact.period != 'change' or not fact.value:
                continue
            down = match.group(3) in _DOWN
            if (fact.value > 0) == down:
                issues.append(Issue(code='direction_mismatch', severity='blocking', retryable=True,
                                    category='actual_error', subject=fact.fact_id,
                                    detail=f"{location}: {fact.fact_id}({fact.label})는 "
                                           f"{'증가' if fact.value > 0 else '감소'}인데 '{match.group(3)}'로 썼습니다.", **where))
            elif down and not match.group(2):
                issues.append(Issue(code='sign_wording', subject=fact.fact_id,
                                    detail=f"{location}: 음수 {fact.fact_id}를 '{match.group(3)}'와 쓸 때는 "
                                           f'{{{fact.fact_id}|abs}}로 쓰세요.', **where))
        if known_evidence is not None:
            cited = {m.group(1) for ref in EVIDENCE_REF.finditer(text) for m in EVIDENCE_ID.finditer(ref.group(1))}
            for evidence_id in sorted(cited - known_evidence, key=lambda s: int(s[1:])):
                issues.append(Issue(code='unknown_evidence', severity='blocking', retryable=True,
                                    subject=evidence_id, detail=f'{location}: 근거 {evidence_id}가 없습니다.', **where))
    return issues


def card_checks(run, target_key: str, ledger: list[dict], *, final: bool) -> tuple[dict, list[Issue]]:
    """사실 카드 경로의 Guard ②③ Python 숫자 검사. 장부 카드를 더하고 문장을 검사한다.

    Guard ②: D 인용 검사 결과(run.quote_issues)와 D 문장(run.statements). Guard ③: F 초안 문단('절#문단번호').
    기존 카드는 번호를 유지하고, 장부에서 새로 생긴 카드만 뒤에 붙인다.
    """
    from .facts import Fact, facts_from_ledger
    book = FactBook(target_key, [Fact.model_validate(f) for f in run.facts.get(target_key, [])])
    facts_from_ledger(ledger, book)
    run.facts[target_key] = [f.model_dump(mode='json') for f in book.facts]
    known = {e['evidence_id'] for e in run.evidences.get(target_key, [])}
    if final:
        from .card_report import draft_items
        items = draft_items(run.drafts.get(target_key, ''))
        issues = check_texts(items, book, artifact='draft', known_evidence=known)
    else:
        items = [(s['location'], s.get('subtopic_id', ''), s['text']) for s in run.statements.get(target_key, [])]
        issues = [Issue.model_validate(i) for i in run.quote_issues.get(target_key, [])]
        issues += check_texts(items, book, artifact='findings', known_evidence=known)
    detail = {'method': 'fact_cards', 'checked': len(items), 'facts': len(book.facts),
              'counts': {code: sum(i.code == code for i in issues) for code in dict.fromkeys(i.code for i in issues)}}
    return detail, issues
