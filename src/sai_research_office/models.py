"""부서 간 업무·산출물·승인·실행 상태의 공통 계약."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


def now() -> str:
    """저장 시각은 UTC로 통일하고 화면에서 지역 시간으로 표시한다."""
    return datetime.now(timezone.utc).isoformat()


class Contract(BaseModel):
    """오타 필드와 예상하지 못한 부서 간 입력을 거부한다."""
    model_config = ConfigDict(extra="forbid")


class Target(Contract):
    """승인 전에 사람이 확인할 기업·공시·재무제표 기준."""
    company: str = Field(min_length=1, max_length=100)
    corp_code: str = Field(pattern=r"^\d{8}$")
    fiscal_year: int = Field(ge=1900, le=2100)
    scope: Literal["consolidated", "separate"] = "consolidated"
    rcept_no: str = Field(pattern=r"^\d{14}$")

    @property
    def key(self) -> str:
        """여러 기업과 공시의 결과·근거 ID가 섞이지 않게 고유 키를 만든다."""
        return f"{self.corp_code}_{self.fiscal_year}_{self.scope}_{self.rcept_no}"


class OfficeRequest(Contract):
    """자연어 목적과 명시적인 조사 범위를 받는다. 모의 실행이 기본이다."""
    request: str = Field(min_length=1, max_length=8000)
    targets: list[Target] = Field(min_length=1, max_length=5)
    mode: Literal["mock", "live"] = "mock"
    max_research_rounds: int = Field(default=2, ge=1, le=5)
    loop_rounds: int = Field(default=3, ge=1, le=5)
    questions_per_topic: int = Field(default=2, ge=1, le=4)
    max_department_actions: int = Field(default=80, ge=1, le=500)
    max_llm_calls: int = Field(default=200, ge=1, le=1000)
    max_total_tokens: int = Field(default=3000000, ge=1, le=10000000)
    max_execution_seconds: int = Field(default=1800, ge=1, le=14400)
    agent_models: dict[str, str] = Field(default_factory=dict)
    agent_guard_enabled: bool = True
    number_mode: Literal['legacy', 'cards'] = Field('legacy', description=(
        'legacy: 문장 속 숫자를 근거 원문과 대조. cards: 숫자를 사실 카드로만 쓰고 문장의 카드 밖 숫자를 검사 '
        '(docs/office_redesign_draft.md 10장). 실제 실행 검증 전까지 legacy가 기본'))
    meeting_followups: int = Field(default=4, ge=0, le=12)
    required_verification_items: list[str] = Field(default_factory=list,
        description='반드시 검증되어야 하는 항목명. 자료 부족·미지원이어도 이 항목은 최종 진행을 차단한다')
    required_research_topics: list[str] = Field(default_factory=list,
        description='설명까지 완료해야 하는 필수 주제 ID. 선택 주제의 설명 미완료는 한계로 남기고 진행한다')

    @model_validator(mode="after")
    def valid_agents(self):
        """사람 A의 모델 대행을 금지한다. 기존 G~M은 저장 기록 조회에만 허용하고 새 실행 등록 시 거부한다."""
        if set(self.agent_models) - set('BCDEFGHIJKLM'):
            raise ValueError('A는 사람 총괄이며 모델을 배정할 수 없습니다. 새 실행은 B~F만 사용합니다.')
        return self

    @model_validator(mode="after")
    def unique_targets(self):
        """동일 공시의 중복 배정을 막는다."""
        if len({t.key for t in self.targets}) != len(self.targets):
            raise ValueError("동일 기업·연도·기준·접수번호를 중복 지정할 수 없습니다.")
        return self


class Decision(Contract):
    """승인자는 사람이 입력하고 모의·실제 실행 모두 같은 승인 경계를 사용한다."""
    decision_id: str = Field(default_factory=lambda: uuid4().hex, min_length=1, max_length=100)
    actor: str = Field(min_length=1, max_length=100)
    approve: bool
    comment: str = Field(default="", max_length=4000)
    acknowledge_partial: bool = False


class HumanContribution(Contract):
    """승인 대기 중 사람이 특정 AI에게 질문·보완 의견을 전달한다."""
    message_id: str = Field(default_factory=lambda: uuid4().hex, min_length=1, max_length=100)
    actor: str = Field(min_length=1, max_length=100)
    recipient: Literal['B', 'C', 'D', 'E', 'F']
    text: str = Field(min_length=1, max_length=4000)


class Issue(Contract):
    """숫자 오류·근거 부족·해석 미검증을 구분하고 재조사 대상을 명시한다."""
    code: str
    detail: str
    severity: Literal["blocking", "warning"] = "warning"
    target_key: str = ""
    subtopic_ids: list[str] = Field(default_factory=list)
    retryable: bool = False
    category: Literal['unspecified','actual_error','missing_data','unsupported','unclear_basis','review_required'] = 'unspecified'
    subject: str = ''
    location: str = ''
    # E가 문제를 찾은 곳. 이번 단계 재시도가 고칠 수 있는 산출물이 아니면 막지 않는다(guard.record).
    artifact: Literal['', 'plan', 'findings', 'draft', 'input'] = Field('', description=(
        '문제가 있는 곳: plan 계획, findings 조사 결과·수치 장부, draft 보고서 초안, '
        'input 원문·부서 보고·사람 피드백·이전 회차 기록처럼 이번 산출물이 아닌 입력'))


class Verification(Contract):
    """D 부서가 C 또는 E 부서에 돌려주는 검증 결과."""
    issues: list[Issue] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)


class OfficeRun(Contract):
    """재시작 후에도 승인 대기와 산출물을 복원할 수 있는 실행 스냅샷."""
    run_id: str = Field(default_factory=lambda: uuid4().hex)
    request: OfficeRequest
    status: Literal["planning", "awaiting_plan_approval", "ready", "researching", "verifying",
                    "writing", "awaiting_final_approval", "needs_revision", "completed",
                    "budget_exhausted", "guard_failed", "failed"] = "planning"
    created_at: str = Field(default_factory=now)
    updated_at: str = Field(default_factory=now)
    revision: int = 1
    research_round: int = 0
    organization: dict[str, Any] = Field(default_factory=dict)
    agent_states: dict[str, dict] = Field(default_factory=dict)
    meetings: list[dict] = Field(default_factory=list)
    agent_reviews: list[dict] = Field(default_factory=list)
    department_reports: list[dict] = Field(default_factory=list)
    human_messages: dict[str, dict] = Field(default_factory=dict)
    guard_history: list[dict] = Field(default_factory=list)
    guard_retries: dict[str, int] = Field(default_factory=dict)
    plans: dict[str, dict] = Field(default_factory=dict)
    findings: dict[str, list[dict]] = Field(default_factory=dict)
    evidences: dict[str, list[dict]] = Field(default_factory=dict)
    fact_ledger: dict[str, list[dict]] = Field(default_factory=dict)
    # number_mode='cards'에서만 쓴다: 기업별 사실 카드, D 설명 문장, D 인용 검사 이슈, 질문별 답 상태
    facts: dict[str, list[dict]] = Field(default_factory=dict)
    statements: dict[str, list[dict]] = Field(default_factory=dict)
    quote_issues: dict[str, list[dict]] = Field(default_factory=dict)
    answer_gaps: dict[str, list[dict]] = Field(default_factory=dict)   # 질문별 {subtopic_id, question, status, missing}
    note_facts: dict[str, list[dict]] = Field(default_factory=dict)
    verification: Verification | None = None
    verification_history: list[dict] = Field(default_factory=list)
    drafts: dict[str, str] = Field(default_factory=dict)
    report: str = ""
    decisions: dict[str, dict] = Field(default_factory=dict)
    feedback: list[str] = Field(default_factory=list)
    usage: dict[str, Any] = Field(default_factory=lambda: {
        "department_actions": 0, "calls": 0, "input_tokens": 0, "output_tokens": 0,
        "total_tokens": 0, "execution_seconds": 0.0,
    })
    error: dict | None = None
