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
