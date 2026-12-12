
from __future__ import annotations

import asyncio
import json
import re
from decimal import Decimal
from typing import Literal

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END
from langgraph.types import Command

from fin_research.llm.budget import BudgetExceeded
from fin_research.llm.client import message_text
from fin_research.llm.router import get_llm_for_role
from fin_research.companies import load_companies
from fin_research.research.nodes.common import get_budget, load_prompt
from fin_research.research.nodes.outline import CONCLUSION_TITLE, SUMMARY_TITLE
from fin_research.research.nodes.supervisor import latest_by_subtopic
from fin_research.research.state import Brief, Finding, OutlineSection, ResearchNumber, ResearchState
from fin_research.tools.financial_catalog import CATALOG
from fin_research.research.text_checks import citations_in, numbers_in
from fin_research.research.cited_writing import TRAILING_FACTS, source_lines, write_cited
from fin_research.research.note_coverage import uncovered_notes
from fin_research.research.request_coverage import (drop_denials, home_topics, missing_requests, missing_statements,
                                                    summary_additions, add_prior_year)


# 검사

CONCLUSION_MAX_SENTENCES = 3
READER_CONCLUSION_MAX_SENTENCES = 5  # 사람이 읽는 보고서의 결론은 질문에 답해야 해서 더 길게 둔다
UNWRITTEN = "근거와 맞는 문장을 만들지 못해 이 항목은 비워 둡니다."
TRUNCATED_MARK = " [[잘림]]"  # 출력 한도에 걸려 끊긴 답. 검사에서 걸러 다시 쓰게 한다.
# 조사 과정의 내부 기록이라 보고서의 '확인하지 못한 내용'에 싣지 않는다.
_INTERNAL_NOTE = re.compile(r"^(조사 종료 이유:|본 답변은|미해결 질문:)|확인용\)?\.?$|DB 대조값")
# 일부 모델이 본문 대신 회의 발언 형식으로 답할 때 붙이는 자기소개
_SELF_INTRO = re.compile(r"^\s*[A-F]\s*(?:\([^)]*\))?\s*(?:의견)?입니다\.\s*(?:[^.]*?(?:작성합니다|작성하였습니다|작성했습니다)\.\s*)?")


def unwrap_reply(text: str) -> str:
    """{"speech": "..."} 형식의 답에서 본문만 꺼낸다. 꺼낼 수 없으면 그대로 두고 검사에서 거른다."""
    body = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    if not body.startswith("{"):
        return text
    try:
        speech = json.loads(body, strict=False)["speech"]
    except (ValueError, KeyError, TypeError):
        return text
    return _SELF_INTRO.sub("", speech).strip() if isinstance(speech, str) else text


# 문장 끝: 한글 바로 뒤의 마침표·물음표·느낌표 ('10.06%' 같은 소수점은 제외)
_SENTENCE_END = re.compile(r"(?<=[가-힣])[.!?](?=\s|$)")


def sentence_count(text: str) -> int:
    """'~습니다.'로 끝나는 문장 수. 마침표 없이 끝난 마지막 문장도 센다."""
    text = text.strip()
    return len(_SENTENCE_END.findall(text)) + (1 if text and not text.endswith((".", "!", "?")) else 0)


def denies_computed_ratio(note: str, facts) -> bool:
    """문서 검색에서 못 찾았다는 메모라도, DB로 이미 계산한 비율을 낼 수 없다고 쓰면 보고서가 모순된다."""
    if not re.search(r"(산출|제시|계산)할 수 없", note):
        return False
    return any(f.get("unit") == "%" and f.get("verification") == "verified" and f["label"] in note for f in facts)


