"""사실 카드: 숫자를 문장이 아니라 데이터로 다룬다 (docs/office_redesign_draft.md 9장).

- C의 DB 조회·계산 값은 검증된 수치 장부(fact_ledger)에서 카드로 바꾼다.
- D가 원문에서 인용한 숫자는 근거 원문에 같은 글자로 있을 때만 카드로 등록한다.
- 문장은 숫자 대신 `{F#}` 카드 번호를 쓴다. 숫자 표시는 코드가 한다.
"""
from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path
import re
from typing import Callable, Iterable, Literal

from pydantic import Field

from fin_research.tools.calc_tool import RATIO_INPUTS
from .models import Contract, Issue
from .number_provenance import _NUM, _UNIT_HEADER, _UNIT_WON, header_scale, read_numbers

Period = Literal['current', 'prior', 'change']
Kind = Literal['won', 'pct', 'count', 'ratio', 'pp']   # pp: 퍼센트포인트(비율 값의 차이)
Origin = Literal['db', 'calc', 'source']


class Fact(Contract):
    """숫자 하나. 값은 won이면 원 단위, pct면 % 값이다."""
    fact_id: str = Field(pattern=r'^F\d+$')
    target_key: str
    label: str
    period: Period
    kind: Kind
    value: Decimal
    origin: Origin
    evidence_ids: list[str] = Field(default_factory=list)
    source_text: str = ''
    unit_basis: str = ''
    unit: str = ''  # count의 원문 단위(건·명 등)
    formula: str = ''
    inputs: list[str] = Field(default_factory=list)


class Quote(Contract):
    """D가 원문에서 글자 그대로 옮긴 숫자 하나."""
    key: str = Field(pattern=r'^q\d+$', description='문장에서 {q1}처럼 가리킬 인용 번호')
    label: str = Field(description='항목명. 예: 연결 영업이익 증가액')
    period: Period = Field(description='current 당기, prior 전기, change 증감')
    evidence_id: str = Field(description='숫자가 있는 근거 번호. 예: S4')
    source_text: str = Field(description="근거 원문에 적힌 글자 그대로. 예: '2,754억 원', '1,121,395', '12.3%'")
    unit: str = Field(description="원문 표기 그대로의 단위. 숫자 옆이나 표 머리글·열 이름에서 읽는다. "
                                  "예: '백만원', '원', '억 원', '%', '건'")
    # 기본값 none: 이 필드가 생기기 전에 저장된 답도 읽는다. 증감 카드에서 none이면 direction_missing.
    direction: Literal['increase', 'decrease', 'none'] = Field('none', description="증감 인용의 방향. period가 change면 increase(증가) 또는 decrease(감소), 아니면 none. 원문이 감소액을 양수로 적어도 decrease")


class Statement(Contract):
    """숫자 없이 {q#}로 인용을 가리키는 설명 문장."""
    text: str
    evidence_ids: list[str] = Field(default_factory=list)


class DocAnswer(Contract):
    """D가 질문 하나에 내는 답변."""
    quotes: list[Quote] = Field(default_factory=list)
    statements: list[Statement] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list, description='이 질문에서 찾지 못한 부분')
    status: Literal['answered', 'partial', 'not_found'] = 'not_found'


class FactBook:
    """기업 하나의 카드 목록. 같은 (출처, 항목, 기간, 값)은 같은 번호를 돌려준다."""

    def __init__(self, target_key: str, facts: Iterable[Fact] = ()):
        self.target_key = target_key
        self.facts: list[Fact] = list(facts)
        self._by_identity = {self._identity(f): f for f in self.facts}

    @staticmethod
    def _identity(fact: Fact) -> tuple:
        return (fact.origin, fact.label, fact.period, fact.kind, fact.value.normalize(), tuple(fact.evidence_ids))

    def add(self, **fields) -> Fact:
        candidate = Fact(fact_id=f'F{len(self.facts) + 1}', target_key=self.target_key, **fields)
        existing = self._by_identity.get(self._identity(candidate))
        if existing:
            return existing
        self.facts.append(candidate)
        self._by_identity[self._identity(candidate)] = candidate
        return candidate

    def get(self, fact_id: str) -> Fact | None:
        return next((f for f in self.facts if f.fact_id == fact_id), None)


