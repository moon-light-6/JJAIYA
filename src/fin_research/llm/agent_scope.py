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
    phase: str = ""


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
    def __init__(self, model, scope: AgentScope, role: str, generation_policy=None, recovery_factory=None):
        self.base_model, self.scope, self.role = model, scope, role
        self.generation_policy, self.recovery_factory = generation_policy, recovery_factory

    def recover_generation(self, diagnostics):
        """빈 응답·출력 소진만 정책에 따라 복구한다. 검토 내용이나 검증 권한은 변경하지 않는다."""
        return self.recovery_factory() if diagnostics.get('retryable') and self.recovery_factory else None

    def observed(self, result):
        """요청 정책을 응답 메타데이터에 연결해 실제 예약과 중단 원인을 추적한다."""
        if self.generation_policy and hasattr(result,'response_metadata'):
            result.response_metadata = {**result.response_metadata,'generation_policy':self.generation_policy}
        with agent_scope(self.scope):
            self.scope.observe(self.scope.agent_id,self.role,result)
        return result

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
        self.observed(result)
        from .output_parser import require_complete, GenerationOutputError
        try:
            return require_complete(result)
        except GenerationOutputError as exc:
            replacement = self.recover_generation(exc.diagnostics)
            if replacement is None:raise
            return replacement.invoke(messages,*args,**kwargs)

    async def ainvoke(self, messages, *args, **kwargs):
        """비동기 노드에도 같은 신원·응답 기록을 적용한다."""
        result = await self.base_model.ainvoke(self.messages(messages), *args, **kwargs)
        self.observed(result)
        from .output_parser import require_complete, GenerationOutputError
        try:
            return require_complete(result)
        except GenerationOutputError as exc:
            replacement = self.recover_generation(exc.diagnostics)
            if replacement is None:raise
            return await replacement.ainvoke(messages,*args,**kwargs)

    def with_structured_output(self, schema, **kwargs):
        """도구의 구조화 Runnable에도 신원 주입과 결과 기록을 유지한다."""
        import json
        from langchain_core.messages import AIMessage
        from langchain_core.runnables import RunnableLambda
        from pydantic import BaseModel
        include_raw = kwargs.pop('include_raw',False)
        bound = self.base_model.with_structured_output(schema,include_raw=True,**kwargs)
        def observed(result):
            """공급자별 파싱 결과를 기록하되 호출자에게는 원래 자료형을 반환한다."""
            if isinstance(result, BaseModel):
                response = AIMessage(result.model_dump_json())
            elif isinstance(result, dict):
                response = result.get('raw') or AIMessage(json.dumps(result, ensure_ascii=False, default=str))
            else:
                response = result
            if isinstance(result,dict) and result.get('raw') is not None and result.get('parsed') is not None:
                response.response_metadata = {**response.response_metadata,'structured_output_parsed':True}
            self.observed(response)
            # 실제 공급자 패킷은 종료 상태를 먼저 검사하고 그 뒤 파싱 오류를 전달한다.
            if isinstance(result,dict) and 'raw' in result and result.get('raw') is not None:
                from .output_parser import require_complete
                raw = result['raw']
                # 도구 호출의 parsed 결과는 본문이 없어도 정상이다. 출력 소진·차단은 예외다.
                from .generation_policy import response_diagnostics
                diagnosis = response_diagnostics(raw)
                require_complete(raw)
                if result.get('parsing_error') is not None and not include_raw:
                    raise result['parsing_error']
                return result if include_raw else result.get('parsed')
            return result
        def invoke(messages,config=None):
            """네이티브 구조화 출력도 실제 종료 상태와 새 예약을 거쳐 한 번만 복구한다."""
            from .output_parser import GenerationOutputError
            try:return observed(bound.invoke(self.messages(messages),config=config))
            except GenerationOutputError as exc:
                replacement = self.recover_generation(exc.diagnostics)
                if replacement is None:raise
                return replacement.with_structured_output(schema,include_raw=include_raw,**kwargs).invoke(messages,config=config)
        async def ainvoke(messages,config=None):
            """비동기 구조화 호출에서도 원본 메시지에 시스템 신원을 중복 삽입하지 않는다."""
            from .output_parser import GenerationOutputError
            try:return observed(await bound.ainvoke(self.messages(messages),config=config))
            except GenerationOutputError as exc:
                replacement = self.recover_generation(exc.diagnostics)
                if replacement is None:raise
                return await replacement.with_structured_output(schema,include_raw=include_raw,**kwargs).ainvoke(messages,config=config)
        return RunnableLambda(invoke,afunc=ainvoke)
