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
_KOREAN_SCALE = {'조': 10**12, '억': 10**8, '만': 10**4}
_UNIT_WON = {'원': 1, '천원': 10**3, '만원': 10**4, '백만원': 10**6, '억원': 10**8, '십억원': 10**9, '조원': 10**12}
_PERCENT = ('%p', '%', '퍼센트포인트', '퍼센트')
# 단위가 빠진 표 숫자는 이 단위들 중 하나로 적혀 있다고 보고 모두 펼친다.
_TABLE_SCALES = (1, 10**3, 10**6, 10**8)

# '1조 732억원', '17조 992억 원', '3,556억 원'처럼 한글 자릿수가 섞인 금액
_KOREAN_AMOUNT = re.compile(
    rf'(?<![\w.,])(?:{_NUM}\s*조(?:\s*{_NUM}\s*억)?(?:\s*{_NUM}\s*만)?|{_NUM}\s*억(?:\s*{_NUM}\s*만)?)(?:\s*원)?')
_TOKEN = re.compile(
    rf'(?<![\w.,])({_NUM})(?:\s*(%p|%|퍼센트포인트|퍼센트|백만\s*원|십억\s*원|천\s*원|억\s*원|조\s*원|만\s*원|원))?')
# 근거 ID: S38, 또는 기업·공시 키가 붙은 00159023_2025_consolidated_20260318000532.S38
_CITATION = re.compile(r'\[([^\]]*)\]')
_EVIDENCE_ID = re.compile(r'(?:\d{8}_\d{4}_(?:consolidated|separate)_\d{14}\.)?(S\d+)')
# 연도·날짜: 2025년, 2025.11.28, 2027. 9.13, 2025년 3월 31일
# 월·일은 '월'·'일'이나 점이 있어야 한다. 그렇지 않으면 '2025년 238,068'의 23까지 날짜로 지운다.
_DATE = re.compile(r'(?<![\d,.])(?:19|20)\d{2}\s*(?:년(?:\s*\d{1,2}\s*월)?(?:\s*\d{1,2}\s*일)?'
                   r'|\.(?:\s*\d{1,2}(?![\d,%])(?:\s*\.\s*\d{1,2}(?![\d,%])\.?)?)?)')
_SENTENCE_END = re.compile(r'(?<=[.!?])\s+|\n+')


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
        parts = re.findall(rf'({_NUM})\s*(조|억|만)', match.group(0))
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
            scale = _UNIT_WON[''.join(unit.split())]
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


def source_pool(texts: Iterable[str]) -> ValuePool:
    """근거 원문의 숫자를 대조 값으로 펼친다. 단위가 빠진 표 숫자는 여러 단위로 펼친다."""
    pool = ValuePool()
    for text in texts:
        for mention in read_numbers(text):
            pool.add(mention.kind, mention.value)
        for match in _TOKEN.finditer(_strip_non_numbers(text)):
            number, unit = match.groups()
            value = _decimal(number)
            if value is None or unit is not None:
                continue
            for scale in _TABLE_SCALES:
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
    return [s.strip() for s in _SENTENCE_END.split(paragraph) if s and s.strip()]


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
