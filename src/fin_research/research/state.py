"""Deep Research 그래프의 state와 노드 간 데이터 구조.

- 내용물(LLM 출력·노드 간 데이터)은 Pydantic → invoke_structured로 바로 검증
- 그래프 state는 TypedDict → 노드는 바꾼 칸만 dict로 반환
- Budget, LLM 객체, 근거 원문은 state에 넣지 않는다 (직렬화 불가·용량)
  · Budget·실행 설정 → config["configurable"]
  · 근거 원문 → Evidence Registry, state에는 ID만
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field
from typing_extensions import NotRequired, TypedDict
from fin_research.tools.financial_models import FinancialContext


# ─────────────────────────────────────────────
# 리듀서
# ─────────────────────────────────────────────

def override_reducer(current: list | None, new: Any) -> list:
    """기본은 이어 붙이기, {"type": "override", "value": [...]}이면 통째로 교체.

    - 병렬 researcher 결과 모으기:  {"findings": [f1]}
    - 2라운드 재분배 전 초기화:     {"findings": {"type": "override", "value": []}}
    """
    if isinstance(new, dict) and new.get("type") == "override":
        return list(new.get("value") or [])
    return (current or []) + (new or [])


# ─────────────────────────────────────────────
# 내용물 (Pydantic)
# ─────────────────────────────────────────────

# report_template.yaml의 하위 주제 id (brief.load_template에서 일치 검사)
SubtopicId = Literal["profitability", "stability", "cashflow", "risk"]


class ClarifyResult(BaseModel):
    """clarify 노드 출력. 1차 구현은 LLM 질문 대신 검증·정규화."""

    need_clarification: bool = Field(description="사용자에게 되물어야 하면 True")
    question: str = Field("", description="need_clarification일 때 사용자에게 보낼 질문")
    company: str | None = Field(None, description="정규화된 기업명 (companies.yaml 기준)")
    corp_code: str | None = Field(None, description="DART 기업 고유번호 8자리")
    years: list[int] = Field(default_factory=list, description="분석 대상 사업연도")
    scope: Literal["consolidated", "separate"] = "consolidated"
    focus: list[str] = Field(default_factory=list, description="사용자가 특히 요청한 관심 영역")
    subtopic_ids: list[SubtopicId] = Field(
        default_factory=list,
        description="조사할 하위 주제만 한정할 때의 id. 비어 있으면 템플릿 전체를 조사한다",
    )
    notes:list[str]=Field(default_factory=list, description='진행은 하지만 알려야 할 사항. 예: 일부 연도 자료 없음')

class SubTopic(BaseModel):
    """researcher 하나가 맡는 하위 주제. (open_deep_research의 ConductResearch 대신)"""

    id: str = Field(description="영문 소문자 식별자. 예: profitability")
    title: str = Field(description="보고서 섹션 제목. 예: 수익성")
    questions: list[str] = Field(description="researcher가 답해야 할 구체 질문 2~4개")
    metrics: list[str] = Field(default_factory=list, description="확인할 지표. 예: 매출액, 영업이익률")
    fixed_questions: bool = False
    db_items: list[str] = Field(default_factory=list)
    db_ratios: list[str] = Field(default_factory=list)
    account_items: list[str] = Field(default_factory=list)
    changes: list[dict] = Field(default_factory=list)


class RequestedItem(BaseModel):
    """사용자 요청에 이름이 나온 조사 대상. 계획과 보고서에서 빠지지 않았는지 확인할 때 쓴다."""

    name: str = Field(
        description="관심 영역에서 조사해 달라고 한 대상. '원인'·'규모'·'위험' 같은 말을 뺀 짧은 명사. "
                    "예: '설비투자 규모' → 설비투자, '배당 여력' → 배당",
    )
    aliases: list[str] = Field(
        default_factory=list,
        description="공시나 질문에 대신 쓰이는 같은 뜻의 이름. 예: 설비투자 → CapEx, 미청구공사 → 계약자산",
    )


class Brief(BaseModel):
    """brief 노드 출력: 조사 계획서. (open_deep_research의 ResearchQuestion을 구조화)"""

    company: str
    corp_code: str | None = None
    years: list[int]
    scope: Literal["consolidated", "separate"] = "consolidated"
    objective: str = Field(description="보고서 목적 한두 문장")
    subtopics: list[SubTopic] = Field(min_length=1)
    focus: list[str] = Field(default_factory=list, description="사용자가 특히 요청한 관심 영역")
    notes: list[str] = Field(default_factory=list, description="조사 범위의 한계. 예: 2023~2024년 자료 없음")
    requested_items: list[RequestedItem] = Field(default_factory=list)


class EvidenceRef(BaseModel):
    """Finding이 인용한 근거의 위치 (Evidence Registry 전 임시: 원문 대신 출처만 보관)."""

    id: str = Field(description="전역 근거 ID. 예: profitability.r1.q1.S1")
    source_file: str | None = None
    pdf_page: int | None = None
    chunk_id: str | None = None
    source_xpath: str | None = None
    title: str | None = None
    rcept_no: str | None = None
    account_id: str | None = None
    account_name: str | None = None
    quote: str | None = None

    @classmethod
    def from_evidence(cls, evidence):
        """공통 장부 근거를 원문 전체 대신 위치 정보로 변환한다."""
        return cls(id=evidence.evidence_id, source_file=evidence.source_file,
                   pdf_page=evidence.pdf_page, chunk_id=evidence.chunk_id,
                   source_xpath=evidence.source_xpath, title=evidence.title)


class ResearchNumber(BaseModel):
    """확인된 숫자와 기준·출처를 상위 조사 결과에서도 정확히 보존한다."""

    metric: str
    value: str
    unit: str
    context: FinancialContext
    source_ids: list[str] = Field(default_factory=list)
    # DB 계정값일 때만: 실제로 읽은 DART 계정명과 재무제표 종류(BS/IS/CIS/CF). 비율(%)은 비어 있다
    amount_input: dict | None = None
    account_name: str = ""
    statement_type: str = ""


class QuestionFinding(BaseModel):
    """질문 하나의 완료 상태와 재조사할 내용, 기존 확인 결과를 보관한다."""

    question: str
    status: Literal["draft", "partial", "insufficient_evidence"] = "insufficient_evidence"
    summary: str = ""
    numbers: list[ResearchNumber] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    sources: list[EvidenceRef] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    retry_question: str | None = None
    retryable: bool = True
    stop_reason: str = "pending"
    component_status: dict[str, str] = Field(default_factory=dict)
    attempts: list[dict[str, Any]] = Field(default_factory=list)
    unsupported_items: list[str] = Field(default_factory=list)
    search_memory: dict[str, Any] = Field(default_factory=dict)
    task_kind: Literal["question", "numeric"] = "question"
    explanation: str = ""
    sentence_checks: list[dict] = Field(default_factory=list)  # 설명 문장별 근거 확인 결과 (Office)


class Finding(BaseModel):
    """researcher 1회 결과 (researcher 안에서 압축 완료된 것).

    루프의 GroundedAnswer와 필드를 맞춰, 루프 결과를 거의 그대로 받는다.
    """

    subtopic_id: str
    status: Literal["draft", "partial", "insufficient_evidence"]
    summary: str = Field(description="한국어 조사 결과. 근거를 쓴 문장마다 [S#] 표기")
    evidence_ids: list[str] = Field(default_factory=list, description="summary에서 인용한 근거 ID")
    limitations: list[str] = Field(default_factory=list, description="누락·미검증 내용")
    sources: list[EvidenceRef] = Field(default_factory=list, description="evidence_ids의 출처 위치")
    round: int = 1
    question_results: list[QuestionFinding] = Field(default_factory=list)
    context: FinancialContext | None = None
    retryable: bool = True


class SupervisorDecision(BaseModel):
    """조사 후 supervisor 검토 결과 (2라운드 재분배 여부)."""

    complete: bool = Field(description="모든 하위 주제가 충분히 조사됐으면 True")
    retry_subtopic_ids: list[str] = Field(default_factory=list, description="다시 조사할 하위 주제 id")
    retry_subtopics: list[SubTopic] = Field(default_factory=list, description="질문을 고쳐 다시 보낼 하위 주제")
    reason: str = ""


class OutlineSection(BaseModel):
    """보고서 섹션 하나와 그 섹션에서 쓸 근거."""

    title: str
    subtopic_ids: list[str]
    evidence_ids: list[str]


class Outline(BaseModel):
    sections: list[OutlineSection] = Field(min_length=1)


class ReviewIssue(BaseModel):
    severity: Literal["error", "warning"]
    location: str = Field(description="문제가 있는 섹션 제목 또는 문장")
    message: str


class Review(BaseModel):
    """reviewer 출력: 수치 정합성·섹션 간 모순·출처 누락 검사."""

    passed: bool
    issues: list[ReviewIssue] = Field(default_factory=list)


# ─────────────────────────────────────────────
# 그래프 state (TypedDict)
# ─────────────────────────────────────────────

class ResearchInput(TypedDict):
    """그래프 입력 (API /research 요청)."""

    request: str                      # 예: "삼성전자 최근 3년 재무 분석 보고서"


class ResearchState(TypedDict, total=False):
    """전체 그래프 state. total=False: 노드들이 순서대로 채워 간다."""

    reader_report: bool  # Office 보고서: 요청 반복·조사 메모 목록 없이 문단으로 쓴다
    revision_comments: list[str]  # 사람이 최종 보고서를 반려하며 적은 수정 의견
    source_chunks: list[dict]  # 원문 조각. 있으면 작성 AI가 숫자마다 근거 줄을 고른다 (cited_writing.py)
    sentence_checks: list[dict]  # 문장별 근거 확인 결과
    code_tables: str  # 코드가 보고서에 따로 싣는 표(설비투자). 작성 AI에게도 보여 준다
    fact_ledger: list[dict]  # Office가 독립 검증한 숫자·출처. 외부 보고서에서 추출한 주장과 구분한다.

    # 입력
    request: str

    # clarify → brief
    clarify: ClarifyResult
    brief: Brief

    # supervisor ⇄ researchers
    round: int                                                  # 현재 조사 라운드 (1부터)
    findings: Annotated[list[Finding], override_reducer]        # 병렬 결과 모음 / 초기화 가능
    supervisor_decision: SupervisorDecision

    # 작성 → 검토
    outline: Outline
    report: str                                                 # 1차: writer가 한 번에 작성
    review: Review

    # 진행 상황 (SSE)·오류
    step: str                                                   # 예: "brief", "research:round1"
    errors: Annotated[list[str], operator.add]


class ResearchOutput(TypedDict, total=False):
    """그래프 출력 (Run Store 저장·API 응답)."""

    report: str
    review: Review
    findings: list[Finding]
    brief: Brief


class ResearcherInput(TypedDict):
    """supervisor가 Send로 보내는 researcher 입력. ← 루프 담당과의 계약 (입력)"""

    subtopic: SubTopic
    brief: Brief
    round: int
    previous_finding: NotRequired[Finding | None]


class ResearcherOutput(TypedDict):
    """researcher가 부모 그래프로 돌려주는 것. ← 루프 담당과의 계약 (출력)"""

    findings: list[Finding]           # 보통 1개, override_reducer로 부모에 합쳐짐


# ─────────────────────────────────────────────
# 자체 테스트: mock researcher 병렬 실행 + 초기화
# ─────────────────────────────────────────────

if __name__ == "__main__":
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import Send

    def fan_out(state: ResearchState) -> list[Send]:
        brief = state["brief"]
        return [
            Send("researcher", ResearcherInput(subtopic=t, brief=brief, round=1))
            for t in brief.subtopics
        ]

    def researcher(inp: ResearcherInput) -> ResearcherOutput:   # mock 루프
        t = inp["subtopic"]
        return {"findings": [Finding(
            subtopic_id=t.id, status="draft",
            summary=f"{t.title} 조사 결과 [S1]", evidence_ids=["S1"], round=inp["round"],
        )]}

    g = StateGraph(ResearchState)
    g.add_node("researcher", researcher)
    g.add_conditional_edges(START, fan_out, ["researcher"])
    g.add_edge("researcher", END)
    app = g.compile()

    brief = Brief(
        company="삼성전자", years=[2023, 2024, 2025], objective="재무 건전성 분석",
        subtopics=[
            SubTopic(id="profitability", title="수익성", questions=["영업이익률 추이는?"]),
            SubTopic(id="stability", title="재무 안정성", questions=["부채비율은?"]),
            SubTopic(id="risk", title="리스크", questions=["주요 소송·우발부채는?"]),
        ],
    )
    out = app.invoke({"brief": brief, "findings": []})
    print("병렬 결과 수:", len(out["findings"]))                       # 3
    print([f.subtopic_id for f in out["findings"]])

    # override_reducer 단독 확인
    print(override_reducer([1, 2], [3]))                                # [1, 2, 3]
    print(override_reducer([1, 2], {"type": "override", "value": []}))  # []
