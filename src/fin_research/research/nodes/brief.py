"""brief 노드: 확정된 분석 조건 → 하위 주제별 조사 계획서(Brief).

① 하위 주제 목록·제목·필수 지표는 configs/report_template.yaml이 고정한다 (보고서 구성·평가 기준)
② LLM은 기업·업종·관심 영역에 맞는 질문과 추가 지표만 채운다 (BriefDraft)
③ build_brief가 템플릿에 맞춰 조립하고, LLM이 실패해도 기본 질문으로 진행한다
④ 노드는 Command로 Brief(update)와 1라운드 researcher Send(goto)를 함께 돌려준다
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal, get_args

import yaml
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.types import Command
from pydantic import BaseModel, Field

from fin_research.llm.client import PROJECT_ROOT
from fin_research.llm.output_parser import OutputParseError, ainvoke_structured
from fin_research.llm.router import get_llm_for_role
from fin_research.research.nodes.common import get_budget, load_prompt
from fin_research.research.nodes.supervisor import dispatch
from fin_research.research.request_coverage import item_names, squash
from fin_research.research.state import Brief, ClarifyResult, RequestedItem, ResearchState, SubTopic, SubtopicId
from fin_research.tools.financial_catalog import capabilities, canonical_metric, canonical_ratio, CATALOG
from fin_research.research.loop.planner import PeriodChange

TEMPLATE_PATH = PROJECT_ROOT / "configs" / "report_template.yaml"

# report_template.yaml의 id와 같아야 한다 (load_template에서 검사). 정의는 state.SubtopicId


class SubTopicDraft(BaseModel):
    id: SubtopicId = Field(description="템플릿의 하위 주제 id")
    questions: list[str] = Field(
        min_length=2, max_length=4,
        description="researcher가 공시를 검색해 답할 질문. 모두 기업명과 사업연도 포함",
    )
    metrics: list[str] = Field(
        default_factory=list, description="템플릿 필수 지표 외에 추가로 확인할 지표"
    )
    account_items: list[str] = Field(default_factory=list,max_length=20,description='추가로 정확히 조회할 실제 DB 계정명 또는 표준 ID')
    changes: list[PeriodChange] = Field(default_factory=list,max_length=20,description='기본 지표와 difference/growth_rate 연산으로 정의한 전년 대비 계산')


class BriefDraft(BaseModel):
    """LLM 출력 (템플릿 조립 전 원본)."""

    objective: str = Field(min_length=1, description="보고서 목적 한두 문장")
    requested_items: list[RequestedItem] = Field(
        default_factory=list, description="관심 영역에 이름이 나온 조사 대상 전부. 관심 영역이 없으면 빈 목록",
    )
    subtopics: list[SubTopicDraft] = Field(min_length=1, description="템플릿의 모든 하위 주제")


# ─────────────────────────── 템플릿 ───────────────────────────


@lru_cache(maxsize=1)
def load_template(path: Path = TEMPLATE_PATH) -> tuple[dict, ...]:
    """report_template.yaml의 subtopics (캐시). 형식과 SubtopicId 일치를 검사한다."""
    if not path.is_file():
        raise FileNotFoundError(f"보고서 템플릿 파일이 없습니다: {path}")
    with open(path, encoding="utf-8") as f:
        config = yaml.safe_load(f)
    subtopics = (config or {}).get("subtopics")
    if not isinstance(subtopics, list) or not subtopics:
        raise ValueError(f"report_template.yaml에 'subtopics' 목록이 없습니다: {path}")

    for item in subtopics:
        missing = {"id", "title", "required_metrics", "default_questions"} - set(item or {})
        if missing:
            raise ValueError(f"템플릿 항목에 {sorted(missing)}가 없습니다: {item}")
        if len(item["default_questions"]) < 2:
            raise ValueError(f"default_questions는 2개 이상이어야 합니다: {item['id']}")
        if not isinstance(item.get("sweep_questions", []), list):
            raise ValueError(f"sweep_questions는 목록이어야 합니다: {item['id']}")
        if not isinstance(item.get("fixed_questions", False), bool):
            raise ValueError(f"fixed_questions는 true/false여야 합니다: {item['id']}")
        for key in item.get("db_items", []):
            if canonical_metric(key) not in CATALOG:
                raise ValueError(f"템플릿의 미지원 DB 지표: {key}")
        for key in item.get("db_ratios", []):
            if canonical_ratio(key) not in capabilities()["ratios"]:
                raise ValueError(f"템플릿의 미지원 계산: {key}")

    ids = [item["id"] for item in subtopics]
    if sorted(ids) != sorted(get_args(SubtopicId)):
        raise ValueError(
            f"템플릿 id {ids}와 brief.py의 SubtopicId {list(get_args(SubtopicId))}가 다릅니다."
        )
    return tuple(subtopics)


def select_template(template: tuple[dict, ...], subtopic_ids: list[str]) -> tuple[dict, ...]:
    """요청에서 한정한 하위 주제만 템플릿 순서대로 남긴다. 한정이 없거나 맞는 id가 없으면 전체."""
    wanted = set(subtopic_ids or [])
    selected = tuple(spec for spec in template if spec["id"] in wanted)
    return selected or template


def format_years(years: list[int]) -> str:
    """[2025] → '2025년', [2023, 2024, 2025] → '2023~2025년', [2023, 2025] → '2023·2025년'"""
    if not years:
        return "최근 사업연도"
    ys = sorted(set(years))
    if len(ys) == 1:
        return f"{ys[0]}년"
    if ys == list(range(ys[0], ys[-1] + 1)):
        return f"{ys[0]}~{ys[-1]}년"
    return "·".join(map(str, ys)) + "년"


# ─────────────────────────── 조립 (순수 함수) ───────────────────────────


def _unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(s.strip() for s in items if s and s.strip()))


def _with_company(question: str, company: str) -> str:
    """루프는 질문 문장 하나만 받으므로 기업명이 없으면 앞에 붙인다."""
    return question if company in question else f"{company} {question}"


def sweep_questions(spec: dict, company: str, years_text: str, scope: str) -> list[str]:
    """템플릿이 코드로 고정해 넣는 점검 질문(sweep_questions)을 계획과 같은 문장으로 만든다."""
    scope_text = "연결" if scope == "consolidated" else "별도"
    return [q.format(company=company, years=years_text, scope=scope_text) for q in spec.get("sweep_questions", [])]


def build_brief(
    draft: BriefDraft | None, clarify: ClarifyResult, template: tuple[dict, ...]
) -> Brief:
    """LLM 초안을 템플릿 순서·제목·필수 지표에 맞춰 조립. draft가 None이면 기본 질문만 사용."""
    full_count = len(template)
    template = select_template(template, clarify.subtopic_ids)
    company = clarify.company or ""
    years_text = format_years(clarify.years)
    notes = list(clarify.notes)
    if len(template) < full_count:
        notes.append(f"요청에 따라 {', '.join(s['title'] for s in template)} 항목만 조사합니다.")

    drafted: dict[str, SubTopicDraft] = {}
    for item in (draft.subtopics if draft else []):
        drafted.setdefault(item.id, item)  # 같은 id가 여러 번이면 첫 번째만

    subtopics = []
    for spec in template:
        item = drafted.get(spec["id"])
        fixed = spec.get("fixed_questions", False)
        if item and not fixed:
            questions = item.questions
            extra_metrics = item.metrics
        else:
            scope_text = "연결" if clarify.scope == "consolidated" else "별도"
            questions = [q.format(company=company, years=years_text, scope=scope_text) for q in spec["default_questions"]]
            extra_metrics = []
        # 업계 비교·부문별 계산·미구현 금액 조회를 초기 조사 질문으로 생성하지 않는다.
        blocked = re.compile(r"동종|업계|부문별.*(?:이익률|수익성)|순이익률|(?:CAPEX|설비투자).*규모", re.I)
        accepted = [q for q in questions if not blocked.search(q)]
        if len(accepted) != len(questions):
            notes.append(f"{spec['title']}: 현재 지원 범위 밖의 질문을 기본 조사 질문으로 대체했습니다.")
        scope_text = "연결" if clarify.scope == "consolidated" else "별도"
        defaults = [q.format(company=company, years=years_text, scope=scope_text) for q in spec["default_questions"]]
        questions = _unique(accepted + [q for q in defaults if not blocked.search(q)]) if len(accepted) < 2 else accepted
        # 일반 질문만으로는 경영진 분석·주석 약정·후속사건을 놓치므로 초반 조사에 고정한다.
        sweeps = sweep_questions(spec, company, years_text, clarify.scope)
        questions = _unique(questions[:2] + sweeps + questions[2:])
        subtopics.append(SubTopic(
            id=spec["id"],
            title=spec["title"],
            questions=[_with_company(q, company) for q in _unique(questions)],
            metrics=_unique(list(spec["required_metrics"]) + list(extra_metrics)),
            fixed_questions=fixed,
            db_items=[canonical_metric(key) for key in spec.get("db_items", [])],
            db_ratios=[canonical_ratio(key) for key in spec.get("db_ratios", [])],
            account_items=_unique(item.account_items) if item else [],
            changes=[c.model_dump() for c in item.changes] if item else [],
        ))

    focus_text = f" ({', '.join(clarify.focus)} 중점)" if clarify.focus else ""
    objective = (
        draft.objective.strip() if draft
        else f"{company}의 {years_text} 재무 상태를 "
             f"{'·'.join(s['title'] for s in template)} 관점에서 분석{focus_text}"
    )
    return Brief(
        company=company,
        corp_code=clarify.corp_code,
        years=clarify.years,
        scope=clarify.scope,
        objective=objective,
        subtopics=subtopics,
        focus=clarify.focus,
        notes=notes,
    )


# ─────────────────────────── 요청 항목 빠짐 검사 ───────────────────────────

# researcher는 하위 주제마다 앞의 질문부터 이만큼만 먼저 조사한다 (questions_per_subtopic 기본값)
INVESTIGATED_QUESTIONS = 2

REWRITE_REQUEST = """요청 항목 중 다음을 묻는 질문이 없습니다: {items}
각 항목의 이름이 들어간 질문을 알맞은 하위 주제의 **맨 앞 두 질문 안에** 넣어 계획 전체를 다시 작성하세요.
'설비투자 규모'처럼 설비투자와 규모를 함께 쓴 질문, 업계 비교, 순이익률 질문은 지워집니다. 설비투자는 '설비투자 내역과 투자 대상'처럼 물으세요."""


def missing_items(items: list[RequestedItem], brief: Brief) -> list[str]:
    """요청 항목 가운데, 지원 범위 필터까지 거친 뒤 먼저 조사할 질문에 이름이 없는 것."""
    asked = squash(" ".join(q for s in brief.subtopics for q in s.questions[:INVESTIGATED_QUESTIONS]))
    return [item.name for item in items
            if (names := item_names(item)) and not any(name in asked for name in names)]


async def _cover_requested(llm, messages, draft: BriefDraft, clarify: ClarifyResult,
                           template: tuple[dict, ...]) -> Brief:
    """빠진 요청 항목이 있으면 계획을 한 번만 다시 받고, 그래도 빠지면 계획서에 알린다.

    요청 항목 목록은 계획서에 남겨 보고서를 쓸 때도 빠졌는지 확인한다.
    """
    items = {"requested_items": draft.requested_items}
    brief = build_brief(draft, clarify, template)
    missing = missing_items(draft.requested_items, brief)
    if not missing:
        return brief.model_copy(update=items)
    retry = [*messages, AIMessage(draft.model_dump_json()),
             HumanMessage(REWRITE_REQUEST.format(items=", ".join(missing)))]
    try:
        rewritten = build_brief(await ainvoke_structured(llm, retry, BriefDraft), clarify, template)
    except OutputParseError:
        pass  # 처음 계획을 그대로 쓴다
    else:
        # 처음 뽑은 항목 목록으로 다시 확인해, 목록에서 빼는 것으로는 통과하지 못하게 한다
        left = missing_items(draft.requested_items, rewritten)
        if len(left) < len(missing):
            brief, missing = rewritten, left
    if missing:
        note = f"요청한 항목 중 {', '.join(missing)}을(를) 직접 묻는 질문이 계획에 없습니다."
        items["notes"] = [*brief.notes, note]
    return brief.model_copy(update=items)


# ─────────────────────────── 노드 ───────────────────────────


def _brief_input(clarify: ClarifyResult, template: tuple[dict, ...]) -> str:
    return json.dumps({
        "company": clarify.company,
        "years": clarify.years,
        "scope": clarify.scope,
        "capabilities": capabilities(),
        "focus": clarify.focus,
        "notes": clarify.notes,
        "subtopics": [
            {"id": s["id"], "title": s["title"], "required_metrics": s["required_metrics"],
             "db_metrics": _db_labels(s), "fixed_questions": s.get("fixed_questions", False)}
            for s in template
        ],
    }, ensure_ascii=False, indent=2)


def _db_labels(spec):
    """고정 조회할 항목을 전달해 Brief는 숫자를 다시 질문하지 않게 한다."""
    return [CATALOG[canonical_metric(key)]["label"] for key in spec.get("db_items", [])] + [
        capabilities()["ratios"][canonical_ratio(key)] for key in spec.get("db_ratios", [])]


async def brief_node(state: ResearchState, config: RunnableConfig) -> Command[Literal["researcher"]]:
    clarify = state.get("clarify")
    if clarify is None or clarify.need_clarification or not clarify.company:
        # 라우팅 오류: clarify가 확정되지 않았는데 brief로 왔다
        raise ValueError("brief 노드는 확정된 clarify 결과가 있어야 실행됩니다.")

    template = load_template()
    llm = get_llm_for_role("brief", budget=get_budget(config))
    messages = [
        SystemMessage(load_prompt("brief")),
        # '~만' 요청이면 LLM에도 그 주제만 보여 준다 (build_brief도 같은 기준으로 거른다)
        HumanMessage(f"조사 조건과 하위 주제 템플릿:\n{_brief_input(clarify, select_template(template, clarify.subtopic_ids))}"),
    ]

    errors: list[str] = []
    try:
        draft = await ainvoke_structured(llm, messages, BriefDraft)
    except OutputParseError as e:
        # 기본 질문으로 진행 (데모 중 멈추지 않게)
        errors.append(f"brief: LLM 초안 실패, 기본 질문 사용 — {e}")
        brief = build_brief(None, clarify, template)
    else:
        brief = await _cover_requested(llm, messages, draft, clarify, template)

    update: dict = {"brief": brief, "round": 1, "step": "brief"}
    if errors:
        update["errors"] = errors
    # 하위 주제마다 researcher로 병렬 Send (1라운드)
    return Command(update=update, goto=dispatch(brief, brief.subtopics, 1))
