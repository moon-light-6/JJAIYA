"""계획 계산의 이름 정규화와 재시도 문맥 제한을 외부 호출 없이 검증한다."""
import asyncio

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import BaseModel, ValidationError

from fin_research.llm.output_parser import invoke_structured, ainvoke_structured
from fin_research.research.loop.planner import PeriodChange


def test_amount_labels_normalize_but_ratio_changes_remain_unsupported():
    """등록된 금액 지표만 정규화하고 비율·모호한 이름을 계산 가능으로 꾸미지 않는다."""
    assert PeriodChange(metric='매출액', operation='difference').metric == 'revenue'
    assert PeriodChange(metric='operating_income', operation='growth_rate').metric == 'operating_profit'
    assert PeriodChange(metric='account:매출원가', operation='difference').metric == 'account:매출원가'
    for name in ('영업이익률','operating_margin','재무성과추정'):
        with pytest.raises(ValidationError):
            PeriodChange(metric=name,operation='difference')
    allowed = PeriodChange.model_json_schema()['properties']['metric']['anyOf'][0]['enum']
    assert 'revenue' in allowed and 'operating_margin' not in allowed


@pytest.mark.parametrize('asynchronous', [False, True])
def test_only_latest_format_failure_is_carried_to_next_retry(asynchronous):
    """최초 요청·스키마는 보존하되 두 번째 교정에 첫 번째 실패를 다시 누적하지 않는다."""
    class Answer(BaseModel):
        value: int

    class RecordedModel:
        def __init__(self):
            self.calls = []

        def invoke(self, messages):
            self.calls.append(list(messages))
            return AIMessage(['FIRST-BAD', 'SECOND-BAD', '{"value":1}'][len(self.calls)-1])

        async def ainvoke(self, messages):
            return self.invoke(messages)

    model = RecordedModel()
    source = [HumanMessage('원래 요청')]
    result = (asyncio.run(ainvoke_structured(model,source,Answer)) if asynchronous
              else invoke_structured(model,source,Answer))
    assert result.value == 1 and len(source) == 1
    assert [len(c) for c in model.calls] == [2,4,4]
    assert model.calls[2][0].content == '원래 요청'
    assert 'SECOND-BAD' in str(model.calls[2]) and 'FIRST-BAD' not in str(model.calls[2])
