
from __future__ import annotations

import asyncio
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
from fin_research.research.note_coverage import uncovered_notes
from fin_research.research.state import Brief, Finding, OutlineSection, ResearchNumber, ResearchState
from fin_research.tools.financial_catalog import CATALOG
from fin_research.research.text_checks import citations_in, numbers_in
from fin_research.research.cited_writing import TRAILING_FACTS


# 검사

CONCLUSION_MAX_SENTENCES = 3
READER_CONCLUSION_MAX_SENTENCES = 5
UNWRITTEN = "근거와 맞는 문장을 만들지 못해 이 항목은 비워 둡니다."
# 문장 끝: 한글 바로 뒤의 마침표·물음표·느낌표 ('10.06%' 같은 소수점은 제외)
_SENTENCE_END = re.compile(r"(?<=[가-힣])[.!?](?=\s|$)")


def sentence_count(text: str) -> int:
    """'~습니다.'로 끝나는 문장 수. 마침표 없이 끝난 마지막 문장도 센다."""
    text = text.strip()
    return len(_SENTENCE_END.findall(text)) + (1 if text and not text.endswith((".", "!", "?")) else 0)


def check_section(written: str, source_text:str, allowed_ids: set[str], allow_numbers: bool = True,
                  allowed_numbers: set[str] = frozenset(), max_sentences: int | None = None)->list[str]:
    """쓴 문장의 문제 목록. 비어 있으면 통과.
    allow_numbers=False면(결론) 숫자를 쓰면 안 된다. 단 allowed_numbers(분석 연도 등)는 허용한다."""
    problems=[]
    from fin_research.research.report_output import format_problems
    problems.extend(format_problems(written))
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
    if '[[FACT:' in written:
        problems.append('등록되지 않았거나 잘못된 사실 참조')
    return problems

# 입력 만들기
def section_source(findings:list[Finding], max_quote_chars:int|None=None)-> str:
    """LLM에 줄 조사 결과·근거 조각·한계. 검사도 이 글을 기준으로 한다."""

    parts=[]
    quoted=0
    omitted=0
    for finding in findings:
        parts.append(f"[조사 상태] {'부분 확인: 미해결 요구가 남아 있음' if finding.status == 'partial' else finding.status}")
        parts.append(f"[조사 결과]\n{finding.summary}")
        quotes=[]
        for source in finding.sources:
            if not source.quote:
                continue
            if max_quote_chars is not None and quoted + len(source.quote) > max_quote_chars:
                omitted+=1
                continue
            quotes.append(f"{source.id}: {source.quote}")
            quoted+=len(source.quote)
        if quotes:
            parts.append("[근거 조각]\n"+"\n".join(quotes))
        if finding.limitations:
            parts.append("[한계]\n" + "\n".join(f"- {note}" for note in finding.limitations))

    if omitted:
        parts.append(f'[전달 범위] 원문 조각 {omitted}개는 이번 작성 입력에서 제외했습니다. '
                     '원문은 근거 장부에 보존되어 있으며 미검토 내용을 확인했다고 쓰지 않습니다.')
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
                    conflicts.append(CATALOG.get(number.metric, {}).get("label", number.metric))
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
        for number in groups[sj_div]:
            label = CATALOG.get(number.metric, {}).get("label", number.metric)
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
    return message_text(response).strip()

