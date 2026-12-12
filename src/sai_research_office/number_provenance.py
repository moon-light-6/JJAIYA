"""보고서 숫자가 인용한 근거 원문이나 C의 사실 장부에 실제로 있는지 코드로 대조한다.

LLM이 숫자에 항목명·기간·부호를 붙이지 않는다. 막는 기준은 '출처에 없는 숫자' 하나다.
숫자의 의미가 문장과 맞는지는 E의 LLM 검토와 사람 A의 승인이 판단한다.
설계: docs/number_provenance_verification.md
"""
from __future__ import annotations

import re
from bisect import bisect_left
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Iterable, Literal

Kind = Literal['won', 'pct']
Status = Literal['cited', 'paragraph', 'ledger', 'other_source', 'missing']

_NUM = r'\d[\d,]*(?:\.\d+)?'
_KOREAN_SCALE = {'조': 10**12, '십억': 10**9, '억': 10**8, '백만': 10**6, '만': 10**4}
_UNIT_WON = {'원': 1, '천원': 10**3, '만원': 10**4, '백만원': 10**6, '억원': 10**8, '십억원': 10**9, '조원': 10**12}
_PERCENT = ('%p', '%', '퍼센트포인트', '퍼센트')
# '(단위: …)' 표기가 없는 표 숫자는 이 단위들 중 하나로 적혀 있다고 보고 모두 펼친다.
_TABLE_SCALES = (1, 10**3, 10**6, 10**8, 10**9, 10**12)
# 근거 원문의 표 단위 표기: '(단위: 십억원)', '(단위 : 백만원, 외화단위…)', '[단위: 십억 원]'
_UNIT_HEADER = re.compile(r'단위\s*[:：]\s*([^)\]\n|/]{0,30})')
# 표기 안에서 처음 나온 원화 단위. '천USD'·'tCO2-eQ'·'주'·'%'는 원화가 아니다.
_HEADER_WON = re.compile(r'(십억|백만|천|억|조|만)?\s*원')
_HEADER_SCALE = {None: 1, '천': 10**3, '만': 10**4, '백만': 10**6, '억': 10**8, '십억': 10**9, '조': 10**12}

# '1조 732억원', '17조 992억 원', '3,556억 원'처럼 한글 자릿수가 섞인 금액
# '4조 872십억원'(=4조 8,720억), '1조 234,567백만원'처럼 조 뒤에 십억·백만이 오는 공시 표기도 한 금액이다 (6801deb0)
_KOREAN_AMOUNT = re.compile(
    rf'(?<![\w.,])(?:{_NUM}\s*조(?:\s*{_NUM}\s*(?:십억|백만|억))?(?:\s*{_NUM}\s*만)?|{_NUM}\s*억(?:\s*{_NUM}\s*만)?)(?:\s*원)?')
_TOKEN = re.compile(
    rf'(?<![\w.,])({_NUM})(?:\s*(%p|%|퍼센트포인트|퍼센트|백만원|십억원|천원|억원|조원|만원|원))?')
# 근거 ID: S38, 또는 기업·공시 키가 붙은 00159023_2025_consolidated_20260318000532.S38
_CITATION = re.compile(r'\[([^\]]*)\]')
_EVIDENCE_ID = re.compile(r'(?:\d{8}_\d{4}_(?:consolidated|separate)_\d{14}\.)?(S\d+)')
# 연도·날짜: 2025년, 2025년 3월, 2025년 3월 31일, 2025.11.28, 2027. 9.13, 2025.12
# '일'은 '월' 뒤에서만 날짜로 본다. ('2024년 2조 5,899억 원'의 '2'를 날짜로 지우던 문제, d07b8672)
_DATE = re.compile(r'(?<![\d,.])(?:19|20)\d{2}\s*(?:년(?:\s*\d{1,2}\s*월(?:\s*\d{1,2}\s*일)?)?'
                   r'|\.\s*\d{1,2}\s*\.?(?:\s*\d{1,2}\b\.?)?)')