def check_section(written: str, source_text:str, allowed_ids: set[str], allow_numbers: bool = True,
                  allowed_numbers: set[str] = frozenset(), max_sentences: int | None = None)->list[str]:
    """쓴 문장의 문제 목록. 비어 있으면 통과.
    allow_numbers=False면(결론) 숫자를 쓰면 안 된다. 단 allowed_numbers(분석 연도 등)는 허용한다."""
    problems=[]
    banned = numbers_in(written) - set(allowed_numbers)
    if not allow_numbers and banned:
        problems.append(f"결론에 숫자 사용:{','.join(sorted(banned))}")
    if max_sentences is not None and (count := sentence_count(written)) > max_sentences:
        problems.append(f"{count}문장 → {max_sentences}문장 이하로")
    new_numbers=numbers_in(written)- numbers_in(source_text) - set(allowed_numbers)  # 연도는 입력 머리글에 있다
    if new_numbers:
        problems.append(f"입력에 없는 숫자:{','.join(sorted(new_numbers))}")
    bad_ids=citations_in(written)- allowed_ids
    if bad_ids:
        problems.append(f"입력에 없는 출처:{','.join(sorted(bad_ids))}")
    if not written.strip():
        problems.append("빈 답변")
    if TRUNCATED_MARK in written:
        problems.append("답변이 중간에 끊겼습니다. 더 짧게 쓰세요")
    if written.lstrip().startswith(("{", "```")):
        problems.append("JSON이나 코드 블록이 아니라 본문 문장만 쓰세요")
    if '[[FACT:' in written:
        problems.append('등록되지 않았거나 잘못된 사실 참조')
    return problems

# 입력 만들기
def reader_instructions(request: str, comments: list[str]) -> str:
    """사람이 읽는 Office 보고서용 지시. 질문한 내용을 빠뜨리지 않고 목록 대신 문장으로 쓰게 한다."""
    text = (
        "\n\n## 사용자 질문\n" + " ".join(request.split()) +
        "\n- 질문에서 물은 항목의 수치나 내용이 조사 결과에 있으면 반드시 씁니다. 있는 내용을 확인하지 못했다고 쓰지 않습니다."
        "\n- 주제 섹션은 질문한 내용을 담는 데 필요하면 10문장까지 씁니다."
        f"\n- 결론은 {READER_CONCLUSION_MAX_SENTENCES}문장까지 쓰고, 첫 문장에서 질문에 직접 답합니다. 이 지시는 기본 결론의 문장 수와 비교 금지 규칙보다 우선합니다."
        "\n- 결론에는 숫자·[[FACT]]·출처 번호를 쓰지 않습니다. 입력 수치끼리의 크고 작음은 말로 씁니다(예: 1년 안에 갚아야 할 차입금이 보유 현금보다 많습니다)."
        "\n- 글머리표나 번호 목록 없이 문단으로 서술합니다."
        "\n- 확인하지 못한 점은 섹션 끝에 한두 문장으로 묶어 씁니다. [한계]의 항목을 하나씩 옮겨 적지 않습니다."
    )
    if comments:
        text += ("\n\n## 사람 총괄의 수정 의견\n" + "\n".join(f"- {comment}" for comment in comments) +
                 "\n이전 보고서를 읽은 사람의 의견이므로 반드시 반영합니다. 단, 근거에 없는 숫자나 사실은 만들지 않습니다.")
    return text


def section_source(findings:list[Finding])-> str:
    """LLM에 줄 조사 결과·근거 조각·한계. 검사도 이 글을 기준으로 한다."""

    parts=[]
    for finding in findings:
        parts.append(f"[조사 상태] {'부분 확인: 미해결 요구가 남아 있음' if finding.status == 'partial' else finding.status}")
        parts.append(f"[조사 결과]\n{finding.summary}")
        quotes=[f"{s.id}: {s.quote}" for s in finding.sources if s.quote]
        if quotes:
            parts.append("[근거 조각]\n"+"\n".join(quotes))
        if finding.limitations:
            parts.append("[한계]\n" + "\n".join(f"- {note}" for note in finding.limitations))

    return "\n\n".join(parts)

def insufficient_text(findings: list[Finding])->str:
    """근거가 없는 섹션: LLM을 부르지 않고 코드가 쓴다."""

    notes=[note for f in findings for note in f.limitations][:2]

    detail=f" ({'; '.join(notes)})" if notes else ""
    return f"확보한 공시 근거로 이 항목을 확인하지 못했습니다.{detail}"

def conclusion_fallback(done_titles: list[str], missing_titles: list[str]) -> str:
    """결론 검사 실패 시 코드가 쓰는 숫자 없는 결론."""
    text = (f"{', '.join(done_titles)} 항목은 공시 근거로 확인했으며, 세부 수치는 각 섹션에 정리했습니다."
            if done_titles else "확보한 공시 근거만으로 전체 결론을 확정하지 못했습니다.")
    if missing_titles:
        text += f" {', '.join(missing_titles)} 항목은 확인하지 못했습니다."
    return text

