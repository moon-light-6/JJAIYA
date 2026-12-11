"""사실 카드 경로의 보고서: F 작성, 숫자·근거 렌더링, 코드가 만드는 절 (docs/office_redesign_draft.md 11장).

F의 초안(run.drafts)은 `{F#}`와 `[S#]`만 쓴 원문이고 Guard ③이 이것을 검사한다.
사람이 읽는 보고서(run.report)는 assemble 때 코드가 숫자·근거·범위·한계·출처를 채워 만든다.
"""
from __future__ import annotations

from decimal import ROUND_DOWN, Decimal
import re
from typing import Awaitable, Callable, Iterable

from .facts import Fact, FactBook
from .fact_checks import EVIDENCE_ID, EVIDENCE_REF, FACT_REF, check_texts

TOPIC_HEADING = re.compile(r'^###\s+(.+?)\s*$', re.M)
CONCLUSION = '결론'
TRUNCATION_NOTE = ('금액은 억 원 아래, 비율은 소수 둘째 자리 아래를 버려 표시합니다. '
                   '그래서 표시된 값의 합계가 맞지 않을 수 있습니다.')


# ---------- 숫자 표시 (절사) ----------

def format_value(fact: Fact, absolute: bool = False, signed: bool = False) -> str:
    """9.4 표시 규칙. 표시 단위 아래는 버린다(0 쪽으로)."""
    value = abs(fact.value) if absolute else fact.value
    sign = '-' if value < 0 else ('+' if signed and value > 0 else '')
    amount = abs(value)
    if fact.kind == 'won':
        jo, eok = int(amount // 10**12), int(amount % 10**12 // 10**8)
        if jo:
            return f'{sign}{jo:,}조 {eok:,}억 원' if eok else f'{sign}{jo:,}조 원'
        if eok:
            return f'{sign}{eok:,}억 원'
        man = int(amount // 10**4)
        return f'{sign}{man:,}만 원' if man else f'{sign}{int(amount):,}원'
    if fact.kind in ('pct', 'ratio'):
        shown = amount.quantize(Decimal('0.01'), rounding=ROUND_DOWN)
        return f'{sign}{shown}' + ('%' if fact.kind == 'pct' else '배')
    return f'{sign}{int(amount):,}{fact.unit}'


def citation(fact: Fact) -> str:
    """db·source 카드는 근거 번호, calc 카드는 계산 표시."""
    if fact.origin == 'calc':
        return f'[계산 {fact.fact_id}]'
    return ''.join(f'[{e}]' for e in fact.evidence_ids)


def _short_refs(text: str) -> str:
    """[기업키.S1, 기업키.S2] → [S1][S2]. 근거 번호가 아닌 대괄호는 그대로 둔다."""
    def short(match: re.Match) -> str:
        ids = EVIDENCE_ID.findall(match.group(1))
        inner = re.sub(r'[\s,]', '', EVIDENCE_ID.sub('', match.group(1)))
        return ''.join(f'[{i}]' for i in ids) if ids and not inner else match.group(0)
    return EVIDENCE_REF.sub(short, text)


def _dedupe_refs(paragraph: str) -> str:
    """같은 문장 안에서 이미 붙은 근거 표시는 다시 붙이지 않는다."""
    out = []
    for sentence in re.split(r'(?<=[.!?])\s+', paragraph):
        seen = set()
        def keep(match: re.Match) -> str:
            if match.group(0) in seen:
                return ''
            seen.add(match.group(0))
            return match.group(0)
        out.append(re.sub(r'\[(?:S\d+|계산 F\d+)\]', keep, sentence))
    return ' '.join(out)


def render_text(text: str, book: FactBook) -> str:
    """{F#}를 값과 근거로 바꾸고 근거 표시를 짧게 한다. 없는 카드는 그대로 둔다(Guard ③이 막는다)."""
    facts = {f.fact_id: f for f in book.facts}
    def value(match: re.Match) -> str:
        fact = facts.get(match.group(1))
        return format_value(fact, absolute=bool(match.group(2))) + citation(fact) if fact else match.group(0)
    rendered = FACT_REF.sub(value, _short_refs(text))
    return '\n'.join(_dedupe_refs(line) for line in rendered.split('\n'))


# ---------- F 작성 ----------

WRITER_RULES = """당신은 재무 보고서 작성 담당 F입니다. 한 절의 본문만 한국어 문단으로 씁니다.
규칙:
- 숫자는 직접 쓰지 말고 [카드] 목록의 번호로만 씁니다: {F3}. 증가·감소 같은 방향 낱말과 함께 쓸 때는 {F3|abs}로 씁니다.
- 카드가 없는 숫자는 쓰지 않습니다. 연도·분기·기수·주석 번호는 써도 됩니다.
- 설명의 근거는 [D 문장]에 붙은 [S#]만 씁니다. 새 근거 번호를 만들지 않습니다.
- [D 문장]에 없는 원인·평가를 지어내지 않습니다. 찾지 못한 내용은 쓰지 않습니다(한계는 코드가 따로 씁니다).
- 제목, 목록 기호, 표는 쓰지 않습니다."""


def card_list(book: FactBook) -> str:
    period = {'current': '당기', 'prior': '전기', 'change': '증감'}
    return '\n'.join(f'{f.fact_id} | {f.label} | {period[f.period]} | {format_value(f)}' for f in book.facts)


Ask = Callable[[str, str], Awaitable[str]]   # (system, user) → 답


async def write_checked(ask: Ask, user: str, book: FactBook, known: set[str], fallback: str,
                        location: str) -> tuple[str, str | None]:
    """(본문, 경고). 쓰자마자 단계 2 검사를 하고, 걸리면 지적을 붙여 한 번 다시 쓴다. 또 걸리면 fallback."""
    def problems(text: str) -> list[str]:
        issues = check_texts([(location, '', p) for p in text.split('\n\n') if p.strip()], book,
                             artifact='draft', known_evidence=known)
        return [i.detail for i in issues if i.severity == 'blocking']
    try:
        text = (await ask(WRITER_RULES, user)).strip()
        found = problems(text)
        if not found and text:
            return text, None
        text = (await ask(WRITER_RULES, user + '\n\n[이전 답변]\n' + text + '\n\n[검사 지적: 고쳐서 다시 쓰세요]\n'
                          + '\n'.join(f'- {p}' for p in found))).strip()
        again = problems(text)
        if not again and text:
            return text, f'{location}: 1회 다시 써서 통과'
        return fallback, f'{location}: 검사 미통과로 D 문장 사용 ({"; ".join(again)[:200]})'
    except Exception as error:   # 예산 초과·모델 오류: D 문장으로 대신한다
        return fallback, f'{location}: 작성 실패로 D 문장 사용 ({type(error).__name__})'


def topic_statements(statements: list[dict], topic_id: str) -> list[dict]:
    return [s for s in statements if s.get('subtopic_id') == topic_id]


async def write_draft(ask: Ask, *, company: str, year: int, topics: list[dict], statements: list[dict],
                      book: FactBook, known: set[str], notes: dict[str, list[str]] | None = None) -> tuple[str, list[str]]:
    """주제별 절과 결론을 쓴 초안(카드 번호 그대로)과 경고 목록. notes는 Guard ③ 재시도 지적(절 제목별)."""
    notes = notes or {}
    sections, warnings = [], []
    cards = card_list(book)
    for topic in topics:
        mine = topic_statements(statements, topic['id'])
        if not mine:
            sections.append((topic['title'], '확보한 공시 근거로 이 주제를 확인하지 못했습니다.'))
            continue
        fallback = ' '.join(s['text'] for s in mine)
        user = (f'기업: {company}\n사업연도: {year}년\n절: {topic["title"]}\n\n[D 문장]\n'
                + '\n'.join(f'- {s["text"]}' for s in mine) + f'\n\n[카드]\n{cards}')
        if notes.get(topic['title']):
            user += '\n\n[이전 초안의 검증 지적]\n' + '\n'.join(f'- {n}' for n in notes[topic['title']])
        text, warning = await write_checked(ask, user, book, known, fallback, f'{topic["title"]}#')
        sections.append((topic['title'], text))
        if warning:
            warnings.append(warning)
    with_source = {t['title'] for t in topics if topic_statements(statements, t['id'])}
    written = [(t, x) for t, x in sections if t in with_source]
    if written:
        body = '\n\n'.join(f'[{t}]\n{x}' for t, x in written)
        fallback = ' '.join(re.split(r'(?<=[.!?])\s+', x, maxsplit=1)[0] for _, x in written)
        user = (f'기업: {company}\n사업연도: {year}년\n절: 결론 (3~5문장, 위 절의 내용만 요약)\n\n{body}\n\n[카드]\n{cards}')
        if notes.get(CONCLUSION):
            user += '\n\n[이전 초안의 검증 지적]\n' + '\n'.join(f'- {n}' for n in notes[CONCLUSION])
        text, warning = await write_checked(ask, user, book, known, fallback, f'{CONCLUSION}#')
        if warning:
            warnings.append(warning)
    else:
        text = '확보한 공시 근거가 없어 결론을 쓰지 못했습니다.'
    sections.append((CONCLUSION, text))
    return '\n\n'.join(f'### {title}\n\n{body}' for title, body in sections) + '\n', warnings


def draft_items(draft: str) -> list[tuple[str, str, str]]:
    """초안을 (위치 '절#문단번호', '', 문단)으로 나눈다. Guard ③과 재시도 지적이 같은 위치를 쓴다."""
    items, title, number = [], '본문', 0
    for paragraph in re.split(r'\n\s*\n', draft or ''):
        heading = TOPIC_HEADING.match(paragraph.strip())
        if heading:
            title, number = heading.group(1), 0
            continue
        if paragraph.strip():
            number += 1
            items.append((f'{title}#{number}', '', paragraph.strip()))
    return items


def retry_notes(issues: Iterable, target_key: str) -> dict[str, list[str]]:
    """Guard ③ 지적을 절 제목별로 모은다. 위치는 '절#문단번호'다."""
    notes: dict[str, list[str]] = {}
    for issue in issues:
        if issue.target_key == target_key and issue.artifact == 'draft' and '#' in issue.location:
            notes.setdefault(issue.location.split('#', 1)[0], []).append(issue.detail)
    return notes


# ---------- 코드가 만드는 절 ----------

def scope_section(target, request: str, topics: list[dict], mock: bool) -> str:
    scope = '연결' if target.scope == 'consolidated' else '별도'
    lines = [f'- 기업: {target.company}', f'- 사업연도: {target.fiscal_year}년 ({scope} 기준)',
             f'- 공시: 사업보고서 접수번호 {target.rcept_no}', f'- 요청: {request}',
             f'- 조사 주제: {", ".join(t["title"] for t in topics)}', f'- 표시: {TRUNCATION_NOTE}']
    if mock:
        lines.append('- 모의 실행: 실제 기업 분석 결과가 아닙니다.')
    return '\n'.join(lines)


def statements_table(book: FactBook) -> str:
    """C의 DB 카드: 항목 / 당기 / 전기 대비 증감 / 근거."""
    db = [f for f in book.facts if f.origin == 'db']
    if not db:
        return 'DB에서 확인한 재무제표 수치가 없습니다.'
    change = {f.label.removesuffix(' 증감액'): f for f in book.facts if f.origin == 'calc' and f.period == 'change'}
    lines = ['| 항목 | 당기 | 전기 대비 증감 | 근거 |', '|---|---|---|---|']
    for fact in db:
        delta = change.get(fact.label)
        lines.append(f'| {fact.label} | {format_value(fact)} | '
                     f'{format_value(delta, signed=True) if delta else "-"} | {citation(fact)} |')
    return '\n'.join(lines)


_PLAIN_WARNINGS = {
    'semantic_review_required': '숫자의 출처는 확인했지만, 원인 해석이 근거로 충분히 뒷받침되는지는 사람의 검토가 필요합니다.',
}


def limitations_section(gaps: list[dict], topics: list[dict], issues: Iterable, target_key: str) -> str:
    """D의 '찾지 못한 부분'과 질문 상태, Python 경고를 사람이 읽는 문장으로 쓴다. 이슈 코드는 쓰지 않는다."""
    from .number_provenance import reader_limitations
    lines = []
    for topic in topics:
        mine = [g for g in gaps if g.get('subtopic_id') == topic['id']]
        if not mine:
            continue
        answered = sum(g.get('status') == 'answered' for g in mine)
        missing = list(dict.fromkeys(m.strip() for g in mine for m in g.get('missing', []) if m.strip()))
        missing += [n for n in reader_limitations([f'미해결 질문: {g["question"]}' for g in mine
                                                   if g.get('status') == 'not_found']) if n not in missing]
        if answered < len(mine):
            lines.append(f'- {topic["title"]}: 질문 {len(mine)}개 중 {answered}개만 답을 모두 찾았습니다.')
        lines += [f'  - {m}' for m in missing]
    other = 0
    for issue in issues:
        if issue.target_key not in ('', target_key) or issue.severity != 'warning':
            continue
        if issue.code in _PLAIN_WARNINGS:
            lines.append(f'- {_PLAIN_WARNINGS[issue.code]}')
        elif issue.code != 'research_incomplete':
            other += 1
    if other:
        lines.append(f'- 검증 담당의 추가 검토 의견 {other}건은 승인 화면에서 확인할 수 있습니다.')
    return '\n'.join(dict.fromkeys(lines)) or '- 확인된 한계가 없습니다.'


def sources_section(book: FactBook, evidences: list[dict], used_text: str) -> str:
    """카드 표와, 보고서·카드가 쓴 근거 목록."""
    by_id = {f.fact_id: f for f in book.facts}
    def origin(fact: Fact) -> str:
        if fact.origin == 'source':
            return f"{', '.join(fact.evidence_ids)} 원문 '{fact.source_text}', {fact.unit_basis}"
        if fact.origin == 'calc':
            inputs = ', '.join(f'{by_id[i].label}({i})' for i in fact.inputs if i in by_id)
            return f'계산: {fact.formula}' + (f' · 입력 {inputs}' if inputs else '')
        return f"DB 계정 {', '.join(fact.evidence_ids)}"
    period = {'current': '당기', 'prior': '전기', 'change': '증감'}
    lines = ['#### 사실 카드', '', '| 번호 | 항목 | 값 | 출처 |', '|---|---|---|---|']
    lines += [f'| {f.fact_id} | {f.label} ({period[f.period]}) | {format_value(f)} | {origin(f)} |' for f in book.facts]
    used = set(re.findall(r'\[(S\d+)\]', used_text)) | {e for f in book.facts for e in f.evidence_ids}
    lines += ['', '#### 근거 목록', '']
    for item in evidences:
        if item['evidence_id'] not in used:
            continue
        where = item.get('title') or item.get('source_file', '')
        location = item.get('source_xpath') or (f"PDF {item['pdf_page']}쪽" if item.get('pdf_page') else item.get('chunk_id', ''))
        lines.append(f"- [{item['evidence_id']}] {where} / {location}")
    return '\n'.join(lines)


def assemble_target(run, target) -> str:
    """한 기업의 5개 절 보고서."""
    book = FactBook(target.key, [Fact.model_validate(f) for f in run.facts.get(target.key, [])])
    topics = run.plans[target.key]['subtopics']
    draft = run.drafts.get(target.key, '')
    parts = {t: '' for t in [t['title'] for t in topics] + [CONCLUSION]}
    blocks = re.split(r'^###\s+', draft, flags=re.M)
    for block in blocks:
        title, _, body = block.partition('\n')
        if title.strip() in parts:
            parts[title.strip()] = render_text(body.strip(), book)
    analysis = '\n\n'.join(f'### {t["title"]}\n\n{parts[t["title"]] or "작성된 내용이 없습니다."}' for t in topics)
    issues = run.verification.issues if run.verification else []
    limits = limitations_section(run.answer_gaps.get(target.key, []), topics, issues, target.key)
    rendered = analysis + parts[CONCLUSION]
    return '\n'.join([
        f'## {target.company} {target.fiscal_year}년 재무 분석', '',
        '### 1. 분석 범위', '', scope_section(target, run.request.request, topics, run.request.mode == 'mock'), '',
        '### 2. 재무제표 원문', '', statements_table(book), '',
        '### 3. 분석 및 해석', '', analysis.replace('### ', '#### '), '',
        '### 4. 결론 및 한계', '', '#### 결론', '', parts[CONCLUSION] or '작성된 결론이 없습니다.', '',
        '#### 한계', '', limits, '',
        '### 5. 출처 및 계산 근거', '', sources_section(book, run.evidences.get(target.key, []), rendered)])


def assemble_cards(run) -> str:
    lines = ['# SAI Research Office 보고서', '']
    for target in run.request.targets:
        lines += [assemble_target(run, target), '']
    return '\n'.join(lines)