# 문장 끝(. ! ?) 뒤에 붙은 근거 표시 '[S1] [S2]'까지 그 문장에 포함한다.
_SENTENCE = re.compile(r'\S[^\n]*?(?:[.!?](?:\s*\[[^\]\n]*\])*(?=\s|$)|$)', re.M)


@dataclass(frozen=True)
class Mention:
    """문장에서 읽은 숫자 하나. value는 부호 없는 값(원 또는 %)이다."""
    raw: str
    kind: Kind
    value: Decimal
    tolerance: Decimal


@dataclass(frozen=True)
class Provenance:
    mention: Mention
    sentence: str
    status: Status
    cited_ids: tuple[str, ...] = ()
    source_ids: tuple[str, ...] = ()


def _decimal(text: str) -> Decimal | None:
    try:
        return Decimal(text.replace(',', ''))
    except InvalidOperation:
        return None


def _half_step(text: str, scale: int) -> Decimal:
    """표시한 마지막 자릿수의 반. '5,031억' → ±0.5억, '4.7' → ±0.05."""
    digits = text.replace(',', '')
    places = len(digits.split('.')[1]) if '.' in digits else 0
    return Decimal(scale) * Decimal(10) ** -places / 2


def _strip_non_numbers(text: str) -> str:
    """근거 표시와 날짜를 같은 길이의 공백으로 바꿔 숫자로 읽지 않게 한다."""
    text = _CITATION.sub(lambda m: ' ' * len(m.group(0)), text)
    return _DATE.sub(lambda m: ' ' * len(m.group(0)), text)


def read_numbers(text: str) -> list[Mention]:
    """단위가 있는 금액·비율만 읽는다. 연도·날짜·근거 ID·단위 없는 숫자·개수는 읽지 않는다."""
    text = _strip_non_numbers(text)
    found: list[Mention] = []
    for match in _KOREAN_AMOUNT.finditer(text):
        parts = re.findall(rf'({_NUM})\s*(조|십억|백만|억|만)', match.group(0))
        values = [_decimal(n) for n, _ in parts]
        if not parts or any(v is None for v in values):
            continue
        value = sum(v * _KOREAN_SCALE[u] for v, (_, u) in zip(values, parts))
        last_number, last_unit = parts[-1]
        found.append(Mention(match.group(0).strip(), 'won', value, _half_step(last_number, _KOREAN_SCALE[last_unit])))
        text = text[:match.start()] + ' ' * (match.end() - match.start()) + text[match.end():]
    for match in _TOKEN.finditer(text):
        number, unit = match.groups()
        value = _decimal(number)
        if value is None or unit is None:
            continue  # 단위 없는 숫자는 금액인지 개수인지 알 수 없어 검증하지 않는다
        if unit in _PERCENT:
            found.append(Mention(match.group(0).strip(), 'pct', value, _half_step(number, 1)))
        else:
            scale = _UNIT_WON[unit]
            found.append(Mention(match.group(0).strip(), 'won', value * scale, _half_step(number, scale)))
    return found


class ValuePool:
    """대조할 값 모음. 부호는 보지 않고 절댓값으로 정렬해 허용 오차 안의 값을 찾는다."""

    def __init__(self):
        self._values: dict[str, list[Decimal]] = {'won': [], 'pct': []}
        self._sorted = True

    def add(self, kind: Kind, value: Decimal):
        self._values[kind].append(abs(value))
        self._sorted = False

    def contains(self, mention: Mention) -> bool:
        if not self._sorted:
            for values in self._values.values():
                values.sort()
            self._sorted = True
        values = self._values[mention.kind]
        # 부동소수 계산값(6.27639…)을 위한 아주 작은 여유만 더한다. 허용 오차를 넓히지 않는다.
        margin = mention.tolerance + abs(mention.value) * Decimal('1e-12')
        index = bisect_left(values, mention.value - margin)
        return index < len(values) and values[index] <= mention.value + margin


def header_scale(header: str) -> int | None:
    """'(단위: …)' 표기의 원화 배수. 원화 단위가 없으면(%, 주, 천USD 등) None."""
    match = _HEADER_WON.search(header)
    return _HEADER_SCALE[match.group(1)] if match else None


