"""질문 하나를 숫자·계산·설명 조사 요구로 구조화한다."""

from pathlib import Path
from typing import Literal

from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, ConfigDict, Field, model_validator

from fin_research.llm.client import structured
from fin_research.tools.financial_models import FinancialContext, Metric, RatioName
from fin_research.tools.financial_catalog import capabilities, CATALOG


class PeriodChange(BaseModel):
    """동일 공시의 당기·전기를 비교할 기본 지표와 공통 연산만 지정한다."""
    model_config=ConfigDict(extra='forbid')
    metric: str = Field(min_length=1,max_length=208,
        description='기본 금액 지표의 영문 키 또는 account:정확한계정명. 비율(영업이익률·부채비율·유동비율 등)은 증감 계산 입력이 아니다.',
        json_schema_extra={'anyOf': [{'enum': sorted(CATALOG)}, {'pattern': '^account:.+'}]})
    operation: Literal['difference','growth_rate']

    @model_validator(mode='after')
    def supported_input(self):
        """등록 지표 또는 정확한 DB 계정 조회만 계산 입력으로 허용한다."""
        # 정확한 표시 이름이 단일 지표에 연결될 때만 정규화하며 유사어는 추정하지 않는다.
        matches = [key for key, item in CATALOG.items() if self.metric == item['label']]
        if len(matches) == 1:
            self.metric = matches[0]
        if self.metric == 'operating_income':
            self.metric = 'operating_profit'
        if self.metric not in CATALOG and not (self.metric.startswith('account:') and self.metric[8:].strip()):
            raise ValueError('계산 입력은 스키마의 기본 금액 지표 영문 키 또는 account:계정명이어야 합니다. '
                             '비율 증감은 미지원이므로 changes에서 제외하고 비율 자체 조회는 별도 요청하세요.')
        return self


class ResearchPlan(BaseModel):
    """모델은 요구사항만 선택하며 실행 코드·SQL·조회 기준을 임의로 만들지 않는다."""

    model_config = ConfigDict(extra="forbid")
    status: Literal["ready", "needs_clarification"]
    metrics: list[Metric] = Field(max_length=len(CATALOG))
    account_items: list[str] = Field(default_factory=list,max_length=20,
        description='지원 목록 밖의 실제 DB 계정명 또는 표준 계정 ID. 정확한 이름만 조회하며 추정 매칭하지 않는다')
    ratios: list[RatioName] = Field(max_length=4)
    changes: list[PeriodChange] = Field(default_factory=list,max_length=20)
    document_question: str | None
    reason: str = Field(min_length=1)
    unsupported_items: list[str] = Field(default_factory=list, description="현재 처리할 수 없는 요구만 별도 기록. 지원 항목은 계속 실행")

    @model_validator(mode="after")
    def check_actions(self):
        """빈 계획·중복 요구·확인 요청과 실행 요구의 혼합을 거부한다."""
        if len(set(self.metrics)) != len(self.metrics) or len(set(self.ratios)) != len(self.ratios):
            raise ValueError("조사 지표나 계산이 중복되었습니다.")
        if self.document_question is not None and not self.document_question.strip():
            raise ValueError("설명 검색 질문은 비어 있을 수 없습니다.")
        if any(not name.strip() or len(name)>200 for name in self.account_items) or len(set(self.account_items))!=len(self.account_items):
            raise ValueError('DB 계정명은 비어 있지 않은 중복 없는 이름이어야 합니다.')
        has_actions = bool(self.metrics or self.account_items or self.ratios or self.changes or self.document_question)
        if self.status == "ready" and not has_actions:
            raise ValueError("실행할 조사가 없습니다.")
        if self.status == "needs_clarification" and has_actions:
            if not self.unsupported_items:
                raise ValueError("확인이 필요한 상태에서는 실행 과제를 비워야 합니다.")
            # 지원 항목을 선택했고 미지원 요구도 명시한 혼합 계획은 부분 실행한다.
            self.status = "ready"
        return self


def create_plan(question: str, context: FinancialContext, model) -> ResearchPlan:
    """고정된 기업·연간 기준을 모델에 전달하고 구조화된 조사 계획을 받는다."""
    if not question.strip() or len(question) > 10000:
        raise ValueError("질문은 비어 있지 않은 10,000자 이내 문자열이어야 합니다.")
    path = Path(__file__).resolve().parents[4] / "configs/prompts/research/loop_planner.md"
    prompt = ChatPromptTemplate.from_messages([
        ("system", path.read_text(encoding="utf-8")),
        ("human", "지원 기능\n{capabilities}\n고정 조사 기준\n{context}\n\n질문\n{question}"),
    ])
    chain = prompt | structured(model, ResearchPlan)
    return ResearchPlan.model_validate(chain.invoke({"context": context.model_dump_json(), "question": question,
                                                     "capabilities": capabilities()}))
