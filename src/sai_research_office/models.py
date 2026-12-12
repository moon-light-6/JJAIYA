"""부서 간 업무·산출물·승인·실행 상태의 공통 계약."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


def now() -> str:
    """저장 시각은 UTC로 통일하고 화면에서 지역 시간으로 표시한다."""
    return datetime.now(timezone.utc).isoformat()


# 계획 검증 단계에서 주제 하나에 허용하는 조사 질문 수 상한. 마지막 라운드 호출량도 이 수를 넘지 않는다.
MAX_QUESTIONS_PER_TOPIC = 4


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
    questions_per_topic: int = Field(default=2, ge=1, le=MAX_QUESTIONS_PER_TOPIC)
    final_round_questions_per_topic: int | None = Field(default=None, ge=1, le=MAX_QUESTIONS_PER_TOPIC,
        description='마지막 조사 라운드에 주제당 조사할 질문 수 상한. 비우면 questions_per_topic + 1')
    max_department_actions: int = Field(default=80, ge=1, le=500)
    max_llm_calls: int = Field(default=200, ge=1, le=1000)
    max_total_tokens: int = Field(default=7000000, ge=1, le=10000000)
    max_execution_seconds: int = Field(default=3600, ge=1, le=14400)
    agent_models: dict[str, str] = Field(default_factory=dict)
    agent_guard_enabled: bool = True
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
    def final_round_not_below_regular(self):
        """마지막 라운드 상한이 평소 라운드보다 작으면 조사기가 평소 한도를 쓰므로 설정과 실제가 어긋난다."""
        if self.final_round_questions_per_topic is not None and self.final_round_questions_per_topic < self.questions_per_topic:
            raise ValueError('마지막 라운드 질문 수는 라운드당 질문 수보다 작을 수 없습니다.')
        return self

    @property
    def final_round_limit(self) -> int:
        """조사기에 전달하는 마지막 라운드 주제당 질문 수."""
        # 계획의 주제당 질문 수 상한(4)을 넘는 값은 의미가 없으므로 같은 상한으로 맞춘다.
        return self.final_round_questions_per_topic or min(self.questions_per_topic + 1, MAX_QUESTIONS_PER_TOPIC)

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
    found_in: Literal['artifact', 'agent_statement'] = Field(default='artifact',
        description="문제가 구성원의 발언·부서 보고(department_reports, 회의 발언)에만 있고 findings·fact_ledger·drafts에는 "
                    "없으면 'agent_statement', 조사 결과나 보고서에 있으면 'artifact'.")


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
    note_facts: dict[str, list[dict]] = Field(default_factory=dict)
    verification: Verification | None = None
    verification_history: list[dict] = Field(default_factory=list)
    drafts: dict[str, str] = Field(default_factory=dict)
    report_checks: dict[str, list[dict]] = Field(default_factory=dict)  # 보고서 문장별 근거 확인 결과
    cited_research: bool = False  # 조사 답변을 문장별 근거 확인 방식으로 만들었는지
    report: str = ""
    decisions: dict[str, dict] = Field(default_factory=dict)
    feedback: list[str] = Field(default_factory=list)
    usage: dict[str, Any] = Field(default_factory=lambda: {
        "department_actions": 0, "calls": 0, "input_tokens": 0, "output_tokens": 0,
        "total_tokens": 0, "execution_seconds": 0.0,
    })
    budget_offset: dict[str, float] = Field(default_factory=dict)  # 마지막 보고서 보완 요청 시점의 사용량
    error: dict | None = None

    @model_validator(mode='before')
    @classmethod
    def drop_removed_fields(cls, data):
        """지금은 없는 작성 계획 단계의 기록이 남은 실행도 불러온다."""
        return {k: v for k, v in data.items() if k != 'writing_plans'} if isinstance(data, dict) else data

    def limit(self, name: str):
        """요청의 한도는 조사 대상 하나 기준이라 대상 수만큼 늘린다.

        보완 요청 이후에는 그 시점의 사용량에 더해, 보고서 보완이 첫 작업의 남은 한도에 막히지 않게 한다.
        """
        used = {'max_llm_calls': 'calls', 'max_total_tokens': 'total_tokens',
                'max_department_actions': 'department_actions', 'max_execution_seconds': 'execution_seconds'}[name]
        base = getattr(self.request, name) * len(self.request.targets)
        return base + type(base)(self.budget_offset.get(used, 0))