# 분석 범위 (LLM 없음)

SCOPE_TITLE = "분석 범위"
SCOPE_LABEL = {"consolidated": "연결", "separate": "별도"}


def _report_numbers(brief: Brief, findings: list[Finding]) -> list[tuple[int | None, str]]:
    """(사업연도, 접수번호). 실제 조사에 쓴 출처를 먼저, 없으면 companies.yaml의 수집 설정."""
    used = list(dict.fromkeys(s.rcept_no for f in findings for s in f.sources if s.rcept_no))
    if used:
        return [(None, no) for no in used]
    company = next((c for c in load_companies() if c.get("corp_code") == brief.corp_code), None)
    reports = (company or {}).get("reports") or {}
    return [(year, (reports.get(str(year)) or {}).get("rcept_no")) for year in brief.years
            if (reports.get(str(year)) or {}).get("rcept_no")]


def scope_section(brief: Brief, request: str | None, findings: list[Finding]) -> str:
    """보고서 맨 앞 '분석 범위': 이미 확정된 조건만 코드가 그대로 적는다."""
    company = f"{brief.company} (DART 고유번호 {brief.corp_code})" if brief.corp_code else brief.company
    lines = [
        f"- 대상 기업: {company}",
        f"- 사업연도: {', '.join(f'{y}년' for y in brief.years)}",
        f"- 재무제표 기준: {SCOPE_LABEL.get(brief.scope, brief.scope)}",
    ]
    request_text = " ".join((request or "").split())  # 줄바꿈을 없애 목록 모양을 유지
    if request_text:
        lines.append(f"- 사용자 요청: {request_text}")
    if brief.focus:
        lines.append(f"- 관심 영역: {', '.join(brief.focus)}")
    lines.append(f"- 조사 항목: {', '.join(s.title for s in brief.subtopics)}")
    sources = [f"DART {year}년 사업보고서 (접수번호 {no})" if year else f"DART 사업보고서 (접수번호 {no})"
               for year, no in _report_numbers(brief, findings)]
    if any(s.db_items or s.db_ratios for s in brief.subtopics):
        sources.append("DART 재무제표 계정")
    if sources:
        lines.append(f"- 원본 자료: {', '.join(sources)}")
    if brief.notes:
        lines.append("- 범위 한계:")
        lines += [f"  - {note}" for note in dict.fromkeys(brief.notes)]
    return "\n".join(lines)


# 재무제표 원문 (LLM 없음)

STATEMENTS_TITLE = "재무제표 원문"
# 표 순서와 제목. 조사 숫자의 statement_type(DART sj_div) 기준
STATEMENT_ORDER = {"BS": "재무상태표", "IS": "손익계산서", "CIS": "포괄손익계산서", "CF": "현금흐름표"}


def _won_text(value: str) -> str:
    """원 단위 금액을 반올림·단위 변환 없이 쉼표만 넣는다. '310692584812.0' → '310,692,584,812'."""
    amount = Decimal(value)
    if amount == amount.to_integral_value():
        amount = amount.quantize(Decimal(1))
    return f"{amount:,f}"


