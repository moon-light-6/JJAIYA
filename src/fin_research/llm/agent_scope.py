"""조직이 배정한 실제 구성원 신원을 기존 Research 도구 호출까지 전파한다."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Callable

from langchain_core.messages import SystemMessage


@dataclass(frozen=True)
class AgentScope:
    """호출마다 달라지는 신원·모델·기억을 전역 설정과 분리한다."""
    agent_id: str
    model_key: str
    instructions: str
    observe: Callable


CURRENT_AGENT: ContextVar[AgentScope | None] = ContextVar('research_office_agent', default=None)
MODEL_OPTIONS: ContextVar[dict | None] = ContextVar('research_model_options', default=None)


@contextmanager
def model_options(options):
    """비교 실험의 공통 생성 설정을 실행 문맥에만 적용하고 종료 후 복원한다."""
    token = MODEL_OPTIONS.set(dict(options))
    try:
        yield
    finally:
        MODEL_OPTIONS.reset(token)


@contextmanager
def agent_scope(scope: AgentScope):
    """다른 구성원·동시 실행에 신원이 남지 않도록 토큰을 복원한다."""
    token = CURRENT_AGENT.set(scope)
    try:
        yield
    finally:
        CURRENT_AGENT.reset(token)


class ScopedModel:
    """기존 모델을 감싸 실제 프롬프트에 신원을 넣고 실제 응답을 기록한다."""
    def __init__(self, model, scope: AgentScope, role: str):
        self.base_model, self.scope, self.role = model, scope, role

    def __getattr__(self, name):
        """기존 Qwen 판별·모델 이름 조회 등 모델 속성을 그대로 제공한다."""
        return getattr(self.base_model, name)

    def messages(self, messages):
        """모델이 총괄을 사칭하지 않도록 구성원 역할을 독립 시스템 메시지로 전달한다."""
        from langchain_core.messages import HumanMessage
        if hasattr(messages, 'to_messages'):
            messages = messages.to_messages()
        body = [HumanMessage(messages)] if isinstance(messages, str) else list(messages)
        return [SystemMessage(self.scope.instructions), *body]

    def invoke(self, messages, *args, **kwargs):
        """동기 도구 루프도 배정된 구성원의 모델로 실제 호출한다."""
        result = self.base_model.invoke(self.messages(messages), *args, **kwargs)
        self.scope.observe(self.scope.agent_id, self.role, result)
        return result

    async def ainvoke(self, messages, *args, **kwargs):
        """비동기 노드에도 같은 신원·응답 기록을 적용한다."""
        result = await self.base_model.ainvoke(self.messages(messages), *args, **kwargs)
        self.scope.observe(self.scope.agent_id, self.role, result)
        return result

    def with_structured_output(self, schema, **kwargs):
        """도구의 구조화 Runnable에도 신원 주입과 결과 기록을 유지한다."""
        import json
        from langchain_core.messages import AIMessage
        from langchain_core.runnables import RunnableLambda
        from pydantic import BaseModel
        bound = self.base_model.with_structured_output(schema, **kwargs)
        def observed(result):
            """공급자별 파싱 결과를 기록하되 호출자에게는 원래 자료형을 반환한다."""
            if isinstance(result, BaseModel):
                response = AIMessage(result.model_dump_json())
            elif isinstance(result, dict):
                response = result.get('raw') or AIMessage(json.dumps(result, ensure_ascii=False, default=str))
            else:
                response = result
            self.scope.observe(self.scope.agent_id, self.role, response)
            return result
        return RunnableLambda(self.messages) | bound | RunnableLambda(observed)
