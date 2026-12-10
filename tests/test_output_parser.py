"""형식이 깨진 AI 답변을 다시 요청할 때 고칠 위치를 알려 준다 (가짜 모델, API 호출 없음)."""

import asyncio
import sys
from pathlib import Path

from langchain_core.messages import AIMessage
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fin_research.llm.output_parser import ainvoke_structured


class Reply(BaseModel):
    speech: str


def test_unescaped_quote_is_pointed_out_on_retry():
    requests = []

    class Model:
        async def ainvoke(self, messages):
            requests.append(messages[-1].content)
            if len(requests) == 1:
                return AIMessage('{"speech": "주석의 문구("진행중인 소송사건은 없습니다")의 근거"}')
            return AIMessage('{"speech": "주석의 문구(\'진행중인 소송사건은 없습니다\')의 근거"}')

    reply = asyncio.run(ainvoke_structured(Model(), "의견을 주세요", Reply, max_retries=1))

    assert reply.speech == "주석의 문구('진행중인 소송사건은 없습니다')의 근거"
    assert "작은따옴표" in requests[0]  # 처음 요청부터 안내한다
    assert '문구("▶진행중인' in requests[1]  # 다시 요청할 때는 깨진 위치를 보여 준다
