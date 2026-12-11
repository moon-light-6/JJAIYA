"""조사·작성 AI가 숫자를 쓸 때 근거 줄을 함께 고르게 하고, 코드는 그 줄에 숫자와 단위가 있는지만 확인한다.

완성된 문장을 나중에 해석해 어떤 계정의 숫자인지 맞히지 않는다. 그래서 부문·자회사·주석 수치도
이름 규칙 없이 같은 방법으로 확인한다. 확인되지 않은 문장만 한 번 고쳐 쓰게 하고, 그래도 안 되면 뺀다.
통과한 문장은 AI가 다시 쓰지 못하므로 고치다가 새 오류가 생기지 않는다.
숫자를 엉뚱한 뜻으로 쓰는 것(전년 값을 올해라고 하기)은 이 검사로 잡지 못한다.
"""
from __future__ import annotations

import json
import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Literal

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from fin_research.llm.budget import BudgetExceeded
from fin_research.llm.client import structured
from fin_research.llm.output_parser import OutputParseError, ainvoke_structured
from fin_research.research.text_checks import numbers_in

CITED_RULES = """

## 출력 방식 (위의 출력 형식·출처 표시 규칙보다 우선합니다)
보고서에 들어갈 문장을 JSON의 sentences 목록으로 냅니다. 한 항목에 한 문장입니다.
- [검증된 사실]에 있는 수치는 [[FACT:사실ID]]로 씁니다. 코드가 값과 출처로 바꿉니다.
- 그 밖의 숫자는 [근거 줄]에 적힌 그대로 옮기고, 그 줄 번호를 그 문장의 lines에 넣습니다. 근거 줄에 없는 숫자는 쓰지 않습니다.
- 금액 단위는 근거 줄에 표시된 단위를 그대로 씁니다. 단위를 바꾸거나 계산하지 않습니다.
- 출처 번호 [S#]와 줄 번호는 문장에 쓰지 않습니다. 코드가 출처를 붙입니다.
"""

_FACT = re.compile(r'\[\[FACT:([^\]]+)\]\](?:원|%)?')
# 결론 문장 끝에 근거 표시로 붙인 사실 토큰. 그대로 두면 숫자로 읽혀 문장이 버려진다.
TRAILING_FACTS = re.compile(r"(?:\s*\[\[FACT:[^\]]+\]\](?:원|%)?)+(?=\s*(?:[.!?\[]|$))")
_CITATION = re.compile(r'\s*\[[^\[\]]*\bS\d+\b[^\[\]]*\]')
_DECLARED_UNIT = re.compile(r'단위\s*[:：]\s*(백만원|천원|원)')
_AMOUNT = re.compile(r'(\d[\d,]*(?:\.\d+)?)\s*(백만원|천원|원)')
_NUMBER = re.compile(r'\d[\d,]*(?:\.\d+)?')
# 주석 번호·회계 기수·날짜는 수치가 아니다
_REFERENCE = re.compile(r'주석\s*\d+|제\s*\d+\s*기|\d{1,2}\s*월(?:\s*\d{1,2}\s*일)?|\d{4}\.\s?\d{1,2}\.\s?\d{1,2}')
RESEARCH_RULES = """

## 출력 방식 (위의 출처 표기 규칙보다 우선합니다)
답을 JSON의 sentences 목록으로 냅니다. 한 항목에 한 문장입니다.
- 모든 문장의 lines에 그 내용이 적힌 줄 번호를 넣습니다. 예: ['L3']
- 숫자는 그 줄에 적힌 그대로 옮깁니다. 계산하거나 단위를 바꾸지 않습니다.
- 출처 번호 [S#]와 줄 번호는 문장에 쓰지 않습니다. 코드가 출처를 붙입니다.
- 근거 줄로 확인할 수 없는 내용은 문장으로 쓰지 말고 limitations에 적습니다.
"""
# Office 조사에서만 켠다. 켜지 않은 단독 실행은 이전 방식 그대로다.
CITED_FINDINGS: ContextVar[bool] = ContextVar('cited_findings', default=False)

_LONG_ROW = 300
_WINDOW = 120


