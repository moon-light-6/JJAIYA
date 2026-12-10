"""LLM 공급자 백엔드. 어댑터(llm.py)는 complete() 하나만 쓴다.

장애 분류: 연결/429/5xx -> PolicyError(제한 재시도 후 system_error), 그 외 4xx 는 그대로 올려 에이전트 오류로 기록.
API 키 값은 어디에도 출력·저장하지 않는다.
"""
from __future__ import annotations

import os
import json
import copy
from dataclasses import dataclass
from pathlib import Path


class PolicyError(Exception):
    """API 장애 등 시스템 오류. 에이전트 행동 실패와 구분한다(규칙서 21장)."""


@dataclass
class Result:
    text: str
    input_tokens: int
    output_tokens: int
    stop: str          # "end", "length", "refusal"
    request_id: str | None = None
    reasoning_tokens: int = 0
    cached_tokens: int = 0


class AnthropicBackend:
    name = "anthropic"

    DEFAULT_MODEL = "claude-haiku-5-5"

    def __init__(self, client=None, model: str | None = None, effort: str = "low",
                 max_tokens: int = 3000) -> None:
        if client is None:
            import anthropic
            client = anthropic.Anthropic()
        # 우선순위: 인자 > 환경변수 ANTHROPIC_MODEL(.env) > 기본값
        model = model or os.environ.get("ANTHROPIC_MODEL") or self.DEFAULT_MODEL
        self.client, self.model, self.effort, self.max_tokens = client, model, effort, max_tokens

    def complete(self, system: str, user: str, schema: dict) -> Result:
        import anthropic
        # Claude가 지원하지 않는 minimum 등은 SDK가 설명으로 옮긴다.
        # 원본 스키마는 변경하지 않아 조직 응답의 로컬 수량 검증을 유지한다.
        api_schema = anthropic.transform_schema(copy.deepcopy(schema))
        try:
            r = self.client.messages.create(
                model=self.model, max_tokens=self.max_tokens, system=system,
                messages=[{"role": "user", "content": user}],
                output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": api_schema}},
            )
        except (anthropic.APIConnectionError, anthropic.RateLimitError) as e:
            raise PolicyError(f"{type(e).__name__}: {e}") from e
        except anthropic.APIStatusError as e:
            if e.status_code >= 500:
                raise PolicyError(f"server {e.status_code}") from e
            raise
        stop = {"refusal": "refusal", "max_tokens": "length"}.get(r.stop_reason, "end")
        text = next((b.text for b in r.content if b.type == "text"), "")
        cached = getattr(r.usage, "cache_read_input_tokens", 0) or 0
        return Result(text, r.usage.input_tokens, r.usage.output_tokens, stop, getattr(r, "_request_id", None),
                      cached_tokens=cached)


class OpenAIBackend:
    """OpenAI Chat Completions + 엄격한 JSON 스키마(structured outputs)."""
    name = "openai"
    DEFAULT_MODEL = "gpt-6-luna"
    token_param = "max_completion_tokens"       # 호환 서버마다 이름이 다를 수 있다

    def __init__(self, client=None, model: str | None = None, max_tokens: int = 4000,
                 reasoning_effort: str | None = None) -> None:
        if client is None:
            import openai
            client = openai.OpenAI()
        self.client = client
        # 우선순위: 인자 > 환경변수 OPENAI_MODEL(.env) > 기본값
        self.model = model or os.environ.get("OPENAI_MODEL") or self.DEFAULT_MODEL
        self.max_tokens = max_tokens
        self.reasoning_effort = reasoning_effort or os.environ.get("OPENAI_REASONING_EFFORT") or None

    def response_format(self, schema: dict) -> dict:
        return {"type": "json_schema", "json_schema": {"name": "reply", "strict": True, "schema": schema}}

    def complete(self, system: str, user: str, schema: dict) -> Result:
        import openai
        kw = dict(
            model=self.model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            response_format=self.response_format(schema),
        )
        kw[self.token_param] = self.max_tokens
        if self.reasoning_effort:
            kw["reasoning_effort"] = self.reasoning_effort
        try:
            r = self.client.chat.completions.create(**kw)
        except (openai.APIConnectionError, openai.RateLimitError) as e:
            raise PolicyError(f"{type(e).__name__}: {e}") from e
        except openai.APIStatusError as e:
            if e.status_code >= 500:
                raise PolicyError(f"server {e.status_code}") from e
            raise
        ch = r.choices[0]
        if getattr(ch.message, "refusal", None):
            stop = "refusal"
        else:
            stop = {"length": "length", "content_filter": "refusal"}.get(ch.finish_reason, "end")
        det = getattr(r.usage, "completion_tokens_details", None)
        pdet = getattr(r.usage, "prompt_tokens_details", None)
        return Result(ch.message.content or "", r.usage.prompt_tokens, r.usage.completion_tokens, stop,
                      getattr(r, "id", None), getattr(det, "reasoning_tokens", 0) or 0,
                      getattr(pdet, "cached_tokens", 0) or 0)