# ---------- C: 검증된 수치 장부 → 카드 ----------

def _calc_formula(metric: str, label_of) -> tuple[str, list[str]]:
    """계산 카드의 식과 입력 지표. 입력은 당기 DB 카드가 있으면 그 번호로 바꾼다."""
    if metric.startswith('difference:'):
        base = metric.split(':', 1)[1]
        return f'{label_of(base)} 당기 - 전기', [base]
    if metric.startswith('growth_rate:'):
        base = metric.split(':', 1)[1]
        return f'({label_of(base)} 당기 - 전기) / |전기| × 100', [base]
    numerator, denominator = RATIO_INPUTS[metric]
    if metric == 'roe':
        return f'{label_of(numerator)} / 평균 {label_of(denominator)} × 100', [numerator, denominator]
    return f'{label_of(numerator)} / {label_of(denominator)} × 100', [numerator, denominator]


def facts_from_ledger(entries: list[dict], book: FactBook) -> list[Fact]:
    """fact_ledger의 검증된 항목을 카드로 등록한다. DB 값을 먼저, 계산 값을 뒤에 등록한다."""
    return [fact for _, fact in ledger_cards(entries, book)]


def ledger_cards(entries: list[dict], book: FactBook) -> list[tuple[dict, Fact]]:
    """(장부 항목, 카드) 쌍. 같은 장부를 다시 넣어도 카드 번호는 그대로다."""
    from .fact_ledger import metric_label

    verified = [e for e in entries if e.get('verification') == 'verified']
    is_calc = lambda m: m.startswith(('difference:', 'growth_rate:')) or m in RATIO_INPUTS
    by_metric: dict[str, Fact] = {}
    added = []
    for entry in sorted(verified, key=lambda e: is_calc(e['metric'])):
        metric = entry['metric']
        common = dict(label=entry['label'], value=Decimal(str(entry['value'])), evidence_ids=list(entry['source_ids']))
        if not is_calc(metric):
            fact = book.add(period='current', kind='won', origin='db', unit_basis='DB 원 단위', **common)
        else:
            formula, input_metrics = _calc_formula(metric, metric_label)
            inputs = [by_metric[m].fact_id for m in input_metrics if m in by_metric]
            change = metric.startswith('difference:')
            fact = book.add(period='change' if metric.startswith(('difference:', 'growth_rate:')) else 'current',
                            kind='won' if change else 'pct', origin='calc', formula=formula, inputs=inputs, **common)
        by_metric[metric] = fact
        added.append((entry, fact))
    return added


# ---------- D: 원문 인용 → 카드 ----------

_DIGIT_EDGE = set('0123456789')


def _squeeze(text: str) -> tuple[str, list[int]]:
    """공백을 뺀 글자와 각 글자의 원래 위치."""
    kept = [(ch, i) for i, ch in enumerate(text) if not ch.isspace()]
    return ''.join(ch for ch, _ in kept), [i for _, i in kept]


def _number_boundary(text: str, start: int, end: int) -> bool:
    """인용이 더 긴 숫자의 일부가 아닌지. '1,121'이 '11,121,395' 안에서 맞지 않게 한다."""
    before = text[start - 1] if start > 0 else ''
    after = text[end] if end < len(text) else ''
    if before in _DIGIT_EDGE or (before in ',.' and start > 1 and text[start - 2] in _DIGIT_EDGE):
        return False
    if after in _DIGIT_EDGE or (after in ',.' and end + 1 < len(text) and text[end + 1] in _DIGIT_EDGE):
        return False
    return True


