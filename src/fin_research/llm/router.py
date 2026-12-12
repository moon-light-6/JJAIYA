"""모델 라우터: 역할(노드) 이름 → models.yaml의 roles 설정에 맞는 LLM.

노드는 get_llm_for_role("writer")처럼 역할만 말하고, 어떤 모델을 쓸지는 models.yaml이 정한다.
모든 노드가 LLM을 얻는 단일 통로이므로, 이후 budget 콜백도 여기서 붙인다.
(research/loop/router.py의 '도구 라우터'와는 다른 모듈)
"""

from __future__ import annotations

from langchain_core.language_models import BaseChatModel

from fin_research.llm.budget import Budget, BudgetCallbackHandler
from fin_research.llm.client import get_chat_model, load_model_config

EMBEDDING_KEY = "embedding"


def _roles() -> dict:
    return load_model_config().get("roles") or {}


def list_roles() -> list[str]:
    """models.yaml에 등록된 역할 이름 목록."""
    return list(_roles())


def validate_roles() -> None:
    """모든 역할이 존재하는 채팅 모델을 가리키는지 실행 전에 한 번에 검사한다."""
    models = load_model_config()["models"]
    errors = []
    for role, cfg in _roles().items():
        model_key = (cfg or {}).get("model")
        if model_key is None:
            errors.append(f"{role}: 'model'이 지정되지 않음")
        elif model_key not in models:
            errors.append(f"{role}: 없는 모델 {model_key!r}")
        elif model_key == EMBEDDING_KEY:
            errors.append(f"{role}: 임베딩 모델은 채팅 역할에 쓸 수 없음")
    if errors:
        raise ValueError(
            "models.yaml roles 설정 오류:\n  - " + "\n  - ".join(errors)
            + f"\n(사용 가능한 모델: {list(models)})"
        )


def get_llm_for_role(
    role: str,
    budget: Budget | None = None,
    model_key: str | None = None,
    **overrides,
) -> BaseChatModel:
    """역할 이름으로 LLM을 만든다.

    우선순위(뒤가 이김): models의 모델 기본값 → roles의 역할 값 → 호출 시 overrides
    budget을 주면 이 LLM의 호출이 그 Budget에 집계되고, 상한 초과 시 BudgetExceeded.
    model_key('large'|'small')를 주면 이번 호출만 역할의 모델 선택을 바꾼다 (CLI·실험용).
    """
    from fin_research.llm.agent_scope import CURRENT_AGENT, MODEL_OPTIONS, ScopedModel
    generation_attempt = int(overrides.pop('_generation_attempt',0))
    request_overrides = dict(overrides)
    generation = None
    agent = CURRENT_AGENT.get()
    # ① roles 가져오기
    roles = _roles()

    # ② 역할 찾기
    if role not in roles:
        raise ValueError(f"알 수 없는 역할: {role!r} (사용 가능: {list(roles)})")

    # ③ 캐시 원본을 건드리지 않도록 복사한 뒤 model 키 분리
    role_cfg = dict(roles[role] or {})
    role_model_key = role_cfg.pop("model", None)
    model_key = agent.model_key if agent is not None else (model_key or role_model_key)
    if model_key is None:
        raise ValueError(f"역할 {role!r}에 'model'이 지정되지 않았습니다 (models.yaml roles).")

    # ④ 예산 콜백 붙이기 (ChatOpenAI 생성자의 callbacks 인자로 전달)
    options = {**role_cfg, **overrides, **(MODEL_OPTIONS.get() or {})}
    if budget is not None:
        usage_role = f'{agent.agent_id}.{role}' if agent is not None else role
        output_limit = int(options.get('max_tokens') or load_model_config()['models'][model_key].get('max_tokens', 4096))
        if getattr(budget, 'supports_reservations', False):
            limits = {'clarify': 1024, 'brief': 4096, 'writer': 3072,
                      'claim_extractor': 4096, 'loop_evaluator': 2048, 'loop_findings': 2048}
            output_limit = min(output_limit, limits.get(role, 4096))
            if agent is not None and role=='office_agent':
                from sai_research_office.communication import output_contract
                output_limit = min(output_limit,output_contract(agent.phase)['max_tokens'])
            # 실패한 공급자 내부 재시도를 숨기지 않고 Office의 체크포인트 재시도로 관리한다.
            options['max_retries'] = 0
            # 답변 길이 목표와 추론 포함 요청 상한을 공급자별로 구분한다.
            cfg = load_model_config()['models'][model_key]
            from .generation_policy import configure
            options,generation = configure(cfg,options,output_limit,agent.phase if agent else '',
                recovery=bool(generation_attempt),settings=load_model_config().get('generation'))
            output_limit = generation['request_max_tokens']
        options['callbacks'] = [BudgetCallbackHandler(budget, usage_role, output_limit,
                                                    agent.phase if agent else '')]

    # ⑤ 역할 값 + 호출 overrides를 합쳐 client에 넘김
    model = get_chat_model(model_key, **options)
    recovery_factory = None
    if generation and not generation_attempt and generation['request_max_tokens']<generation['max_call_tokens']:
        def recovery_factory():
            """증가한 실제 요청 상한으로 새 예산 콜백을 만들며 전체 실행 예산은 그대로 적용한다."""
            from .agent_scope import agent_scope
            # 생성 시점과 다른 비동기 문맥에서도 원래 담당자·모델·예산에 귀속한다.
            with agent_scope(agent):
                return get_llm_for_role(role,budget=budget,model_key=model_key,
                                        _generation_attempt=1,**request_overrides)
    return ScopedModel(model,agent,role,generation,recovery_factory) if agent is not None else model


if __name__ == "__main__":
    validate_roles()
    print("리스트:",list_roles())

    w = get_llm_for_role("writer")
    print(w.model_name, w.temperature)  # gpt-6-luna, temperature 미지정

    r = get_llm_for_role("loop_router")
    print(r.model_name, r.temperature)  # gpt-6-luna, temperature 미지정

    print(get_llm_for_role("writer", temperature=0).temperature)  # None: 모델의 미지원 옵션은 제외
    print(get_llm_for_role("writer").temperature)  # None: 캐시 원본은 변경하지 않음

    try:
        get_llm_for_role("wirter")  # 오타
    except ValueError as e:
        print("OK:", e)
