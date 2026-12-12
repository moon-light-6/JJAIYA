"""검증 담당(E)이 보고서에서 지적한 문제를 작성 담당(F)이 한 번 고친다.

지적이 틀릴 수 있으므로 그대로 믿지 않는다. 고친 문장은 작성 때와 같이 숫자가 고른 근거 줄에 있어야 하고,
고치면서 어떤 숫자가 보고서에서 아예 사라지면 안 된다. 통과하지 못한 수정은 버리고 원래 문장을 둔다.
"""
from __future__ import annotations

import re

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from fin_research.llm.output_parser import ainvoke_structured
from fin_research.research.cited_writing import (CITED_RULES, REFERENCE, CitedSentence, Line, numbered_lines,
                                                problems_in, render, unit_of)
from fin_research.research.nodes.outline import CONCLUSION_TITLE, SUMMARY_TITLE
from fin_research.research.nodes.writer import UNWRITTEN
from fin_research.research.text_checks import numbers_in

SYSTEM = """당신은 재무 보고서의 작성 담당입니다. 검증 담당이 보고서를 읽고 남긴 지적을 반영합니다.

- 지적이 근거 줄로 확인될 때만 고칩니다. 지적이 틀렸거나 근거 줄로 확인할 수 없으면 건너뜁니다.
- 문장을 고칠 때는 sentence에 그 문장 번호를 넣고, 원래 문장의 내용을 빠뜨리지 않은 새 문장을 text에 씁니다.
- 빠진 내용을 더할 때는 sentence에 0, section에 본문 절 이름을 넣습니다. 요약과 결론에는 문장을 더하지 않습니다.
- text에는 문장 하나만 쓰고, lines에는 그 문장의 내용이 적힌 줄만 넣습니다.
- 지적과 관계없는 문장은 바꾸지 않습니다.
- 표에 대한 지적은 고칠 수 없으므로 건너뜁니다."""

_MAX_ISSUE_LINES = 250
_SOURCE_ID = re.compile(r'(?<![A-Za-z0-9_])S\d+(?![A-Za-z0-9_])')  # 'S122상'처럼 한글이 붙어도 찾는다


class ReviewEdit(BaseModel):
    issue: int = Field(description='반영한 지적 번호')
    sentence: int = Field(description='바꿀 문장 번호. 새 문장을 더할 때는 0')
    section: str = Field(description='문장이 들어갈 절 이름')
    text: str = Field(description='새 문장 하나')
    lines: list[str] = Field(description="새 문장의 내용이 적힌 근거 줄 번호. 예: ['L3']")


class ReviewEdits(BaseModel):
    edits: list[ReviewEdit]


def _section_span(draft: str, title: str) -> tuple[int, int] | None:
    """보고서에서 '## 제목' 절 본문의 시작과 끝."""
    head = re.search(rf'^## {re.escape(title)}[ \t]*$', draft, re.M)
    if not head:
        return None
    following = re.search(r'^## ', draft[head.end():], re.M)
    return head.end(), head.end() + following.start() if following else len(draft)


def _section_text(draft: str, title: str) -> str:
    span = _section_span(draft, title)
    return draft[span[0]:span[1]] if span else ''


def empty_sections(draft: str) -> list[str]:
    """작성에 실패해 비어 있는 절."""
    return [title for title in re.findall(r'^## (.+?)[ \t]*$', draft, re.M) if UNWRITTEN in _section_text(draft, title)]


def editable_sentences(draft: str, checks: list[dict]) -> list[dict]:
    """AI가 썼고 보고서에 그대로 남아 있는 문장. 코드가 만든 표와 안내문은 고치지 않는다."""
    found = []
    for record in checks:
        span = _section_span(draft, record['section']) if record['passed'] else None
        if span and record['text'] in draft[span[0]:span[1]]:
            found.append(record)
    return found


def _source_lines(sentences: list[dict], issues: list[dict], evidences: list[dict]) -> dict[str, Line]:
    """지적이 가리킨 원문의 모든 줄과, 지금 문장들이 근거로 고른 줄."""
    named = set(_SOURCE_ID.findall(' '.join(i['detail'] for i in issues)))
    by_id = {e['evidence_id']: e for e in evidences}
    lines = list(numbered_lines([e for e in evidences if e['evidence_id'] in named])[0].values())[:_MAX_ISSUE_LINES]
    seen = {(line.source_id, line.text) for line in lines}
    for record in sentences:
        for quote in record.get('quotes', []):
            source, text = quote['source_id'], quote['line']
            if (source, text) in seen or source not in by_id:
                continue
            seen.add((source, text))
            lines.append(Line(source, text, unit_of(by_id[source].get('text') or '', text)))
    return {f'L{n}': line for n, line in enumerate(lines, 1)}


def _request(sentences: list[dict], issues: list[dict], lines: dict[str, Line], facts: dict[str, dict],
             empty: list[str]) -> str:
    from .fact_ledger import render_fact
    parts = ['[검증 담당의 지적]']
    parts += [f"{n}. ({i.get('location') or '위치 미지정'}) {i['detail']}" for n, i in enumerate(issues, 1)]
    parts += ['', '[보고서 문장]']
    parts += [f"{n}. [{s['section']}] {s['text']}" for n, s in enumerate(sentences, 1)]
    if empty:
        parts += ['', f"[비어 있는 절] 문장을 더해 채울 수 있습니다: {', '.join(empty)}"]
    if facts:
        parts += ['', '[검증된 사실]']
        parts += [f"[[FACT:{i}]] = {f['label']}: {render_fact(f)}" for i, f in facts.items()]
    parts += ['', '[근거 줄]']
    parts += [f"{i} ({line.source_id}{f', 단위: {line.unit}' if line.unit else ''}) {line.text}"
              for i, line in lines.items()]
    return '\n'.join(parts)