def locate_quote(source_text: str, evidence_text: str) -> int | None:
    """원문에서 인용이 시작하는 위치. 공백 차이만 무시하고 글자가 같아야 한다."""
    needle, _ = _squeeze(source_text)
    if not needle or not any(ch.isdigit() for ch in needle):
        return None
    hay, positions = _squeeze(evidence_text)
    start = hay.find(needle)
    while start != -1:
        # 경계는 원래 글에서 본다. 공백을 뺀 글에서는 표의 이웃 칸 '1,303,365 1,775,057'이 한 숫자처럼 붙는다 (실행 1540927d)
        if _number_boundary(evidence_text, positions[start], positions[start + len(needle) - 1] + 1):
            return positions[start]
        start = hay.find(needle, start + 1)
    return None


_COUNT = re.compile(rf'^({_NUM})\s*(건|명|개사|개|곳|회|주)$')
_PLAIN = re.compile(rf'^{_NUM}$')
_COUNT_UNITS = ('건', '명', '개사', '개', '곳', '회', '주')
# 음수 표기: '(608,654)', '(608,654) 원', '△1,234', '-1,234억 원'
_NEGATIVE = re.compile(r'^\(([^()]+)\)\s*(.*)$|^[△▲▽\-−]\s*(.+)$')
# 표 머리 행의 % 칸: '이자율(%)', '| % |', '(단위: %)'
_PCT_CELL = re.compile(r'\(\s*%\s*\)|(?:^|\|)\s*%\s*(?:\||$)|단위\s*[:：]\s*%')
_PERCENT_UNITS = ('%',)
# 퍼센트포인트. '%'와 다른 종류다: 부채비율 '14.7%p 감소'를 '14.70% 감소'로 바꾸면 뜻이 달라진다 (실행 f891026b)
_POINT_UNITS = ('%p', '％p', '%포인트', '퍼센트포인트', 'pp', '%pt')
_POINT = re.compile(rf'^({_NUM})\s*(?:[%％]\s*p|[%％]\s*pt|[%％]\s*포인트|퍼센트\s*포인트)$', re.IGNORECASE)


_BARE_SCALES = ('천', '만', '백만', '억', '십억', '조')
_DIRECTION_WORD = re.compile(r'\s*(증가|감소)(?:한|했다|하였다|함)?\s*$')


def _won_unit(declared: str) -> str:
    """D가 '억'·'조·억'처럼 '원' 없는 배수로 적어도 원화 단위로 본다(실행 b56dd40f).
    배수 하나면 '억원' 꼴로 바꾸고, 여럿이면 원화 표시만 남긴다(값은 인용 글자에서 계산한다)."""
    if declared in _BARE_SCALES:
        return declared + '원'
    parts = [p for p in re.split(r'[·,/]', declared.removesuffix('원')) if p]
    if len(parts) > 1 and all(p in _BARE_SCALES for p in parts):
        return '배수혼합원'
    return declared


def split_direction_word(source_text: str) -> tuple[str, str | None]:
    """'4,270억 감소' → ('4,270억', 'decrease'). 인용 끝의 증감 낱말을 떼어 방향으로 돌려준다."""
    match = _DIRECTION_WORD.search(source_text)
    if not match or match.start() == 0:
        return source_text, None
    return source_text[:match.start()].strip(), 'increase' if match.group(1) == '증가' else 'decrease'


class UnitProblem(Exception):
    """인용 숫자의 단위를 정할 수 없거나, D가 적은 단위가 원문과 다르다."""

    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code, self.detail = code, detail


def nearest_header(evidence_text: str, position: int, earlier_chunks: Iterable[str] = ()) -> str | None:
    """인용 위치 앞의 가장 가까운 '(단위: …)' 표기. 조각에 없으면 같은 문서의 앞 조각을 가까운 것부터 본다."""
    headers = [m for m in _UNIT_HEADER.finditer(evidence_text) if m.start() < position]
    if headers:
        return headers[-1].group(1).strip()
    for text in earlier_chunks:
        headers = list(_UNIT_HEADER.finditer(text))
        if headers:
            return headers[-1].group(1).strip()
    return None