class CitedSentence(BaseModel):
    text: str = Field(description='보고서에 들어갈 한 문장')
    lines: list[str] = Field(description="이 문장의 숫자가 적힌 근거 줄 번호. 예: ['L3']. 숫자가 없으면 빈 목록")


class CitedSection(BaseModel):
    sentences: list[CitedSentence]


class SentenceFix(CitedSentence):
    number: int = Field(description='고친 문장의 번호')


class SentenceFixes(BaseModel):
    fixes: list[SentenceFix]


class CitedAnswer(BaseModel):
    status: Literal['draft', 'insufficient_evidence']
    sentences: list[CitedSentence]
    limitations: list[str] = Field(description='근거가 없어 확인하지 못한 내용')


@contextmanager
def cited_findings():
    """이 안에서 만드는 조사 답변은 문장마다 근거 줄을 확인한다."""
    token = CITED_FINDINGS.set(True)
    try:
        yield
    finally:
        CITED_FINDINGS.reset(token)


@dataclass(frozen=True)
class Line:
    source_id: str
    text: str
    unit: str | None = None  # 이 원문 조각이 밝힌 금액 단위. 여러 개이거나 없으면 None


@dataclass
class Written:
    text: str
    records: list[dict] = field(default_factory=list)
    warning: str | None = None


def source_lines(memo: str, evidences: list[dict], limit: int = 150) -> dict[str, Line]:
    """조사 메모에 나온 숫자가 실제로 적힌 원문 줄을 모은다. 표는 행, 긴 문단은 숫자 앞뒤를 잘라 쓴다."""
    wanted = numbers_in(memo)
    found: dict[str, Line] = {}
    for evidence in evidences:
        text = evidence.get('text') or ''
        units = set(_DECLARED_UNIT.findall(text))
        unit = units.pop() if len(units) == 1 else None
        for row in text.split('\n'):
            if len(row) <= _LONG_ROW:
                pieces = [row]
            else:
                pieces, covered = [], -1
                for match in _NUMBER.finditer(row):
                    if match.start() > covered and numbers_in(match[0]) & wanted:
                        covered = match.end() + _WINDOW
                        pieces.append(row[max(0, match.start() - _WINDOW):covered])
            for piece in pieces:
                piece = ' '.join(piece.split())
                if numbers_in(piece) & wanted:
                    found.setdefault(piece, Line(evidence['evidence_id'], piece, unit))
    # 아직 안 나온 숫자를 담은 줄을 먼저 넣어, 한도에 걸려도 숫자가 빠지지 않게 한다.
    first, rest, seen = [], [], set()
    for line in found.values():
        new = (numbers_in(line.text) & wanted) - seen
        (first if new else rest).append(line)
        seen |= new
    return {f'L{n}': line for n, line in enumerate((first + rest)[:limit], 1)}


def _unit_problem(number: str, unit: str, chosen: list[Line]) -> str | None:
    plain = number.replace(',', '')
    seen = []
    for line in chosen:
        if plain not in line.text.replace(',', ''):
            continue
        written = re.search(re.escape(plain) + r'\s*(백만원|천원|원|억|조|%)', line.text.replace(',', ''))
        actual = written[1] if written else line.unit
        if actual is None or actual == unit:
            return None
        seen.append(actual)
    return f'{number}의 단위는 {unit}이 아니라 {seen[0]}입니다' if seen else None


def problems_in(sentence: CitedSentence, lines: dict[str, Line], facts: dict[str, dict],
                free_numbers: set[str]) -> list[str]:
    """문장 하나의 문제. 비어 있으면 통과."""
    problems = []
    if unknown := [i for i in _FACT.findall(sentence.text) if i not in facts]:
        problems.append(f"없는 사실 번호 {', '.join(unknown)}")
    if unknown := [i for i in sentence.lines if i not in lines]:
        problems.append(f"없는 근거 줄 {', '.join(unknown)}")
    chosen = [lines[i] for i in sentence.lines if i in lines]
    bare = _REFERENCE.sub('', _CITATION.sub('', _FACT.sub('', sentence.text)))
    supported = set().union(*(numbers_in(line.text) for line in chosen))
    # 검증된 값을 번호 없이 그대로 다시 쓴 것도 맞는 숫자다.
    from sai_research_office.fact_ledger import render_fact
    supported |= set().union(*(numbers_in(render_fact(f)) for f in facts.values()))
    for number in sorted(numbers_in(bare) - supported - free_numbers):
        where = next((i for i, line in lines.items() if number in numbers_in(line.text)), None)
        problems.append(f'{number}은(는) 고른 근거 줄에 없습니다' + (f' ({where}에 있음)' if where else ''))
    if not problems:
        for number, unit in _AMOUNT.findall(bare):
            if problem := _unit_problem(number, unit, chosen):
                problems.append(problem)
    return problems


