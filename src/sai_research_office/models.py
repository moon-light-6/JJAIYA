"""부서 간 업무·산출물·승인·실행 상태의 공통 계약."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator, model_validator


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
    target_source: Literal['manual','prompt'] = 'manual'
    mode: Literal["mock", "live"] = "mock"
    max_research_rounds: int = Field(default=2, ge=1, le=5)
    loop_rounds: int = Field(default=3, ge=1, le=5)
    questions_per_topic: int = Field(default=2, ge=1, le=MAX_QUESTIONS_PER_TOPIC)
    final_round_questions_per_topic: int | None = Field(default=None, ge=1, le=MAX_QUESTIONS_PER_TOPIC,
        description='마지막 조사 라운드에 주제당 조사할 질문 수 상한. 비우면 questions_per_topic + 1')
    max_department_actions: int = Field(default=80, ge=1, le=500)
    max_llm_calls: int = Field(default=200, ge=1, le=1000)
    max_total_tokens: int = Field(default=800000, ge=1, le=10000000)
    max_execution_seconds: int = Field(default=1800, ge=1, le=14400)
    agent_models: dict[str, str] = Field(default_factory=dict)
    agent_guard_enabled: bool = True
    meeting_followups: int = Field(default=4, ge=0, le=12)
    required_verification_items: list[str] = Field(default_factory=list,
        description='반드시 검증되어야 하는 항목명. 자료 부족·미지원이어도 이 항목은 최종 진행을 차단한다')
    required_research_topics: list[str] = Field(default_factory=list,
        description='설명까지 완료해야 하는 필수 주제 ID. 선택 주제의 설명 미완료는 한계로 남기고 진행한다')

    mock_fault_test: bool = False

    _persisted_extras: dict[str, Any] = PrivateAttr(default_factory=dict)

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


class NumericCheck(Contract):
    """E가 코드에 재검증을 요청할 원문 주장과 근거 위치다. 기준값은 E가 만들지 않는다."""
    text: str
    item: str
    value_text: str
    unit: str
    year: int
    scope: Literal['consolidated','separate']
    operation: Literal['level','difference','growth_rate'] = 'level'
    base_item: str | None = None
    statement_type: Literal['unknown','BS','IS','CIS','CF','NOTE'] = 'unknown'
    value_role: Literal['unknown','amount','result','expense_amount','signed_effect','cashflow_adjustment'] = 'unknown'
    evidence_ids: list[str] = Field(default_factory=list)
    unit_quote: str = ''


class Issue(Contract):
    """숫자 오류·근거 부족·해석 미검증을 구분하고 재조사 대상을 명시한다."""
    code: str
    detail: str
    severity: Literal["blocking", "warning"] = "warning"
    target_key: str = ""
    subtopic_ids: list[str] = Field(default_factory=list)
    retryable: bool = False
    category: Literal['unspecified','actual_error','missing_data','unsupported','unclear_basis','review_required'] = 'unspecified'
    responsible_agents: list[Literal['B','C','D','E','F']] = Field(default_factory=list, description='오류를 수정할 담당 AI. 미지정 시 단계별로 안전하게 배정한다.')
    check_kind: Literal['numeric','semantic','unspecified'] = 'unspecified'
    numeric_check: NumericCheck | None = None
    subject: str = ''
    location: str = ''
    artifact: str = Field(default='', description='이전 실행 기록에서 검증 대상 산출물을 나타낸다.')
    found_in: Literal['artifact', 'agent_statement'] = Field(default='artifact',
        description='구성원 발언에만 있으면 agent_statement, 조사 결과·장부·초안에 있으면 artifact')


class Verification(Contract):
    """D 부서가 C 또는 E 부서에 돌려주는 검증 결과."""
    issues: list[Issue] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)


class AgentTokenAllocation(Contract):
    """B가 담당 업무의 양과 성격을 근거로 제안한 에이전트별 토큰 한도."""
    tokens: int = Field(ge=0)
    reason: str = Field(min_length=1, max_length=400)


# 최종 검증 보호분. 80만 실행의 16만(20%)을 기준으로, 그보다 큰 실행도 16만으로 고정한다.
# 총액의 20%로 늘리면 큰 실행용 비율의 E 몫(26%)이 거의 보호분에 묶여 계획·수집 검사를 못 한다.
FINAL_VERIFICATION_CAP = 160000


def final_verification_minimum(total_tokens: int) -> int:
    return min(max(1, total_tokens // 5), FINAL_VERIFICATION_CAP) if total_tokens > 800000 else max(1, total_tokens // 5)


class TokenBudgetPlan(Contract):
    """공통 예비분과 E 최종 검증분을 포함한 총예산 배분 계약."""
    total_tokens: int = Field(ge=1)
    unit_tokens: int | None = Field(default=None, ge=1, le=7_000_000,
        description='기업 또는 추가 회차 한 몫의 토큰 한도. 기존 단일 실행은 total_tokens로 해석한다.')
    units: int = Field(default=1, ge=1, description='기업 수와 승인된 추가 회차를 합한 배분 몫 수')
    allocations: dict[str, AgentTokenAllocation]
    final_verification_tokens: int = Field(ge=0)
    final_review_tokens: int = Field(default=0, ge=0)
    contingency_tokens: int = Field(ge=0)
    proposed_by: Literal['bootstrap', 'B'] = 'B'
    rationale: str = Field(min_length=1, max_length=1000)

    @model_validator(mode='after')
    def valid_allocation(self):
        """정확히 다섯 역할에 배분하고 최종 검증용 최소 20%를 E 몫 안에 확보한다."""
        if set(self.allocations) != set('BCDEF'):
            raise ValueError('예산은 B·C·D·E·F 다섯 명에게 배정해야 합니다.')
        if sum(a.tokens for a in self.allocations.values()) + self.contingency_tokens != self.total_tokens:
            raise ValueError('에이전트 배분액과 예비분의 합계가 총예산과 달라졌습니다.')
        unit = self.unit_tokens if self.unit_tokens is not None else self.total_tokens
        if unit > 7_000_000 or unit * self.units != self.total_tokens:
            raise ValueError('한 몫은 최대 700만이며 한 몫의 한도 × 몫 수가 총예산과 같아야 합니다.')
        if 500000<unit<=800000 and self.allocations['E'].tokens<(170000+unit-500000)*self.units:
            raise ValueError('기업·추가 회차별 증액분을 E에게 배정해야 합니다.')
        if 500000<unit<=800000 and self.contingency_tokens!=30000*self.units:
            raise ValueError('기업·추가 회차별 공통 예비분 30,000토큰을 유지해야 합니다.')
        # 사용자 지정 80만 배분은 다른 담당자의 몫을 유지하고 추가 20만을 E에 배정한다.
        if unit == 800000 and any(self.allocations[a].tokens != n*self.units for a, n in
                {'B': 70000, 'C': 60000, 'D': 90000, 'E': 470000, 'F': 80000}.items()):
            raise ValueError('각 80만 몫은 B 7만·C 6만·D 9만·E 47만·F 8만·예비분 3만 배분을 유지해야 합니다.')
        # 보호분은 한 몫 기준(80만 이하는 20%, 그 위는 16만)에 몫 수를 곱한다
        minimum = final_verification_minimum(unit) * self.units
        if not minimum <= self.final_verification_tokens <= self.allocations['E'].tokens:
            raise ValueError(f'E의 최종 검증에 최소 {minimum:,}토큰(한 몫당 80만 이하는 20%, 그 위는 16만)을 예약해야 합니다.')
        review_minimum = max(1, self.final_verification_tokens // 2)
        if not self.final_review_tokens:
            self.final_review_tokens = review_minimum
        if not review_minimum <= self.final_review_tokens <= self.final_verification_tokens:
            raise ValueError('E의 최종 검증 몫 중 최소 절반은 마지막 의미 검토 Guard에 남겨야 합니다.')
        return self


class OfficeRun(Contract):
    """재시작 후에도 승인 대기와 산출물을 복원할 수 있는 실행 스냅샷."""
    run_id: str = Field(default_factory=lambda: uuid4().hex)
    request: OfficeRequest
    status: Literal["planning", "awaiting_plan_approval", "ready", "researching", "verifying",
                    "writing", "awaiting_final_approval", "needs_revision", "completed",
                    "budget_exhausted", "guard_failed", "failed", "interrupted", "action_required"] = "planning"
    created_at: str = Field(default_factory=now)
    updated_at: str = Field(default_factory=now)
    revision: int = 1
    research_round: int = 0
    current_stage: str = "planning"
    current_task: dict[str, Any] | None = None
    resume_status: str | None = None
    completed_tasks: list[str] = Field(default_factory=list)
    retry_counts: dict[str, int] = Field(default_factory=dict)
    token_budget: TokenBudgetPlan | None = None
    token_budget_history: list[dict] = Field(default_factory=list)
    mock_fault_released: bool = False
    mock_fault_injection_count: int = 0
    organization: dict[str, Any] = Field(default_factory=dict)
    agent_states: dict[str, dict] = Field(default_factory=dict)
    meetings: list[dict] = Field(default_factory=list)
    agent_reviews: list[dict] = Field(default_factory=list)
    department_reports: list[dict] = Field(default_factory=list)
    human_messages: dict[str, dict] = Field(default_factory=dict)
    guard_history: list[dict] = Field(default_factory=list)
    correction_requests: list[dict] = Field(default_factory=list)
    guard_retries: dict[str, int] = Field(default_factory=dict)
    plans: dict[str, dict] = Field(default_factory=dict)
    findings: dict[str, list[dict]] = Field(default_factory=dict)
    evidences: dict[str, list[dict]] = Field(default_factory=dict)
    fact_ledger: dict[str, list[dict]] = Field(default_factory=dict)
    note_facts: dict[str, list[dict]] = Field(default_factory=dict)
    verification: Verification | None = None
    verification_history: list[dict] = Field(default_factory=list)
    verification_cache: dict[str, dict] = Field(default_factory=dict)
    research_deferrals: list[dict] = Field(default_factory=list)
    report_format_repairs: list[dict] = Field(default_factory=list)
    report_verification_notes: dict[str, list[str]] = Field(default_factory=dict)  # 본문과 분리한 검사 의견
    drafts: dict[str, str] = Field(default_factory=dict)
    report: str = ""
    decisions: dict[str, dict] = Field(default_factory=dict)
    feedback: list[str] = Field(default_factory=list)
    feedback_records: list[dict] = Field(default_factory=list)
    budget_offset: dict[str, float] = Field(default_factory=dict)
    usage: dict[str, Any] = Field(default_factory=lambda: {
        "department_actions": 0, "calls": 0, "input_tokens": 0, "output_tokens": 0,
        "total_tokens": 0, "execution_seconds": 0.0,
    })
    error: dict | None = None

    @field_validator('current_stage', mode='before')
    @classmethod
    def legacy_null_stage(cls, value):
        """feat/front 시절 저장분은 current_stage가 null일 수 있다. 이어하기 모델의 기본 단계로 읽는다."""
        return 'planning' if value is None else value

    def limit(self, name: str):
        """대상 수와 보고서 보완 회차를 반영한 실행 한도."""
        used = {'max_llm_calls': 'calls', 'max_total_tokens': 'total_tokens',
                'max_department_actions': 'department_actions', 'max_execution_seconds': 'execution_seconds'}[name]
        base = getattr(self.request, name) * len(self.request.targets)
        return base + type(base)(self.budget_offset.get(used, 0))

    _persisted_extras: dict[str, Any] = PrivateAttr(default_factory=dict)