def table_has_percent_column(evidence_text: str, position: int) -> bool:
    """인용이 있는 표 행 위쪽(같은 표의 ' | ' 행)에 % 칸이 있는가."""
    for line in reversed(evidence_text[:position].split('\n')[:-1]):
        if ' | ' not in line:
            return False
        if _PCT_CELL.search(line):
            return True
    return False


def quote_value(source_text: str, unit: str, evidence_text: str, position: int,
                earlier_chunks: Iterable[str] = ()) -> tuple[Kind, Decimal, str, str]:
    """(종류, 값, 단위 근거, count 단위). D가 적은 단위(unit)는 원문과 맞는지만 본다.

    - 인용 글자에 단위가 있으면 그 글자로 정하고, 적은 단위와 종류가 같아야 한다.
    - 단위 없는 정수는 가장 가까운 머리글로 정하고, 적은 단위와 배수가 같아야 한다.
    - 단위 없는 소수는 '%'로 적었고 같은 표 머리 행에 % 칸이 있을 때만 % 값이다.
    맞지 않으면 UnitProblem(unit_unknown 또는 unit_mismatch)을 낸다.
    """
    declared = _won_unit(re.sub(r'\s+', '', unit))
    text = source_text.strip()
    negative = _NEGATIVE.match(text)
    if negative:
        text = (negative.group(3) or negative.group(1).strip() + negative.group(2)).strip()
    # 앞 말에 공백 없이 붙은 괄호는 설명 괄호다: '당기순이익(1,362억)'은 양수 (실행 93c48d0c)
    remark = bool(negative and negative.group(3) is None and 0 < position <= len(evidence_text)
                  and evidence_text[position - 1].isalnum())
    sign = -1 if negative and not remark else 1
    count = _COUNT.match(text)
    if count:
        if declared != count.group(2):
            raise UnitProblem('unit_mismatch', f"인용 글자의 단위는 '{count.group(2)}'입니다.")
        return 'count', sign * Decimal(count.group(1).replace(',', '')), '인용 표기', count.group(2)
    if _PLAIN.match(text):
        if '.' in text:
            if declared in _PERCENT_UNITS and table_has_percent_column(evidence_text, position):
                return 'pct', sign * Decimal(text.replace(',', '')), '표 머리 행: %', ''
            raise UnitProblem('unit_unknown', "단위 없는 소수입니다. 표 머리 행에 % 칸이 있는 표에서만 '%'로 인용할 수 있습니다.")
        header = nearest_header(evidence_text, position, earlier_chunks)
        scale = header_scale(header) if header else None
        if scale is None:
            # 원문에 단위가 빠진 개수: '13의 소송사건'(같은 문장 피고 쪽은 '49건') (실행 2fe9cb26)
            after = evidence_text[position + len(source_text.strip()):].lstrip()
            if (declared in _COUNT_UNITS and '.' not in text and not negative
                    and not re.match(r'(?:원|억|조|만|천|백|%|％)', after)):
                return ('count', Decimal(text.replace(',', '')),
                        f"원문에 단위 없음 · D가 적은 단위 '{declared}'", declared)
            raise UnitProblem('unit_unknown', '원문에서 원화 단위 머리글을 찾지 못했습니다. 단위가 붙은 글자를 인용하세요.')
        if _UNIT_WON.get(declared) != scale:
            raise UnitProblem('unit_mismatch', f"원문 머리글은 '단위: {header}'입니다.")
        return 'won', sign * Decimal(text.replace(',', '')) * scale, f'표 머리글: 단위 {header}', ''
    point = _POINT.match(text)
    if point:
        if declared.lower() not in _POINT_UNITS:
            raise UnitProblem('unit_mismatch', f"인용 글자의 단위는 퍼센트포인트(%p)입니다. unit을 '%p'로 적으세요.")
        return 'pp', sign * Decimal(point.group(1).replace(',', '')), '인용 표기', ''
    if declared.lower() in _POINT_UNITS:
        raise UnitProblem('unit_mismatch', f"인용 글자 '{source_text}'에 퍼센트포인트(%p) 표기가 없습니다.")
    mentions = read_numbers(text)
    if len(mentions) != 1 or mentions[0].raw.replace(' ', '') != text.replace(' ', ''):
        raise UnitProblem('unit_unknown', '숫자 하나와 그 단위만 인용하세요.')
    mention = mentions[0]
    declared_kind = 'pct' if declared in _PERCENT_UNITS else 'won' if declared in _UNIT_WON or declared.endswith('원') else ''
    if declared_kind != mention.kind:
        raise UnitProblem('unit_mismatch', f"인용 글자 '{source_text}'의 단위와 적은 단위 '{unit}'가 다릅니다.")
    return mention.kind, sign * mention.value, '인용 표기', ''