def render(sentence: CitedSentence, lines: dict[str, Line], facts: dict[str, dict]) -> str:
    """사실 번호를 값으로 바꾸고, 고른 근거 줄의 출처를 문장 끝에 붙인다."""
    from sai_research_office.fact_ledger import expand_fact_references
    body = expand_fact_references(_CITATION.sub('', sentence.text).strip(), list(facts.values())).rstrip('. ')
    sources = ''.join(f'[{i}]' for i in dict.fromkeys(lines[n].source_id for n in sentence.lines if n in lines))
    return f'{body} {sources}.' if sources else f'{body}.'


async def write_cited(llm, system: str, title: str, source: str, lines: dict[str, Line], facts: list[dict],
                      free_numbers: set[str], max_sentences: int | None = None, no_numbers: bool = False) -> Written:
    """문장마다 검사해 틀린 것만 한 번 고쳐 쓰게 하고, 끝까지 틀린 문장은 뺀다.

    no_numbers는 결론처럼 숫자를 쓰지 않는 절이다. AI가 붙인 근거 표시는 지우고 문장은 살린다.
    """
    known = {f['id']: f for f in facts if f.get('verification') == 'verified'}
    listing = '\n'.join(f"{i} ({line.source_id}{f', 단위: {line.unit}' if line.unit else ''}) {line.text}"
                        for i, line in lines.items())
    messages = [SystemMessage(system + CITED_RULES),
                HumanMessage(f'섹션: {title}\n\n{source}' + (f'\n\n[근거 줄]\n{listing}' if listing else ''))]

    def check(sentence):
        if no_numbers:
            sentence = CitedSentence(text=TRAILING_FACTS.sub('', sentence.text), lines=[])
        return sentence, problems_in(sentence, lines, known, free_numbers)

    try:
        draft = await ainvoke_structured(llm, messages, CitedSection, max_retries=1)
    except (OutputParseError, BudgetExceeded) as error:
        return Written('', warning=f'writer {title}: {type(error).__name__}')
    checked = [check(s) for s in draft.sentences[:max_sentences]]
    if failed := _failed(checked):
        try:
            reply = await ainvoke_structured(llm, _fix_request(messages, draft, failed), SentenceFixes, max_retries=1)
            _apply_fixes(checked, failed, reply.fixes, check)
        except (OutputParseError, BudgetExceeded):
            pass  # 처음 답에서 통과한 문장은 그대로 쓴다.

    kept, records = _result(title, checked, lines, known)
    removed = len(records) - len(kept)
    warning = f'writer {title}: 근거와 맞지 않는 문장 {removed}개를 뺐습니다' if removed else None
    return Written(' '.join(kept), records, warning)


def _failed(checked: list) -> dict:
    return {n: (s, p) for n, (s, p) in enumerate(checked, 1) if p}


def _fix_request(messages: list, draft: BaseModel, failed: dict) -> list:
    feedback = '\n'.join(f'{n}번 "{s.text}": {"; ".join(p)}' for n, (s, p) in failed.items())
    return messages + [
        AIMessage(draft.model_dump_json()),
        HumanMessage('아래 번호의 문장만 근거와 맞지 않습니다. 그 문장만 고쳐 fixes에 번호와 함께 내세요. '
                     '나머지 문장은 확인이 끝나 바꾸지 않습니다. 근거가 없어 고칠 수 없으면 그 번호는 빼세요.\n'
                     + feedback)]