def _figures(text: str) -> set[str]:
    return numbers_in(_SOURCE_ID.sub('', text))


def _loses_numbers(draft: str, old: str, new: str) -> bool:
    """문장의 숫자가 줄었는데, 빠진 숫자가 보고서 어디에도 남지 않는가.

    전체 합계를 세부 항목에 잘못 붙인 문장처럼, 다른 곳에 있는 숫자를 빼는 것은 올바른 수정이다.
    """
    before, after = _figures(old), _figures(new)
    if len(after) >= len(before):
        return False
    return not after or bool(before - after - _figures(draft.replace(old, new, 1)))


def apply_edits(draft: str, checks: list[dict], sentences: list[dict], edits: list[ReviewEdit],
                lines: dict[str, Line], facts: dict[str, dict], years: set[str], issue_count: int):
    """확인을 통과한 수정만 반영한다. (보고서, 문장별 확인 결과, 반영 내역, 버린 내역)"""
    checks, applied, rejected, changed = list(checks), [], [], set()
    for edit in edits:
        old = sentences[edit.sentence - 1] if 0 < edit.sentence <= len(sentences) else None
        section = old['section'] if old else edit.section
        sentence = CitedSentence(text=edit.text.strip(), lines=edit.lines)
        conclusion = section == CONCLUSION_TITLE
        if conclusion:  # 결론에는 숫자와 출처를 쓰지 않는다.
            sentence = CitedSentence(text=sentence.text, lines=[])
        problems = problems_in(sentence, lines, facts, years)
        if not 0 < edit.issue <= issue_count:
            problems.append('없는 지적 번호')
        if edit.sentence and not old:
            problems.append('없는 문장 번호')
        if edit.sentence in changed:
            problems.append('이미 고친 문장')
        current = _section_text(draft, section)
        written = [c['text'] for c in checks if c['passed'] and c['section'] == section and c['text'] in current]
        # 요약은 본문을 추린 것이라 새 내용을 덧붙이지 않는다. 비어 있을 때만 채운다
        closed = conclusion or (section == SUMMARY_TITLE and UNWRITTEN not in current)
        if not old and (closed or not (written or UNWRITTEN in current)):
            problems.append('문장을 더할 수 없는 절')
        if not sentence.text:
            problems.append('빈 문장')
        elif conclusion and ('[[FACT:' in sentence.text or numbers_in(REFERENCE.sub('', sentence.text)) - years):
            problems.append('결론에 숫자 사용')
        elif not conclusion and not sentence.lines and '[[FACT:' not in sentence.text:
            problems.append('근거 줄이 없습니다')
        text = render(sentence, lines, facts) if not problems else sentence.text
        if not problems and old and _loses_numbers(draft, old['text'], text):
            problems.append('원래 문장의 숫자가 빠졌습니다')
        if not problems and text in draft:
            problems.append('이미 있는 문장')
        span = None if problems else _section_span(draft, section)
        if not problems and (span is None or (old and old['text'] not in draft[span[0]:span[1]])):
            problems.append('보고서에서 위치를 찾지 못함')
        if problems:
            rejected.append({'issue': edit.issue, 'text': edit.text, 'reason': '; '.join(problems)})
            continue
        body = draft[span[0]:span[1]]
        if old:
            body = body.replace(old['text'], text, 1)
            changed.add(edit.sentence)
        elif UNWRITTEN in body:  # 비어 있던 절은 안내문 자리에 넣는다
            body = body.replace(UNWRITTEN, text, 1)
        else:  # 그 절의 마지막 AI 문장 뒤에 붙인다
            last = max(written, key=body.rfind)
            end = body.rfind(last) + len(last)
            body = f'{body[:end]} {text}{body[end:]}'
        draft = draft[:span[0]] + body + draft[span[1]:]
        record = {'section': section, 'text': text, 'passed': True, 'reason': '',
                  'quotes': [{'source_id': lines[n].source_id, 'line': lines[n].text} for n in sentence.lines]}
        if old:
            checks[next(n for n, c in enumerate(checks) if c is old)] = record
        else:
            checks.append(record)
        applied.append({'issue': edit.issue, 'section': section, 'before': old['text'] if old else '', 'after': text})
    return draft, checks, applied, rejected


async def revise_draft(llm, draft: str, checks: list[dict], issues: list[dict], evidences: list[dict],
                       ledger: list[dict], year: int):
    """지적을 한 번 반영한다. 고칠 문장이 없으면 모델을 부르지 않는다."""
    sentences, empty = editable_sentences(draft, checks), empty_sections(draft)
    if not issues or not (sentences or empty):
        return draft, checks, [], []
    facts = {f['id']: f for f in ledger if f.get('verification') == 'verified'}
    lines = _source_lines(sentences, issues, evidences)
    reply = await ainvoke_structured(
        llm, [SystemMessage(SYSTEM + CITED_RULES.replace('sentences 목록', 'edits 목록')),
              HumanMessage(_request(sentences, issues, lines, facts, empty))], ReviewEdits, max_retries=1)
    return apply_edits(draft, checks, sentences, reply.edits, lines, facts, {str(year), str(year - 1)}, len(issues))