def statements_section(findings: list[Finding]) -> str:
    """조사 때 DART DB에서 읽은 계정값(원)을 재무제표별 표로 옮긴다. 비율(%)은 계산값이라 넣지 않는다."""
    numbers: dict[str, ResearchNumber] = {}
    conflicts: list[str] = []
    for finding in findings:
        for result in finding.question_results:
            for number in result.numbers:
                if number.unit != "원" or number.metric.startswith(('difference:','growth_rate:')):
                    continue
                first = numbers.setdefault(number.metric, number)
                if first is not number and Decimal(first.value) != Decimal(number.value):
                    conflicts.append(CATALOG.get(number.metric, {}).get("label", number.metric.removeprefix("account:")))
    if not numbers:
        return "DART 재무제표 DB에서 확인한 계정값이 없습니다."

    context = next(iter(numbers.values())).context
    scope = "연결" if context.scope == "consolidated" else "별도"
    lines = [f"DART 재무제표 DB · {scope} · {context.year}년 사업보고서 (접수번호 {context.rcept_no}) · 단위: 원"]
    groups: dict[str, list[ResearchNumber]] = {}
    for number in numbers.values():
        groups.setdefault(number.statement_type if number.statement_type in STATEMENT_ORDER else "", []).append(number)
    for sj_div in [*STATEMENT_ORDER, ""]:
        if sj_div not in groups:
            continue
        lines += ["", f"### {STATEMENT_ORDER.get(sj_div, '기타')}", "",
                  f"| 계정 | {context.year}년 | DART 계정명 | 출처 |", "|---|---:|---|---|"]
        shown = set()
        for number in groups[sj_div]:
            label = CATALOG.get(number.metric, {}).get("label", number.metric.removeprefix("account:"))
            # 기본 지표와 추가 조회 계정이 같은 값을 가리키면 한 줄만 싣는다
            if (label, Decimal(number.value)) in shown:
                continue
            shown.add((label, Decimal(number.value)))
            ids = ", ".join(dict.fromkeys(number.source_ids))
            lines.append(f"| {label} | {_won_text(number.value)} | {number.account_name or '-'} | "
                         f"{f'[{ids}]' if ids else '-'} |")
    if conflicts:  # 같은 계정을 서로 다른 값으로 보고한 조사 결과가 있으면 숨기지 않는다
        lines += ["", f"값이 서로 다른 조사 결과가 있어 먼저 확인한 값을 표시했습니다: {', '.join(dict.fromkeys(conflicts))}"]
    return "\n".join(lines)


# LLM 호출

async def write_one(llm,system:str,title: str, source: str, company: str, years: str,
                    retry: tuple[str, list[str]] | None = None)-> str:
    """retry=(이전 답변, 문제 목록)이면 지적을 붙여 한 번 더 쓰게 한다."""
    messages=[
        SystemMessage(system),
        HumanMessage(f"기업: {company}\n사업연도: {years}\n섹션: {title}\n\n{source}"),
    ]
    if retry:
        previous, problems = retry
        messages += [AIMessage(previous), HumanMessage(
            "위 답변이 검사를 통과하지 못했습니다: " + "; ".join(problems)
            + "\n규칙을 지켜 섹션 본문을 다시 쓰세요. 입력에 없는 숫자·출처는 쓰지 마세요.")]
    response=await llm.ainvoke(messages)
    meta = getattr(response, "response_metadata", None) or {}
    cut = meta.get("stop_reason") == "max_tokens" or meta.get("finish_reason") == "length"
    return unwrap_reply(message_text(response).strip()) + (TRUNCATED_MARK if cut else "")

async def write_checked(llm, system,title,source, allowed_ids,fallback,company,years, allow_numbers=True,
                        allowed_numbers: set[str] = frozenset(), max_sentences: int | None = None, fact_ledger=None):
    """(본문, 경고). 검사에 걸리면 지적을 붙여 1회 다시 쓰고, 그래도 실패하거나 LLM이 실패하면 fallback."""
    def check(text):
        return check_section(text, source, allowed_ids, allow_numbers, allowed_numbers, max_sentences)
    def expand(text):
        from sai_research_office.fact_ledger import expand_fact_references
        if not allow_numbers:
            text=TRAILING_FACTS.sub('',text)
        return expand_fact_references(text,fact_ledger or [])
    try:
        written=expand(await write_one(llm,system,title,source,company,years))
        problems=check(written)
        if problems:
            first_problems = problems
            written=expand(await write_one(llm,system,title,source,company,years, retry=(written, problems)))
            problems=check(written)
            if not problems:
                return written, f"writer {title}: {'; '.join(first_problems)} → 1회 다시 써서 통과"
    except BudgetExceeded as e:
        return  fallback, f"writer {title}: [예산 초과] 조사 결과 문장을 그대로 사용 ({e})"
    if problems:
        excerpt = " ".join(written.split())[:120]
        return fallback,f"writer {title}: {'; '.join(problems)} → 대체 문장 사용 (LLM 답변: {excerpt})"
    return written,None


# 노드