async def write_checked(llm, system,title,source, allowed_ids,fallback,company,years, allow_numbers=True,
                        allowed_numbers: set[str] = frozenset(), max_sentences: int | None = None, fact_ledger=None,
                        section_cache=None, cache_dependencies=None):
    """(본문, 경고). 검사에 걸리면 지적을 붙여 1회 다시 쓰고, 그래도 실패하거나 LLM이 실패하면 fallback."""
    def check(text):
        return check_section(text, source, allowed_ids, allow_numbers, allowed_numbers, max_sentences)
    def expand(text):
        from sai_research_office.fact_ledger import expand_fact_references
        if not allow_numbers:
            text = TRAILING_FACTS.sub('', text)
        return expand_fact_references(text,fact_ledger or [])
    def prepared(raw):
        """형식 포장만 코드로 해제한 뒤 같은 숫자·출처 검사를 적용한다."""
        from fin_research.research.report_output import normalize_section,ReportBodyError
        try:
            text=expand(normalize_section(raw,title,allowed_ids))
            return text,check(text)
        except ReportBodyError as exc:
            return raw,[str(exc)]
    def fallback_body():
        """대체 문장에도 본문 계약을 적용해 이전 조사 JSON을 그대로 노출하지 않는다."""
        from fin_research.research.report_output import normalize_section
        return expand(normalize_section(fallback,title,allowed_ids))
    cache_key = None
    if section_cache is not None:
        from hashlib import sha256
        import json
        from pathlib import Path
        from fin_research.llm.client import load_model_config,model_label
        from fin_research.llm.agent_scope import MODEL_OPTIONS
        from fin_research.llm.generation_policy import POLICY_VERSION
        cache_key = 'writer_section:'+sha256(json.dumps([Path(__file__).read_text(encoding='utf-8'),
            model_label(llm),load_model_config()['models'],MODEL_OPTIONS.get(),system,title,source,company,years,
            sorted(allowed_ids),allow_numbers,sorted(allowed_numbers),max_sentences,fact_ledger,cache_dependencies,
            POLICY_VERSION,load_model_config().get('generation')],
            ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()
        saved = section_cache.get(cache_key)
        if saved and not check(saved['text']):
            # 출처·입력·정책이 같은 절만 재사용하고 현재 출처·숫자 검사도 다시 실행한다.
            return saved['text'],saved.get('warning')
    def remember(text, warning):
        """검사를 통과한 모델 본문만 저장한다. 예산 부족 대체 문장은 캐시하지 않는다."""
        if section_cache is not None:
            section_cache[cache_key] = {'text':text,'warning':warning,'method':'validated_writer_section'}
        return text,warning
    try:
        written,problems=prepared(await write_one(llm,system,title,source,company,years))
        if problems:
            first_problems = problems
            written,problems=prepared(await write_one(llm,system,title,source,company,years, retry=(written, problems)))
            if not problems:
                return remember(written, f"writer {title}: {'; '.join(first_problems)} → 1회 다시 써서 통과")
    except BudgetExceeded as e:
        from fin_research.llm.budget import ProviderLimitViolation
        if isinstance(e,ProviderLimitViolation):
            raise
        return fallback_body(), f"writer {title}: [예산 초과] 조사 결과 문장을 그대로 사용 ({e})"
    if problems:
        return fallback_body(),f"writer {title}: {'; '.join(problems)} → 대체 문장 사용 (모델 원출력은 보고서에 포함하지 않음)"
    return remember(written,None)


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
    facts=state.get('fact_ledger') or []
    cache_options = ((config or {}).get('configurable') or {})
    section_cache = cache_options.get('writer_cache')
    cache_lineage = cache_options.get('writer_cache_lineage',[])
    cache_context = cache_options.get('writer_cache_context')
    format_corrections = cache_options.get('writer_format_corrections',{})
    review_corrections = cache_options.get('writer_review_corrections', {})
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
# ① 주제 섹션: 근거가 있는 섹션만 동시에 LLM
    async def body_section(section: OutlineSection)-> tuple[str,str,str | None]:
        findings = findings_of(section)
        if not section.evidence_ids:
            return section.title, insufficient_text(findings), None
        source = section_source(findings, max_quote_chars=8000 if getattr(budget,'supports_reservations',False) else None)
        if format_corrections.get(section.title):
            source+='\n\n[이 절의 형식 보완 요청: 수치·사실 변경 지시가 아님]\n'+'\n'.join(format_corrections[section.title])
        corrections = list(dict.fromkeys(note for f in findings for note in review_corrections.get(f.subtopic_id, [])))
        if corrections:
            source += '\n\n[검사 보완 지시: 원문 근거 또는 확정된 재무 주장이 아님]\n' + '\n'.join(corrections)
            source += '\n지적된 값은 원문과 검증된 사실로 확인한 후에만 본문에 사용한다. 검사 의견이나 예시 숫자를 본문·한계·요약에 복사하지 않는다.'
        section_facts=[f for f in facts if set(f['source_ids'])<=set(section.evidence_ids)]
        if section_facts:source+='\n\n[검증된 사실]\n'+fact_source(section_facts)
        fallback = "\n".join(f.summary for f in findings)
        text, warning = await write_checked(llm, system, section.title, source, set(section.evidence_ids),
            fallback, brief.company, years,fact_ledger=section_facts,section_cache=section_cache,
            cache_dependencies=[cache_context,[f.model_dump(mode='json') for f in findings],
                [e for e in cache_lineage if e.get('evidence_id') in section.evidence_ids]]) if llm is not None else (fallback, None)
        notes = list(dict.fromkeys(note for f in findings for note in f.limitations))
        if any(f.status == "partial" for f in findings):
            text = "부분 확인된 결과입니다.\n\n" + text
        if notes:
            text += "\n\n확인하지 못한 내용:\n" + "\n".join(f"- {note}" for note in notes)
        return section.title, text, warning

    for title, text, warning in await asyncio.gather(*(body_section(s) for s in body)):
        written[title] = text
        if warning:
            warnings.append(warning)

    # 일반 보고서에서도 조사 단계가 근거까지 확인한 원인·약정·위험 문장은 본문에 남긴다.
    # 새 작성 계약의 숫자·출처 검사를 그대로 거친 뒤, 모델 호출 불가 시 확인된 원문 문장을 보존한다.
    section_of = {topic_id: section.title for section in body for topic_id in section.subtopic_ids}
    confirmed_notes = [(finding.subtopic_id, check)
                       for finding in latest.values() if finding.subtopic_id in section_of
                       for result in finding.question_results for check in result.sentence_checks]
    for title, wanted in uncovered_notes(confirmed_notes, section_of, written).items():
        memo = '\n'.join(note['text'] for note in wanted)
        section = next(section for section in body if section.title == title)
        fallback = memo
        if llm is None:
            added, warning = fallback, None
        else:
            added, warning = await write_checked(
                llm, system, title,
                f"[이미 쓴 글]\n{written[title]}\n\n[빠진 조사 내용]\n{memo}",
                set(section.evidence_ids), fallback, brief.company, years,
                fact_ledger=[], section_cache=section_cache,
                cache_dependencies=[cache_context, memo, 'confirmed_note_coverage'])
        if added and added not in written[title]:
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
        section_input = body_text
        if format_corrections.get(title):
            section_input+='\n\n[이 절의 형식 보완 요청: 수치·사실 변경 지시가 아님]\n'+'\n'.join(format_corrections[title])
        text, warning = await write_checked(
            llm, system, title, section_input, allowed, fallback, brief.company, years, allow_numbers=not conclusion,
            allowed_numbers={str(y) for y in brief.years},  # "2025년"은 금액이 아니라 분석 연도
            max_sentences=CONCLUSION_MAX_SENTENCES if conclusion else None,fact_ledger=facts,
            section_cache=section_cache,cache_dependencies=[cache_context,cache_lineage]) if llm is not None else (fallback, None)
        if partial:
            text += f"\n\n일부만 확인한 주제: {', '.join(partial)}. 전체 조사 완료를 의미하지 않습니다."
        written[title] = text
        if warning:
            warnings.append(warning)

    # ③ 조립: outline 순서대로
    lines = [f"# {brief.company} 재무 분석 보고서 ({years})", "", f"## {SCOPE_TITLE}", "",
             scope_section(brief, state.get("request"), list(latest.values())),
             "", f"## {STATEMENTS_TITLE}", "", statements_section(list(latest.values()))]
    if facts:lines+=['',ledger_table(facts)]
    for section in outline.sections:
        lines += ["", f"## {section.title}", "", written[section.title]]
    update: dict = {"report": "\n".join(lines) + "\n", "step": "writer"}
    if warnings:
        update["errors"] = warnings
    return Command(update=update, goto=END)