class OpenAICompatBackend(OpenAIBackend):
    """OpenAI 호환 API 를 내는 다른 공급자(Gemini, Grok). 같은 SDK 를 base_url 만 바꿔 쓴다.

    주의: 이 두 공급자의 엄격한 JSON 스키마(structured outputs)·토큰 인자 지원은 모델·시점마다 달라질 수 있다.
    잘못된 응답은 형식 오류로 재질문·대기 처리된다.
    """

    def __init__(self, provider: str, client=None, model: str | None = None, max_tokens: int = 4000,
                 reasoning_effort: str | None = None) -> None:
        spec = PROVIDERS[provider]
        if not model:
            raise ValueError(f"{provider} 는 기본 모델이 없습니다. 모델 이름을 지정하세요")
        if client is None:
            import openai
            key = env_first(spec["key_envs"])
            if not key:
                raise ValueError(f"{spec['key_envs'][0]} 가 설정되어 있지 않습니다")
            client = openai.OpenAI(base_url=spec["base_url"], api_key=key)
        self.name = provider
        self.client, self.model, self.max_tokens = client, model, max_tokens
        self.token_param = spec["token_param"]
        self.reasoning_effort = reasoning_effort          # OPENAI_REASONING_EFFORT 는 OpenAI 전용이라 읽지 않는다


class DeepSeekBackend(OpenAICompatBackend):
    """DeepSeek JSON 모드. 스키마는 프롬프트로 전달하고 기존 응답 검증을 적용한다."""
    def __init__(self, **kwargs):
        super().__init__('deepseek', **kwargs)

    def response_format(self, schema: dict) -> dict:
        return {'type': 'json_object'}

    def complete(self, system: str, user: str, schema: dict) -> Result:
        instruction='\nReturn only JSON conforming to this JSON schema:\n'+json.dumps(schema,ensure_ascii=False)
        return super().complete(system+instruction,user,schema)


# 공급자 표: 키 환경변수(앞이 우선), 호환 엔드포인트, 모델 이름 접두어(자동 판별용)
PROVIDERS = {
    "anthropic": {"key_envs": ["ANTHROPIC_API_KEY"], "prefixes": ("claude",), "label": "Claude"},
    "openai": {"key_envs": ["OPENAI_API_KEY"], "prefixes": ("gpt", "o1", "o3", "o4", "chatgpt"), "label": "GPT"},
    "google": {"key_envs": ["GEMINI_API_KEY", "GOOGLE_API_KEY"], "prefixes": ("gemini",), "label": "Gemini",
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/", "token_param": "max_tokens"},
    "xai": {"key_envs": ["XAI_API_KEY", "GROK_API_KEY"], "prefixes": ("grok",), "label": "Grok",
            "base_url": "https://api.x.ai/v1", "token_param": "max_completion_tokens"},
    "deepseek": {"key_envs": ["DEEPSEEK_API_KEY"], "prefixes": ("deepseek",), "label": "DeepSeek",
                 "base_url": "https://api.deepseek.com", "token_param": "max_tokens"},
}
PROVIDER_ALIASES = {"gemini": "google", "grok": "xai"}      # `gemini:모델` 처럼 접두어로 공급자를 직접 지정할 때


def env_first(names: list[str]) -> str | None:
    """names 중 값이 있는 첫 환경변수의 값. 값은 호출한 쪽에서도 출력하지 않는다."""
    for n in names:
        v = os.environ.get(n)
        if v:
            return v
    return None


def parse_model_spec(spec: str) -> tuple[str, str]:
    """`claude-haiku-5-5` -> ("anthropic", ...), `gemini-x` -> google, `grok-x` -> xai, `gpt-x` -> openai.
    `provider:model` 로 공급자를 직접 줄 수도 있다. 판별할 수 없으면 ValueError."""
    spec = (spec or "").strip()
    if not spec:
        raise ValueError("모델 이름이 비어 있습니다")
    if ":" in spec:
        head, rest = spec.split(":", 1)
        prov = PROVIDER_ALIASES.get(head.lower(), head.lower())
        if prov in PROVIDERS and rest.strip():
            return prov, rest.strip()
    low = spec.lower()
    for prov, p in PROVIDERS.items():
        if low.startswith(p["prefixes"]):
            return prov, spec
    raise ValueError(f"모델 '{spec}' 의 공급자를 알 수 없습니다(claude*, gpt*, gemini*, grok*, deepseek* 이거나 `공급자:모델` 형식)")


def make_backend(provider: str, model: str, **kw):
    """공급자 이름과 모델로 백엔드를 만든다."""
    if provider == "anthropic":
        return AnthropicBackend(model=model, **kw)
    if provider == "openai":
        return OpenAIBackend(model=model, **kw)
    if provider == 'deepseek':
        return DeepSeekBackend(model=model, **kw)
    if provider in ("google", "xai"):
        return OpenAICompatBackend(provider, model=model, **kw)
    raise ValueError(f"알 수 없는 공급자: {provider}")


def load_env(path: str | Path = ".env") -> None:
    """.env 의 KEY=VALUE 를 환경변수로 읽는다(이미 설정된 값은 덮어쓰지 않음). 값은 절대 출력하지 않는다."""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