def table_scales(text: str) -> list[tuple[int, tuple[int, ...]]]:
    """(시작 위치, 펼칠 배수) 목록. 첫 '단위' 표기 앞은 여러 단위, 그 뒤는 표기된 단위로만 펼친다."""
    spans = [(0, _TABLE_SCALES)]
    for match in _UNIT_HEADER.finditer(text):
        scale = header_scale(match.group(1))
        spans.append((match.start(), (scale,) if scale else ()))
    return spans


def source_pool(texts: Iterable[str]) -> ValuePool:
    """근거 원문의 숫자를 대조 값으로 펼친다.

    단위 없는 표 숫자는 바로 앞의 '(단위: …)' 표기대로 펼친다. 표기가 없으면 여러 단위로 펼친다.
    원화가 아닌 표기('%', '주', '천USD') 뒤의 숫자는 금액으로 펼치지 않는다.
    """
    pool = ValuePool()
    for text in texts:
        for mention in read_numbers(text):
            pool.add(mention.kind, mention.value)
        spans = table_scales(text)
        starts = [start for start, _ in spans]
        for match in _TOKEN.finditer(_strip_non_numbers(text)):
            number, unit = match.groups()
            value = _decimal(number)
            if value is None or unit is not None:
                continue
            for scale in spans[bisect_left(starts, match.start() + 1) - 1][1]:
                pool.add('won', value * scale)
            pool.add('pct', value)  # 비율 표는 % 기호 없이 숫자만 적기도 한다
    return pool


def ledger_pool(ledger: Iterable[dict]) -> ValuePool:
    """C가 DB·공통 공식으로 만든 사실 장부 값."""
    pool = ValuePool()
    for fact in ledger:
        value = _decimal(str(fact.get('value', '')))
        if value is None:
            continue
        pool.add('pct' if fact.get('unit') == '%' else 'won', value)
    return pool


def cited_ids(text: str) -> tuple[str, ...]:
    """'[S38]', '[S1] [S2]', '[키.S36]'에서 근거 ID를 순서대로 읽는다."""
    ids = [eid for group in _CITATION.findall(text) for eid in _EVIDENCE_ID.findall(group)]
    return tuple(dict.fromkeys(ids))


def split_sentences(paragraph: str) -> list[str]:
    return [m.group(0).strip() for m in _SENTENCE.finditer(paragraph) if m.group(0).strip()]


@dataclass
class ProvenanceChecker:
    """한 기업·공시의 근거 원문과 사실 장부로 문단의 숫자를 대조한다."""
    evidences: dict[str, str]
    ledger: list[dict] = field(default_factory=list)

    def __post_init__(self):
        self._pools = {eid: source_pool([text]) for eid, text in self.evidences.items()}
        self._all = source_pool(self.evidences.values())
        self._ledger = ledger_pool(self.ledger)

    def _find_in(self, mention: Mention, ids: Iterable[str]) -> tuple[str, ...]:
        return tuple(eid for eid in ids if eid in self._pools and self._pools[eid].contains(mention))

    def check_paragraph(self, paragraph: str) -> list[Provenance]:
        """문장 인용 → 문단 인용 → 사실 장부 → 다른 근거 순서로 찾고, 먼저 찾은 곳에서 멈춘다."""
        paragraph_ids = cited_ids(paragraph)
        results = []
        for sentence in split_sentences(paragraph):
            sentence_ids = cited_ids(sentence)
            for mention in read_numbers(sentence):
                if found := self._find_in(mention, sentence_ids):
                    status, sources = 'cited', found
                elif found := self._find_in(mention, paragraph_ids):
                    status, sources = 'paragraph', found
                elif self._ledger.contains(mention):
                    status, sources = 'ledger', ()
                elif self._all.contains(mention):
                    status, sources = 'other_source', self._find_in(mention, self._pools)
                else:
                    status, sources = 'missing', ()
                results.append(Provenance(mention, sentence, status, sentence_ids or paragraph_ids, sources))
        return results

    def check(self, paragraphs: Iterable[str]) -> list[Provenance]:
        return [result for paragraph in paragraphs for result in self.check_paragraph(paragraph)]


# ---------- Office Guard 연결 ----------