def _apply_fixes(checked: list, failed: dict, fixes: list[SentenceFix], check) -> None:
    for fix in fixes:
        if fix.number in failed:  # 통과한 문장을 바꾸려는 답은 버린다.
            fixed = check(CitedSentence(text=fix.text, lines=fix.lines))
            if not fixed[1]:
                checked[fix.number - 1] = fixed


def _result(title: str, checked: list, lines: dict[str, Line], facts: dict[str, dict]) -> tuple[list[str], list[dict]]:
    """통과한 문장의 글과, 뺀 문장까지 담은 문장별 확인 결과."""
    kept, records = [], []
    for sentence, problems in checked:
        if problems:
            records.append({'section': title, 'text': sentence.text, 'passed': False, 'reason': '; '.join(problems)})
            continue
        text = render(sentence, lines, facts)
        kept.append(text)
        records.append({'section': title, 'text': text, 'passed': True, 'reason': '',
                        'quotes': [{'source_id': lines[n].source_id, 'line': lines[n].text} for n in sentence.lines]})
    return kept, records


def _wrap(row: str):
    """긴 문단은 띄어쓰기에서 나눠, AI가 고른 줄이 좁은 범위가 되게 한다."""
    while len(row) > _LONG_ROW:
        cut = row.rfind(' ', _LONG_ROW // 2, _LONG_ROW)
        cut = cut if cut > 0 else _LONG_ROW
        yield row[:cut]
        row = row[cut:].strip()
    if row:
        yield row


def numbered_lines(evidences: list[dict]) -> tuple[dict[str, Line], str]:
    """원문 조각의 모든 줄에 번호를 붙인다. (줄 목록, AI에게 줄 글)"""
    lines: dict[str, Line] = {}
    listing = []
    for evidence in evidences:
        text = evidence.get('text') or ''
        units = set(_DECLARED_UNIT.findall(text))
        unit = units.pop() if len(units) == 1 else None
        about = {k: v for k, v in evidence.items() if k not in ('text', 'evidence_id')}
        listing.append(f"\n[{evidence['evidence_id']}] {json.dumps(about, ensure_ascii=False, default=str)}"
                       + (f' 단위: {unit}' if unit else ''))
        for row in text.split('\n'):
            for piece in _wrap(' '.join(row.split())):
                key = f'L{len(lines) + 1}'
                lines[key] = Line(evidence['evidence_id'], piece, unit)
                listing.append(f'{key} {piece}')
    return lines, '\n'.join(listing)


def answer_cited(question: str, evidences: list[dict], model, system: str) -> tuple[str, str, list[dict], list[str]]:
    """조사 답변을 문장마다 확인하며 만든다. (상태, 답, 문장별 확인 결과, 한계)"""
    lines, listing = numbered_lines(evidences)
    free_numbers = numbers_in(question)
    for evidence in evidences:
        year = str((evidence.get('metadata') or {}).get('fiscal_year') or (evidence.get('metadata') or {}).get('year') or '')
        if year.isdigit():
            free_numbers |= {year, str(int(year) - 1)}

    def check(sentence):
        problems = problems_in(sentence, lines, {}, free_numbers)
        if not sentence.lines:
            problems.append('근거 줄이 없습니다')
        return sentence, problems

    messages = [SystemMessage(system + RESEARCH_RULES), HumanMessage(f'질문\n{question}\n\n검색 근거{listing}')]
    draft = CitedAnswer.model_validate(structured(model, CitedAnswer).invoke(messages))
    checked = [check(s) for s in draft.sentences] if draft.status == 'draft' else []
    if failed := _failed(checked):
        try:
            reply = SentenceFixes.model_validate(
                structured(model, SentenceFixes).invoke(_fix_request(messages, draft, failed)))
            _apply_fixes(checked, failed, reply.fixes, check)
        except (ValueError, BudgetExceeded):
            pass  # 처음 답에서 통과한 문장은 그대로 쓴다.

    kept, records = _result(question, checked, lines, {})
    if not kept:
        return ('insufficient_evidence', '확보한 근거로 확인되는 답변을 만들지 못했습니다.', records,
                draft.limitations)
    return 'draft', ' '.join(kept), records, draft.limitations