async def writer_node(state:ResearchState,config:RunnableConfig)->Command[Literal["__end__"]]:
    brief=state['brief']
    outline=state['outline']
    latest=latest_by_subtopic(state.get('findings') or [])
    years=",".join(f'{y}년' for y in brief.years)
    budget = get_budget(config)
    llm = None
    budget_warning = None
    try:
        if budget is not None:
            budget.check()
        if any(s.evidence_ids for s in outline.sections):
            llm = get_llm_for_role("writer", budget=budget)
    except BudgetExceeded:
        budget_warning = "writer: 예산 초과로 추가 LLM 호출 없이 확인된 조사 결과와 한계를 출력합니다."

    system=load_prompt("writer")
    reader = state.get('reader_report', False)  # 사람이 읽는 Office 보고서: 요청 반복과 조사 메모 목록을 싣지 않는다
    if reader:
        system += reader_instructions(state.get('request') or '', state.get('revision_comments') or [])
    facts=state.get('fact_ledger') or []
    from sai_research_office.fact_ledger import render_fact,ledger_table
    def fact_source(items):
        return '\n'.join(f"[[FACT:{f['id']}]] = {f['label']}: {render_fact(f)}" for f in items)
    if facts:
        system+='\n검증된 사실 목록의 수치를 쓸 때는 숫자를 재작성·환산하지 말고 [[FACT:사실ID]] 토큰을 사용한다. 코드가 검증된 값과 출처로 바꾼다. 목록 밖 원문 수치는 출처와 원문 단위를 유지하고 미검증 한계를 명시한다.'
    def findings_of(section: OutlineSection)->list[Finding]:
        return [latest[i] for i in section.subtopic_ids if i in latest]
    body=[s for s in outline.sections if s.title not in (SUMMARY_TITLE,CONCLUSION_TITLE)]
    written:dict[str,str]={}
    warnings:list[str]=[budget_warning] if budget_warning else []
    chunks = state.get('source_chunks') if reader else None  # 있으면 숫자마다 근거 줄을 확인하며 쓴다
    checks: list[dict] = []
    year_numbers = {str(y) for y in brief.years} | {str(y - 1) for y in brief.years}
    table = state.get('code_tables') or ''  # 코드가 보고서에 따로 싣는 표

    async def cited(title, source, lines, usable_facts, free_numbers, if_empty=UNWRITTEN, **options):
        """문장마다 근거를 확인하며 쓴다. 통과한 문장이 하나도 없으면 if_empty를 싣는다."""
        source = f"기업: {brief.company}\n사업연도: {years}\n\n{source}"
        if table:  # 표를 못 보면 AI는 표에 있는 금액을 '확인할 수 없다'고 쓴다.
            source += ("\n\n[보고서에 함께 실리는 표] 확인된 값이므로 이 금액을 확인할 수 없다고 쓰지 않습니다. "
                       f"금액은 그대로 옮겨 쓸 수 있습니다.\n{table}")
            if not options.get('no_numbers'):
                free_numbers = free_numbers | numbers_in(table)
        result = await write_cited(llm, system, title, source, lines, usable_facts, free_numbers, **options)
        checks.extend(result.records)
        return result.text or if_empty, result.warning

    # 같은 항목이 여러 절에 반복되지 않게, 그 항목을 물은 주제의 절에서만 쓰게 한다
    covered = {i for s in body if s.evidence_ids for i in s.subtopic_ids}
    homes = home_topics(brief.requested_items, [t for t in brief.subtopics if t.id in covered])