def collection_paragraphs(findings: list[dict]) -> list[tuple[str | None, str]]:
    """Guard ②: 조사 주제 요약과 질문별 요약을 (주제 ID, 문단)으로 꺼낸다. 같은 문단은 한 번만 검사한다.

    C의 숫자 목록(question.numbers)은 사실 장부에서 DB·공통 공식으로 따로 대조하므로 넣지 않는다.
    """
    seen, out = set(), []
    for finding in findings:
        topic = finding.get('subtopic_id')
        for text in [finding.get('summary', '')] + [q.get('summary', '') for q in finding.get('question_results') or []]:
            if text and text.strip() and text not in seen:
                seen.add(text)
                out.append((topic, text))
    return out


def draft_paragraphs(draft: str) -> list[tuple[str | None, str]]:
    """Guard ③: 보고서 초안을 빈 줄 기준 문단으로 나눈다. 주제는 알 수 없다."""
    return [(None, p) for p in re.split(r'\n\s*\n', draft or '') if p.strip()]


def verify_paragraphs(paragraphs: list[tuple[str | None, str]], evidences: list[dict], ledger: list[dict],
                      target_key: str, *, citation_examples: int = 10):
    """문단 숫자를 대조해 (세부 결과, Guard 이슈 목록)을 돌려준다.

    - 출처에 없는 숫자: number_not_in_source, 막음·재시도 (같은 숫자·문장은 한 번만)
    - 인용 없이 다른 근거에서 찾은 숫자: number_citation_missing 경고 하나로 묶음
    """
    from collections import Counter
    from .models import Issue
    checker = ProvenanceChecker({e['evidence_id']: e.get('text', '') for e in evidences}, ledger)
    rows = [(topic, result) for topic, paragraph in paragraphs for result in checker.check_paragraph(paragraph)]
    counts = Counter(result.status for _, result in rows)
    missing, uncited, seen = [], [], set()
    for topic, result in rows:
        key = (result.mention.raw, result.sentence)
        if result.status == 'missing' and key not in seen:
            seen.add(key)
            missing.append({'raw': result.mention.raw, 'sentence': result.sentence,
                            'cited_ids': list(result.cited_ids), 'subtopic_id': topic})
        elif result.status == 'other_source' and key not in seen:
            seen.add(key)
            uncited.append({'raw': result.mention.raw, 'sentence': result.sentence,
                            'cited_ids': list(result.cited_ids), 'source_ids': list(result.source_ids)})
    detail = {'method': 'provenance', 'checked': len(rows), 'counts': dict(counts),
              'missing': missing, 'citation_missing': uncited}
    issues = [Issue(code='number_not_in_source', severity='blocking', retryable=True, category='actual_error',
                    target_key=target_key, subject=m['raw'], location=m['sentence'],
                    subtopic_ids=[m['subtopic_id']] if m['subtopic_id'] else [],
                    detail=f"'{m['raw']}'이(가) 인용 근거({', '.join(m['cited_ids']) or '인용 없음'})와 "
                           f"사실 장부에 없습니다. 근거 원문의 숫자로 고치거나 해당 근거를 인용해야 합니다.")
              for m in missing]
    if uncited:
        shown = ', '.join(f"{u['raw']}({'/'.join(u['source_ids'][:2])})" for u in uncited[:citation_examples])
        more = f" 외 {len(uncited) - citation_examples}개" if len(uncited) > citation_examples else ''
        issues.append(Issue(code='number_citation_missing', severity='warning', retryable=False,
                            category='review_required', target_key=target_key,
                            detail=f"인용 근거 없이 다른 근거에서 찾은 숫자 {len(uncited)}개: {shown}{more}"))
    if not rows:
        issues.append(Issue(code='no_numeric_verdict', severity='warning', retryable=False,
                            target_key=target_key, detail='대조할 금액·비율 숫자가 없습니다.'))
    return detail, issues


# ---------- 보고서 작성 입력 정리 (Guard ③) ----------

