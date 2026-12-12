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
    if fact.kind in ('pct', 'ratio', 'pp'):
        shown = amount.quantize(Decimal('0.01'), rounding=ROUND_DOWN)
        return f'{sign}{shown}' + {'pct': '%', 'ratio': '배', 'pp': '%p'}[fact.kind]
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
재료는 [C 문장](검증된 재무 수치)과 [D 문장](공시 문서의 설명)입니다. 수치와 설명을 묶어 읽히는 문단으로 씁니다.
규칙:
- 숫자는 직접 쓰지 말고 [카드] 목록의 번호로만 씁니다: {F3}. 증가·감소 같은 방향 낱말과 함께 쓸 때는 {F3|abs}로 씁니다.
- 카드가 없는 숫자는 쓰지 않습니다. 연도·분기·기수·주석 번호는 써도 됩니다.
- 카드 번호 뒤의 출처 표시는 코드가 붙입니다. 설명의 근거는 [D 문장]에 붙은 [S#]만 씁니다. 새 근거 번호를 만들지 않습니다.
- [C 문장]·[D 문장]에 없는 원인·평가를 지어내지 않습니다. 찾지 못한 내용은 쓰지 않습니다(한계는 코드가 따로 씁니다).
- 제목, 목록 기호, 표는 쓰지 않습니다."""


def _topic_particle(label: str) -> str:
    """받침이 있으면 '은', 없으면 '는'. 영문 약어는 마지막 글자의 읽는 소리로(ROE→이 → '는', EBITDA→에이 → '는')."""
    last = label.strip()[-1:]
    if '가' <= last <= '힣':
        return '은' if (ord(last) - 0xAC00) % 28 else '는'
    if last.isascii() and last.isalpha():
        return '은' if last.upper() in 'LMNR' else '는'   # 엘·엠·엔·알만 받침
    if last.isdigit():
        return '은' if last in '0136789' else '는'        # 영·일·삼·육·칠·팔·구
    return '은(는)'


def ledger_statements(ledger: list[dict], book: FactBook) -> list[dict]:
    """C 장부 → 주제별 C 문장. 코드가 쓰고 숫자는 카드 번호로만 쓴다(LLM 없음).
    증감 카드는 부호를 보고 '증가/감소'를 고른다. 출처 표시는 렌더링 때 카드에서 붙는다."""
    from .facts import ledger_cards
    out, counts = [], {}
    for entry, fact in ledger_cards(ledger, book):
        topic = entry.get('subtopic_id') or ''
        if fact.period == 'change':
            base = re.sub(r'\s*증감(액|률)$', '', fact.label)
            if fact.value == 0:
                text = f'{base}{_topic_particle(base)} 전기와 같다.'
            else:
                word = '증가했다' if fact.value > 0 else '감소했다'
                text = f'{base}{_topic_particle(base)} 전기보다 {{{fact.fact_id}|abs}} {word}.'
        else:
            text = f'{fact.label}{_topic_particle(fact.label)} {{{fact.fact_id}}}이다.'
        counts[topic] = counts.get(topic, 0) + 1
        out.append({'location': f'{topic}.c#{counts[topic]}', 'subtopic_id': topic, 'text': text,
                    'evidence_ids': list(fact.evidence_ids), 'origin': 'C'})
    return out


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
                      book: FactBook, known: set[str], notes: dict[str, list[str]] | None = None,
                      c_statements: list[dict] = ()) -> tuple[str, list[str]]:
    """주제별 절과 결론을 쓴 초안(카드 번호 그대로)과 경고 목록. notes는 Guard ③ 재시도 지적(절 제목별).
    절의 재료는 C 문장(장부 카드, 코드 작성)과 D 문장. 둘 다 없을 때만 '확인하지 못했습니다'."""
    notes = notes or {}
    sections, warnings = [], []
    cards = card_list(book)
    with_source = set()
    for topic in topics:
        numbers, docs = topic_statements(list(c_statements), topic['id']), topic_statements(statements, topic['id'])
        if not numbers and not docs:
            sections.append((topic['title'], '확보한 공시 근거로 이 주제를 확인하지 못했습니다.'))
            continue
        with_source.add(topic['title'])
        fallback = ' '.join(s['text'] for s in numbers + docs)
        user = (f'기업: {company}\n사업연도: {year}년\n절: {topic["title"]}\n\n[C 문장]\n'
                + ('\n'.join(f'- {s["text"]}' for s in numbers) or '- 없음') + '\n\n[D 문장]\n'
                + ('\n'.join(f'- {s["text"]}' for s in docs) or '- 없음') + f'\n\n[카드]\n{cards}')
        if notes.get(topic['title']):
            user += '\n\n[이전 초안의 검증 지적]\n' + '\n'.join(f'- {n}' for n in notes[topic['title']])
        text, warning = await write_checked(ask, user, book, known, fallback, f'{topic["title"]}#')
        sections.append((topic['title'], text))
        if warning:
            warnings.append(warning)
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


_CODE_PARTS = ('한계', '분석 범위', '재무제표 원문', '출처')


def retry_notes(issues: Iterable, target_key: str, titles: Iterable[str] = ()) -> dict[str, list[str]]:
    """Guard ③ 지적을 절 제목별로 모은다.

    - Python 지적: 위치가 '절#문단번호'다.
    - E 지적: 위치·주제가 자유 문구다('초안 3. 분석 및 해석—재무 안정성 및 수익성'). 절 제목(titles, 결론 포함)이
      들어 있으면 그 절에, 없으면 모든 절에 준다. 코드가 쓰는 부분(한계·분석 범위·재무제표 원문·출처)만 가리키면
      F가 고칠 수 없으므로 주지 않는다 (실행 70b1a535: E 지적이 F에게 0건 전달됐다).
    """
    titles = [t for t in titles if t]
    notes: dict[str, list[str]] = {}
    for issue in issues:
        if issue.target_key != target_key or issue.artifact != 'draft':
            continue
        location = issue.location or ''
        if re.match(r'^[^#\s]+#\d+', location):
            notes.setdefault(location.split('#', 1)[0], []).append(issue.detail)
            continue
        if issue.severity != 'blocking':
            continue
        # 4절 제목 '결론 및 한계'는 결론 절을 뜻하지 않는다. 결론을 따로 적지 않으면 한계(코드 부분)로 본다
        text = re.sub(r'결론\s*및\s*한계', '한계', f'{location} {issue.subject}')
        named = [t for t in titles if t in text]
        if not named and any(part in text for part in _CODE_PARTS):
            continue
        for title in named or titles:
            notes.setdefault(title, []).append(issue.detail)
    return {k: list(dict.fromkeys(v)) for k, v in notes.items()}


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
    lines = []
    for topic in topics:
        mine = [g for g in gaps if g.get('subtopic_id') == topic['id']]
        if not mine:
            continue
        answered = sum(g.get('status') == 'answered' for g in mine)
        missing = list(dict.fromkeys(m.strip() for g in mine for m in g.get('missing', []) if m.strip()))
        # 질문은 줄이지 않고 전문을 쓴다. 줄이는 규칙이 문장을 끊은 적이 있다 (실행 70b1a535)
        missing += [NOT_FOUND + g['question'] for g in mine if g.get('status') == 'not_found']
        if answered < len(mine):
            lines.append(f'- {topic["title"]}: 질문 {len(mine)}개 중 {answered}개만 답을 모두 찾았습니다.')
        lines += [f'  - {m}' for m in missing]
        lines += [f'  - {NOT_RESEARCHED}{g["question"]}' for g in mine if g.get('status') == 'not_researched']
    # 그 밖의 검증 경고는 보고서에 쓰지 않는다. 사람 총괄은 승인 화면의 검증 결과에서 본다 (실행 70b1a535)
    for issue in issues:
        if issue.target_key in ('', target_key) and issue.severity == 'warning' and issue.code in _PLAIN_WARNINGS:
            lines.append(f'- {_PLAIN_WARNINGS[issue.code]}')
    return '\n'.join(dict.fromkeys(lines)) or '- 확인된 한계가 없습니다.'


_PERIOD = {'current': '당기', 'prior': '전기', 'change': '증감'}


def fact_cards(book: FactBook) -> list[dict]:
    """카드 표의 행(번호·항목·값·출처). 보고서 근거 절과 E 검토 자료가 같이 쓴다."""
    by_id = {f.fact_id: f for f in book.facts}

    def origin(fact: Fact) -> str:
        if fact.origin == 'source':
            return f"{', '.join(fact.evidence_ids)} 원문 '{fact.source_text}', {fact.unit_basis}"
        if fact.origin == 'calc':
            inputs = ', '.join(f'{by_id[i].label}({i})' for i in fact.inputs if i in by_id)
            return f'계산: {fact.formula}' + (f' · 입력 {inputs}' if inputs else '')
        return f"DB 계정 {', '.join(fact.evidence_ids)}"
    return [{'id': f.fact_id, 'item': f'{f.label} ({_PERIOD[f.period]})', 'value': format_value(f),
             'raw': _raw(f), 'source': origin(f)} for f in book.facts]


def _raw(fact: Fact) -> str:
    """표시 전 원값. 원화는 원 단위, %·배는 그 단위의 수."""
    unit = {'won': '원', 'pct': '%', 'ratio': '배', 'pp': '%p'}.get(fact.kind, fact.unit)
    value = fact.value if fact.kind == 'won' else fact.value.quantize(Decimal('0.000001'), rounding=ROUND_DOWN)
    return f'{value.normalize():f}{unit}'


_LEFT_REF = re.compile(r'\{(?:F|q)\d+(?:\|abs)?\}')


DISPLAY_RULES = (
    '보고서 값은 보이는 자리 아래를 버린다(반올림하지 않는다). 원화는 억 원 아래, %와 배는 소수 둘째 자리 아래를 버린다. '
    '예: 1.8396% → 1.83%, 819,768,000,000원 → 8,197억 원. 원값은 fact_cards의 raw에 있다. '
    '공시 원문 인용(원문 카드·D 문장)은 원문 표기를 따르므로 코드 계산 카드의 버린 값과 마지막 자리가 1 다를 수 있다. '
    '예: 원문 "4,717억 원 감소"와 계산 카드 4,716억 원(−471,692,386,261원). 이 차이는 오류가 아니다. '
    '%p는 퍼센트포인트(비율 값의 차이)로 %와 다른 단위다. '
    '[S#]는 근거 장부 번호, [계산 F#]는 fact_cards의 계산 카드 번호다. 계산 카드의 근거는 source에 적힌 입력 카드를 따른다. '
    '버림에 따른 자릿수 차이와 [계산 F#] 표기 자체는 오류가 아니다. 보고서 값이 fact_cards의 value와 다를 때만 오류로 판정한다. '
    '본문의 "결론 및 한계"의 한계 절은 코드가 답 상태와 경고로 쓴다. 이미 한계 절에 적힌 내용을 빠졌다고 지적하지 않는다.')


NOT_FOUND = '공시에서 확인하지 못함: '
NOT_RESEARCHED = '조사 횟수 한도로 조사하지 못함: '


def review_findings(run, key: str, findings: list[dict]) -> list[dict]:
    """cards 경로에서 E·회의가 보는 조사 결과. 딥리서치 루프 내부 기록 대신 카드 기준으로 요약·한계를 다시 쓴다.

    - 숫자 질문: 요약은 코드가 쓴 C 문장(카드 값)으로 바꾼다. 루프 원값 요약('약 3,225.412억 원')을 보이지 않는다.
    - 문서 질문(답 있음): 요약은 카드 값으로 렌더링된 D 문장, 한계는 D가 적은 missing.
    - 문서 질문(답 없음): 요약·한계는 '공시에서 확인하지 못함' 또는 '조사 횟수 한도로 조사하지 못함'.
    루프 평가기 기록('조사 종료 이유', 'C가 이미 가진 숫자 미확인')은 run에 남고 이 사본에서만 빠진다 (실행 e4d833ce).
    findings는 brief_finding 사본이며 직접 바꾼다.
    """
    book = FactBook(key, [Fact.model_validate(f) for f in run.facts.get(key, [])])
    gaps = {(g['subtopic_id'], g['question']): g['status'] for g in run.answer_gaps.get(key, [])}
    c_lines: dict[str, list[str]] = {}
    for statement in ledger_statements(run.fact_ledger.get(key, []), book):
        c_lines.setdefault(statement['subtopic_id'], []).append(render_text(statement['text'], book))
    for finding in findings:
        topic = finding['subtopic_id']
        questions = finding.get('question_results') or []
        if not questions:
            continue
        for question in questions:
            if question.get('task_kind') == 'numeric':
                if c_lines.get(topic):   # 장부는 검증 단계에서 만든다. 그 전(조사 직후 보고)에는 원래 요약을 둔다
                    question['summary'], question['limitations'] = '\n'.join(c_lines[topic]), []
                    if question.get('explanation'):
                        question['explanation'] = question['summary']
                continue
            card = question.pop('card_answer', None)   # 카드 번호({q#}) 원문은 E에게 주지 않는다. 값은 요약·카드 표에 있다
            if card:
                question['limitations'] = list(card.get('missing') or [])
            else:
                # brief_finding은 시도 기록(attempts)을 빼므로 답 상태는 register_cards가 남긴 answer_gaps에서 본다
                untried = gaps.get((topic, question['question'])) == 'not_researched'
                note = (NOT_RESEARCHED if untried else NOT_FOUND) + question['question']
                question['summary'], question['limitations'] = note, [note]
            if question.get('explanation'):   # 루프의 카드 번호 원문({q#}) 대신 E용 요약과 같게 (실행 31430714)
                question['explanation'] = question['summary']
        finding['summary'] = '\n'.join(q['summary'] for q in questions if (q.get('summary') or '').strip())
        finding['limitations'] = list(dict.fromkeys(m for q in questions for m in q.get('limitations') or []))
    return findings


def review_material(run) -> dict:
    """cards 경로에서 E가 보는 보고서 본문·카드. 본문은 실릴 모양(값·근거, 한계 절 포함)으로 주고 남은 번호는 사실대로 적는다.

    E는 카드 번호 표기를 모른다. 카드 번호 초안을 그대로 주면 장부와 연결되지 않은 표기로 읽는다 (실행 b88eec8c).
    F 초안만 주면 코드가 쓰는 한계 절을 못 봐 '한계가 없다'고 지적한다 (실행 8c96bc7d). 출처 절은 fact_cards와 겹쳐 뺀다.
    Python 검사(unknown_fact 등)는 run.drafts의 카드 번호 초안을 따로 본다.
    """
    drafts, cards = {}, {}
    for target in run.request.targets:
        key = target.key
        book = FactBook(key, [Fact.model_validate(f) for f in run.facts.get(key, [])])
        if key in run.drafts:
            body = assemble_target(run, target).split('\n### 5. 출처 및 계산 근거', 1)[0].rstrip()
            drafts[key] = _LEFT_REF.sub('(확인되지 않은 값)', body)
        cards[key] = fact_cards(book)
    return {'drafts': drafts, 'fact_cards': cards, 'display_rules': DISPLAY_RULES}


def sources_section(book: FactBook, evidences: list[dict], used_text: str) -> str:
    """카드 표와, 보고서·카드가 쓴 근거 목록."""
    lines = ['#### 사실 카드', '', '| 번호 | 항목 | 값 | 출처 |', '|---|---|---|---|']
    lines += [f"| {c['id']} | {c['item']} | {c['value']} | {c['source']} |" for c in fact_cards(book)]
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