def chunk_loader(target_key: str, root: str | Path = 'data/processed/xml/dart') -> Callable[[str], list[str]]:
    """chunk_id → 같은 부모 문서의 앞 조각 글(가까운 것부터). 처리된 문서 파일이 없으면 빈 목록."""
    corp, year, scope, rcept = target_key.split('_')
    folder = Path(root) / corp / year / scope
    rows: list[dict] = []
    for name in (f'{rcept}_xml_chunks_v2.json', f'{rcept}_xml_chunks.json'):
        if (folder / name).exists():
            rows = json.loads((folder / name).read_text(encoding='utf-8'))
            break
    by_id = {r['chunk_id']: r for r in rows if r.get('chunk_id')}

    def earlier(chunk_id: str) -> list[str]:
        current = by_id.get(chunk_id)
        if not current:
            return []
        parent = current.get('parent_id')
        siblings = sorted((r for r in rows if r.get('parent_id') == parent), key=lambda r: r['chunk_id'])
        before = [r.get('text', '') for r in siblings if r['chunk_id'] < chunk_id]
        return before[::-1]
    return earlier


_QUOTE_REF = re.compile(r'\{(q\d+)(\|abs)?\}')


_FOREIGN = re.compile(r'USD|US\$|EUR|JPY|CNY|GBP|HKD|SGD|VND|달러|유로|위안|파운드|엔화|\$|€|¥|£', re.IGNORECASE)
FOREIGN_DETAIL = '외화 값은 아직 카드로 만들 수 없습니다. 인용과 그 숫자를 쓰는 문장 부분을 빼세요.'


def foreign_currency(source_text: str, unit: str, evidence_text: str, position: int) -> bool:
    """인용 글자·적은 단위나 원문에서 인용 바로 앞(공백 제외 6글자)에 외화 표기가 있는지."""
    if _FOREIGN.search(source_text) or _FOREIGN.search(unit):
        return True
    before = re.sub(r'\s+', '', evidence_text[max(0, position - 12):position])[-6:]
    return bool(_FOREIGN.search(before))