_INTERNAL_LIMITATION = re.compile(r'^\s*조사 종료 이유\s*:')
_FEEDBACK_SUFFIX = re.compile(r'\s*추가 검토\s*:.*$')
# 한계 목록은 F를 거치지 않고 코드가 붙이므로 그 안의 근거 표시는 아무도 고칠 수 없다. (83dc8310: 엉뚱한 [S2])
_CITATION_TAG = re.compile(r'\s*\[\s*S\d+(?:\s*,\s*S\d+)*\s*\]')
_QUESTION_PREFIX = re.compile(r'^\s*미해결 질문\s*:\s*')
# '…요인은 무엇인가?', '…소송가액은 얼마인가?', '…어떻게 설명되어 있는가?' 같은 질문 어미
_QUESTION_ENDING = re.compile(r'\s*(?:(?:은|는|이|가)\s+)?(?:무엇|얼마|어떠한가)(?:인가|인지)?\s*\?\s*$')
# '…배경은 공시에서 어떻게 설명되어 있는가?' → '…배경' (가장 뒤의 은/는 앞까지)
# '또는'의 '는'은 조사가 아니다 (70b1a535: '영업외손익, 법인세 또'에서 잘림)
_HOW_ENDING = re.compile(r'^(.*\S)(?<!또)(?:은|는)\s+[^?]*어떻게[^?]*\?\s*$')


def reader_limitations(limitations: list[str]) -> list[str]:
    """조사 도구의 내부 기록을 독자용 한계로 바꾼다.

    - '조사 종료 이유: max_rounds'는 뺀다.
    - '미해결 질문: …요인은 무엇인가? 추가 검토: 계획 승인, 진행'은 '공시에서 확인하지 못함: …요인'으로 바꾼다.
    - 근거 표시 [S2]·[S1, S3]는 뗀다. 근거가 필요한 사실은 F가 본문에서 인용한다.
    """
    out = []
    for note in limitations:
        if _INTERNAL_LIMITATION.match(note):
            continue
        note = _CITATION_TAG.sub('', _FEEDBACK_SUFFIX.sub('', note)).strip()
        if _QUESTION_PREFIX.match(note):
            question = _QUESTION_PREFIX.sub('', note)
            how = _HOW_ENDING.match(question)
            body = how.group(1) if how else _QUESTION_ENDING.sub('', question)
            note = '공시에서 확인하지 못함: ' + (body if body and body != question else question)
        out.append(note)
    return list(dict.fromkeys(n for n in out if n))


def report_corrections(issues, target_key: str) -> list[dict]:
    """Guard ③에서 출처에 없다고 막힌 숫자와 문장. F가 재작성할 때 고칠 대상이다."""
    return [{'number': i.subject, 'sentence': i.location} for i in issues
            if i.code == 'number_not_in_source' and i.target_key == target_key and i.subject and i.location]


def report_review_notes(issues, target_key: str) -> list[dict]:
    """Guard ③에서 막은 그 밖의 지적(E의 내용·인용 오류 등). F의 재작성 입력에만 넣고 보고서에는 넣지 않는다."""
    return [{'subtopic_ids': list(i.subtopic_ids), 'subject': i.subject or '', 'location': i.location or '', 'detail': i.detail}
            for i in issues if i.severity == 'blocking' and i.code != 'number_not_in_source'
            and (not i.target_key or i.target_key == target_key)]


def drop_flagged_sentences(text: str, corrections: list[dict]) -> tuple[str, list[str]]:
    """재작성한 글에 막힌 숫자가 든 문장이 그대로 남아 있으면 그 문장을 지운다. (지운 문장 목록도 돌려준다)

    막힌 숫자 값과 같은 금액·비율을 담은 문장만 지운다. 다른 숫자의 문장은 건드리지 않는다.
    """
    flagged = [m for c in corrections for m in read_numbers(c['number'])]
    if not flagged:
        return text, []
    removed, lines = [], []
    for line in text.split('\n'):
        kept = []
        for sentence in split_sentences(line):
            hit = any(m.kind == f.kind and abs(m.value - f.value) <= max(m.tolerance, f.tolerance)
                      for m in read_numbers(sentence) for f in flagged)
            (removed if hit else kept).append(sentence)
        if kept or not line.strip():
            lines.append(' '.join(kept))
    return '\n'.join(lines), removed