# ① 주제 섹션: 근거가 있는 섹션만 동시에 LLM
    async def body_section(section: OutlineSection)-> tuple[str,str,str | None]:
        findings = findings_of(section)
        if not section.evidence_ids:
            return section.title, insufficient_text(findings), None
        source = section_source(findings)
        section_facts=[f for f in facts if set(f['source_ids'])<=set(section.evidence_ids)]
        if section_facts:source+='\n\n[검증된 사실]\n'+fact_source(section_facts)
        elsewhere = [name for name, topic in homes.items() if topic not in section.subtopic_ids]
        if elsewhere and chunks is not None:
            source += f"\n\n[다른 절에서 다루는 항목] {', '.join(elsewhere)}. 이 절에는 이 항목의 내용을 쓰지 않습니다."
        fallback = "\n".join(f.summary for f in findings)
        if chunks is not None and llm is not None:
            lines = source_lines(source, [e for e in chunks if e['evidence_id'] in section.evidence_ids])
            text, warning = await cited(section.title, source, lines, section_facts, year_numbers,
                                        memo="\n".join(f.summary for f in findings))
            # 올해 값만 쓰면 크게 달라진 것이 안 보이므로, 작성 AI가 뺀 작년 값 조사 문장을 함께 넣는다
            text = add_prior_year(text, [c['text'] for f in findings for q in f.question_results
                                         for c in q.sentence_checks if c['passed']], max(brief.years))
        else:
            text, warning = await write_checked(llm, system, section.title, source, set(section.evidence_ids),
                                                fallback, brief.company, years,fact_ledger=section_facts) if llm is not None else (fallback, None)
        notes = list(dict.fromkeys(note.replace("account:", "").replace(" 표준 ID를 지정하세요.", "")
                                   for f in findings for note in f.limitations
                                   if not _INTERNAL_NOTE.search(note) and not denies_computed_ratio(note, facts)))
        if any(f.status == "partial" for f in findings):
            text = "부분 확인된 결과입니다.\n\n" + text
        if notes and not reader:
            text += "\n\n확인하지 못한 내용:\n" + "\n".join(f"- {note}" for note in notes)
        return section.title, text, warning

    for title, text, warning in await asyncio.gather(*(body_section(s) for s in body)):
        written[title] = text
        if warning:
            warnings.append(warning)

    # 요청 항목의 조사 내용이 본문에서 빠졌으면 작성 AI에게 그 부분을 더 쓰게 하고, 그래도 빠지면 조사 문장을 그대로 붙인다
    section_of = {i: s.title for s in body for i in s.subtopic_ids}
    notes = [(f.subtopic_id, c) for f in latest.values() if f.subtopic_id in section_of
             for q in f.question_results for c in q.sentence_checks]

    topics = {t.id: " ".join([t.title, *t.questions, *(n['text'] for i, n in notes if i == t.id)])
              for t in brief.subtopics if t.id in section_of}

    def gaps():
        report = "\n".join([*(written[s.title] for s in body), table])
        return (missing_requests(brief.requested_items, notes, report)
                + missing_statements(brief.requested_items, chunks, topics, report))

    restored = []
    if chunks is not None and (found := gaps()):
        restored = [item for item, _ in found]
        picked: dict[str, dict[str, dict]] = {}
        for _, related in found:
            for topic, note in related:
                picked.setdefault(section_of[topic], {})[note['text']] = note
        for title, wanted in picked.items() if llm is not None else ():
            memo = "\n".join(wanted)
            cited_ids = set(re.findall(r'\bS\d+\b', memo))
            source = (f"[이미 쓴 글]\n{written[title]}\n\n[빠진 조사 내용] 사용자가 요청한 항목인데 위 글에 없습니다. "
                      f"이 내용을 위 글에 이어 붙일 문장으로만 쓰세요. 이미 쓴 문장은 다시 쓰지 않습니다.\n{memo}")
            lines = source_lines(memo, [e for e in chunks if e['evidence_id'] in cited_ids])
            added, warning = await cited(title, source, lines, [], year_numbers, if_empty='', memo=memo)
            if added:
                written[title] += f" {added}"
            if warning:
                warnings.append(warning)
        for _, related in gaps():
            for topic, note in related[:2]:
                if note['text'] in written[section_of[topic]]:
                    continue
                written[section_of[topic]] += f" {note['text']}"
                checks.append({'section': section_of[topic], 'text': note['text'], 'passed': True, 'reason': '',
                               'quotes': note.get('quotes', [])})
        for section in body:
            written[section.title] = drop_denials(written[section.title], restored)

    # 요청 항목 여부와 관계없이, 조사 담당이 근거를 확인한 문장이 본문에서 빠졌으면 한 번 보강한다.
    # 원인·약정·위험을 초안이 누락하는 회귀를 막고, 원문이 없는 문장은 넣지 않는다.
    if chunks is not None and llm is not None and reader:
        for title, wanted in uncovered_notes(notes, section_of, written).items():
            memo = "\n".join(note['text'] for note in wanted)
            cited_ids = set(re.findall(r'\bS\d+\b', memo))
            source = (f"[이미 쓴 글]\n{written[title]}\n\n[빠진 조사 내용] 조사에서 근거를 확인했는데 위 글에 없습니다. "
                      f"이 내용을 위 글에 이어 붙일 문장으로만 쓰세요. 이미 쓴 문장은 다시 쓰지 않습니다.\n{memo}")
            lines = source_lines(memo, [e for e in chunks if e['evidence_id'] in cited_ids])
            added, warning = await cited(title, source, lines, [], year_numbers, if_empty='', memo=memo)
            if added:
                written[title] += f" {added}"
            if warning:
                warnings.append(warning)

    # ② 요약·결론: 검사를 통과한 섹션 문장만 입력으로
    done = [s for s in body if s.evidence_ids]
    body_text = "\n\n".join(f"[{s.title}]\n{written[s.title]}" for s in done)
    if facts:body_text+='\n\n[검증된 사실]\n'+fact_source(facts)
    missing = [s.title for s in body if not s.evidence_ids]
    partial = [s.title for s in done if any(f.status == "partial" for f in findings_of(s))]
    if missing:  # 근거 없는 주제를 알려 줘야 결론에서 '안정적' 같은 평가를 지어내지 않는다
        body_text += "\n\n[확인하지 못한 주제]\n" + ", ".join(missing)
    if partial:
        body_text += "\n\n[일부만 확인한 주제: 전체 검증 완료가 아님]\n" + ", ".join(partial)
    allowed = {e for s in done for e in s.evidence_ids}
    for title in (SUMMARY_TITLE, CONCLUSION_TITLE):
        if not done:
            written[title] = "확보한 공시 근거가 없어 작성하지 못했습니다."
            continue
        if title == CONCLUSION_TITLE:
            fallback = conclusion_fallback([s.title for s in done if s.title not in partial], missing)
            if partial:
                fallback += f" {', '.join(partial)} 항목은 일부만 확인했으며 미확인 내용을 추가 검토해야 합니다."
        else:
            fallback = " ".join(written[s.title].split(". ")[0].rstrip(".") + "." for s in done)
        conclusion = title == CONCLUSION_TITLE
        if chunks is not None and llm is not None:
            if conclusion:  # 결론에는 숫자를 쓰지 않는다.
                text, warning = await cited(title, body_text, {}, [], year_numbers, if_empty=fallback,
                                            max_sentences=READER_CONCLUSION_MAX_SENTENCES, no_numbers=True)
            else:  # 요약은 확인을 통과한 본문의 숫자만 다시 쓸 수 있다.
                text, warning = await cited(title, body_text, {}, facts, year_numbers | numbers_in(body_text))
        else:
            text, warning = await write_checked(
                llm, system, title, body_text, allowed, fallback, brief.company, years, allow_numbers=not conclusion,
                allowed_numbers={str(y) for y in brief.years},  # "2025년"은 금액이 아니라 분석 연도
                max_sentences=(READER_CONCLUSION_MAX_SENTENCES if reader else CONCLUSION_MAX_SENTENCES) if conclusion else None,
                fact_ledger=facts) if llm is not None else (fallback, None)
        if restored:
            text = drop_denials(text, restored)
        if not conclusion and chunks is not None:
            text = ' '.join([text, *summary_additions(brief.requested_items, text,
                                                      [written[s.title] for s in done])])
        if partial:
            text += f"\n\n일부만 확인한 주제: {', '.join(partial)}. 전체 조사 완료를 의미하지 않습니다."
        written[title] = text
        if warning:
            warnings.append(warning)

    # ③ 조립: outline 순서대로
    lines = [f"# {brief.company} 재무 분석 보고서 ({years})", "", f"## {SCOPE_TITLE}", "",
             scope_section(brief.model_copy(update={"focus": []}) if reader else brief,
                           None if reader else state.get("request"), list(latest.values())),
             "", f"## {STATEMENTS_TITLE}", "", statements_section(list(latest.values()))]
    if facts:lines+=['',ledger_table(facts)]
    for section in outline.sections:
        lines += ["", f"## {section.title}", "", written[section.title]]
    report = re.sub(r"(\[S\d+\])(?:[ \t]*\1)+", r"\1", "\n".join(lines))  # 코드와 모델이 같은 출처를 겹쳐 붙인다
    update: dict = {"report": report + "\n", "step": "writer"}
    if chunks is not None:
        update["sentence_checks"] = checks
    if warnings:
        update["errors"] = warnings
    return Command(update=update, goto=END)