def register_answer(answer: DocAnswer, evidences: dict[str, dict], book: FactBook, subtopic_id: str = '',
                    earlier_chunks: Callable[[str], list[str]] = lambda chunk_id: []) -> tuple[list[Statement], list[Issue]]:
    """인용을 원문과 대조해 카드로 등록하고, 문장의 {q#}를 {F#}로 바꾼다.

    evidences는 근거 번호 → {'text', 'chunk_id'}. earlier_chunks는 chunk_id의 앞 조각 글을 돌려준다.
    통과하지 못한 인용은 카드로 만들지 않고 이슈로 남긴다. 그 인용을 쓰는 문장은 {q#}가 그대로 남아
    다음 검사(Guard ②)가 찾을 수 있다.
    """
    issues: list[Issue] = []
    fact_of: dict[str, str] = {}
    common = dict(target_key=book.target_key, subtopic_ids=[subtopic_id] if subtopic_id else [],
                  artifact='findings', retryable=True, severity='blocking')
    for quote in answer.quotes:
        location = f'{quote.key} · {quote.evidence_id}'
        evidence = evidences.get(quote.evidence_id)
        if evidence is None:
            issues.append(Issue(code='quote_evidence_missing', subject=quote.label, location=location,
                                detail=f'{quote.evidence_id}는 근거 장부에 없습니다.', **common))
            continue
        text = evidence.get('text', '')
        source_text, word = split_direction_word(quote.source_text)
        if word and quote.period == 'change' and quote.direction not in ('none', word):
            issues.append(Issue(code='direction_conflict', subject=quote.label, location=location,
                                detail=f"{quote.key} '{quote.source_text}': 인용 낱말과 밝힌 방향이 다릅니다.", **common))
            continue
        if word:   # 낱말은 떼고 숫자·단위만 카드로. 방향은 D가 밝힌 값을 쓴다
            quote = quote.model_copy(update={'source_text': source_text,
                                             'direction': quote.direction if quote.direction != 'none' else word})
        position = locate_quote(quote.source_text, text)
        if position is None:
            issues.append(Issue(code='quote_not_in_source', subject=quote.label, location=location,
                                detail=f"{quote.evidence_id} 원문에 '{quote.source_text}'가 없습니다. "
                                       '원문에 있는 글자 그대로 인용하거나 인용을 빼세요.', **common))
            continue
        if foreign_currency(quote.source_text, quote.unit, text, position):
            issues.append(Issue(code='foreign_currency', subject=quote.label, location=location,
                                detail=f"{quote.key} '{quote.source_text}': {FOREIGN_DETAIL}", **common))
            continue
        try:
            kind, value, unit_basis, unit = quote_value(
                quote.source_text, quote.unit, text, position, earlier_chunks(evidence.get('chunk_id', '')))
        except UnitProblem as problem:
            issues.append(Issue(code=problem.code, subject=quote.label, location=location,
                                detail=f"{quote.key} '{quote.source_text}': {problem.detail}", **common))
            continue
        if quote.period == 'change':
            # 부호는 D가 밝힌 방향으로 정한다. 원문 부호(△·-·괄호)와 어긋나면 막는다.
            if quote.direction == 'none':
                issues.append(Issue(code='direction_missing', subject=quote.label, location=location,
                                    detail=f"{quote.key} '{quote.source_text}': 증감 인용에 증가·감소 방향이 없습니다.",
                                    **common))
                continue
            if value < 0 and quote.direction == 'increase':
                issues.append(Issue(code='direction_conflict', subject=quote.label, location=location,
                                    detail=f"{quote.key} '{quote.source_text}': 원문은 음수인데 증가라고 했습니다.",
                                    **common))
                continue
            if value > 0 and quote.direction == 'decrease':
                value = -value
        fact = book.add(label=quote.label, period=quote.period, kind=kind, value=value, origin='source',
                        evidence_ids=[quote.evidence_id], source_text=quote.source_text,
                        unit_basis=unit_basis, unit=unit)
        fact_of[quote.key] = fact.fact_id

    def swap(match: re.Match) -> str:
        fact_id = fact_of.get(match.group(1))
        return '{' + fact_id + (match.group(2) or '') + '}' if fact_id else match.group(0)

    statements = [s.model_copy(update={'text': _QUOTE_REF.sub(swap, s.text)}) for s in answer.statements]
    declared = {q.key for q in answer.quotes}
    for key in sorted({m.group(1) for s in answer.statements for m in _QUOTE_REF.finditer(s.text)} - declared):
        issues.append(Issue(code='quote_undeclared', subject=key, location=key,
                            detail=f'문장이 가리키는 {{{key}}}가 인용 목록에 없습니다.', **common))
    return statements, issues
