"""길이 초과 응답의 재시도 안내. 실제 모델 호출 없음."""
import asyncio

from langchain_core.messages import AIMessage
from pydantic import BaseModel, Field

from fin_research.llm.output_parser import ainvoke_structured
from sai_research_office.agents import AgentReply


class Short(BaseModel):
    speech: str = Field(max_length=10)


class FakeModel:
    def __init__(self, outputs):
        self.outputs, self.seen = list(outputs), []

    async def ainvoke(self, messages):
        self.seen.append(list(messages))
        return AIMessage(self.outputs.pop(0))


def test_too_long_retry_asks_to_shorten_with_length():
    model = FakeModel(['{"speech": "' + "가" * 25 + '"}', '{"speech": "짧게"}'])
    assert asyncio.run(ainvoke_structured(model, "질문", Short, max_retries=1)).speech == "짧게"
    retry = model.seen[1][-1].content
    assert "지금 25자" in retry and "짧게 줄이" in retry and "같은 내용을" not in retry


def test_agent_speech_schema_tells_model_the_target_length():
    assert "2,000자 이내" in AgentReply.model_json_schema()["properties"]["speech"]["description"]


LONG_ID = "[00688996_2025_consolidated_20260619000667.S{}]"


def test_speech_length_ignores_citation_tags():
    # 본문 1,200자에 긴 인용 35개(약 1,650자)가 붙어 전체 2,400자를 넘어도 통과한다.
    text = "가" * 1200 + "".join(LONG_ID.format(i) for i in range(35))
    assert len(text) > 2400
    assert AgentReply(speech=text).speech == text
    assert AgentReply(speech="나" * 2300 + "[S1][S2]").speech


def test_speech_body_over_limit_retries_with_body_length():
    model = FakeModel(['{"speech": "' + "가" * 2500 + '[S1]"}', '{"speech": "짧게"}'])
    assert asyncio.run(ainvoke_structured(model, "질문", AgentReply, max_retries=1)).speech == "짧게"
    retry = model.seen[1][-1].content
    assert "지금 2500자" in retry and "인용 표기를 뺀 본문" in retry and "짧게 줄이" in retry


def test_speech_total_cap_still_applies():
    import pytest
    from pydantic import ValidationError
    text = "가" * 2000 + "".join(LONG_ID.format(i) for i in range(100))
    with pytest.raises(ValidationError, match="인용 표기 포함 전체"):
        AgentReply(speech=text)
