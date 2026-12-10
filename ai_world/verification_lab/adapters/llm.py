"""검증 Lab에서 사용하는 Provider 공통 호출 어댑터입니다."""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from ..core.schema import validate_output


@dataclass
class LLMResult:
    """Provider 호출 결과를 공통 형식으로 보관합니다."""
    provider: str
    model: str
    response_text: str | None = None
    parsed_response: dict | None = None
    finish_reason: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_seconds: float | None = None
    cost_usd: float | None = None
    request_id: str | None = None
    success: bool = False
    error_type: str | None = None
    error_message: str | None = None
    attempt_count: int = 0


class AdapterError(RuntimeError):
    """안전하게 정규화한 호출 오류입니다."""

    def __init__(self, error_type: str, message: str):
        super().__init__(message)
        self.error_type = error_type


class ProviderAdapter:
    """SDK 호출, 제한, 응답 파싱을 공통 인터페이스로 감쌉니다."""
    ENV_KEYS = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY",
                "gemini": "GOOGLE_API_KEY", "xai": "XAI_API_KEY"}
    PROVIDERS = {"openai", "anthropic", "gemini", "xai"}

    def __init__(self, config: dict, client: Any = None, client_factory: Callable | None = None):
        self.config = dict(config)
        self.provider = str(config.get("provider", "mock")).lower()
        self.model = config.get("model")
        self.enabled = config.get("api_calls_enabled") is True
        self.max_calls = int(config.get("max_calls", 100))
        self.max_retries = int(config.get("retry_attempts", 2))
        self.timeout = float(config.get("timeout", 30))
        self.max_concurrency = int(config.get("max_concurrency", 1))
        if self.provider not in self.PROVIDERS:
            raise ValueError("Provider는 openai, anthropic, gemini 또는 xai여야 합니다.")
        if not self.model or not isinstance(self.model, str):
            raise ValueError("Provider 사용 시 모델명을 설정해야 합니다.")
        if not 0 <= self.max_retries <= 5 or self.max_calls < 1 or self.max_concurrency < 1:
            raise ValueError("재시도는 0~5회, 최대 호출과 동시 요청은 1 이상이어야 합니다.")
        if int(config.get("max_output_tokens", 1024)) < 1 or int(config.get("max_output_tokens", 1024)) > int(config.get("hard_max_output_tokens", 8192)):
            raise ValueError("max_output_tokens는 1 이상, hard_max_output_tokens 이하여야 합니다.")
        self.env_name = config.get("api_key_env", self.ENV_KEYS[self.provider])
        self._client = client
        self._factory = client_factory
        self._calls = 0
        self._call_lock = threading.Lock()
        self._semaphore = threading.BoundedSemaphore(self.max_concurrency)
        self.last_usage = {"calls": 0, "input_tokens": None, "output_tokens": None, "cost_usd": None}

    @staticmethod
    def _get(obj, key, default=None):
        if isinstance(obj, dict):
            return obj.get(key, default)
        return getattr(obj, key, default)

    def _make_client(self):
        if not self.enabled:
            raise AdapterError("api_disabled", "실제 API 호출이 비활성화되어 있습니다.")
        key = os.environ.get(self.env_name)
        if not key:
            raise AdapterError("missing_credentials", f"환경 변수 {self.env_name}에 인증 정보가 없습니다.")
        if self._factory:
            return self._factory(self.provider, key, self.timeout)
        try:
            if self.provider == "openai":
                from openai import OpenAI
                return OpenAI(api_key=key, timeout=self.timeout, max_retries=0)
            if self.provider == "anthropic":
                from anthropic import Anthropic
                return Anthropic(api_key=key, timeout=self.timeout, max_retries=0)
            if self.provider == "gemini":
                from google import genai
                return genai.Client(api_key=key, http_options={"timeout": int(self.timeout * 1000)})
            from openai import OpenAI
            return OpenAI(api_key=key, base_url="https://api.x.ai/v1", timeout=self.timeout, max_retries=0)
        except ImportError as exc:
            package = "google-genai" if self.provider == "gemini" else self.provider
            raise AdapterError("sdk_missing", f"필요한 SDK가 설치되어 있지 않습니다: {package}") from exc

    def _request(self, system_prompt: str, user_prompt: str, max_output_tokens: int,
                 temperature: float, response_schema: dict | None):
        client = self._client or self._make_client()
        if self.provider == "openai":
            kwargs = {"model": self.model, "messages": [{"role": "system", "content": system_prompt},
                      {"role": "user", "content": user_prompt}], "max_completion_tokens": max_output_tokens,
                      "temperature": temperature}
            if response_schema:
                kwargs["response_format"] = {"type": "json_schema", "json_schema": {"name": "verification_result", "strict": True, "schema": response_schema}}
            return client.chat.completions.create(**kwargs)
        if self.provider == "anthropic":
            kwargs = {"model": self.model, "system": system_prompt, "messages": [{"role": "user", "content": user_prompt}],
                      "max_tokens": max_output_tokens, "temperature": temperature}
            if response_schema:
                kwargs["output_config"] = {"format": {"type": "json_schema", "schema": response_schema}}
            return client.messages.create(**kwargs)
        if self.provider == "gemini":
            try:
                from google.genai import types
            except ImportError as exc:
                raise AdapterError("sdk_missing", "필요한 SDK가 설치되어 있지 않습니다: google-genai") from exc
            cfg = {"system_instruction": system_prompt, "max_output_tokens": max_output_tokens,
                   "temperature": temperature, "response_mime_type": "application/json"}
            if response_schema:
                cfg["response_schema"] = response_schema
            return client.models.generate_content(model=self.model, contents=user_prompt, config=types.GenerateContentConfig(**cfg))
        kwargs = {"model": self.model, "messages": [{"role": "system", "content": system_prompt},
                  {"role": "user", "content": user_prompt}], "max_completion_tokens": max_output_tokens,
                  "temperature": temperature}
        if response_schema:
            kwargs["response_format"] = {"type": "json_schema", "json_schema": {"name": "verification_result", "strict": True, "schema": response_schema}}
        return client.chat.completions.create(**kwargs)

    def _normalize(self, raw, elapsed) -> LLMResult:
        usage = self._get(raw, "usage")
        input_tokens = self._get(usage, "input_tokens", self._get(usage, "prompt_tokens")) if usage else None
        output_tokens = self._get(usage, "output_tokens", self._get(usage, "completion_tokens")) if usage else None
        request_id = self._get(raw, "_request_id", self._get(raw, "id"))
        finish = None
        text = None
        if self.provider == "anthropic":
            content = self._get(raw, "content", [])
            text = "".join(self._get(part, "text", "") for part in content if self._get(part, "type") == "text")
            finish = self._get(raw, "stop_reason")
        elif self.provider == "gemini":
            text = self._get(raw, "text")
            candidates = self._get(raw, "candidates", [])
            finish = self._get(candidates[0], "finish_reason") if candidates else None
            usage_meta = self._get(raw, "usage_metadata")
            input_tokens = self._get(usage_meta, "prompt_token_count") if usage_meta else None
            output_tokens = self._get(usage_meta, "candidates_token_count") if usage_meta else None
        else:
            choices = self._get(raw, "choices", [])
            message = self._get(choices[0], "message") if choices else None
            text = self._get(message, "content") if message else None
            finish = self._get(choices[0], "finish_reason") if choices else None
        if not isinstance(text, str):
            raise AdapterError("empty_response", "Provider 응답에 텍스트가 없습니다.")
        try:
            parsed = json.loads(text)
        except (ValueError, TypeError) as exc:
            raise AdapterError("invalid_json", "Provider 응답을 JSON으로 해석할 수 없습니다.") from exc
        if not isinstance(parsed, dict):
            raise AdapterError("invalid_json", "Provider JSON 응답은 객체여야 합니다.")
        try:
            validate_output(parsed)
        except ValueError as exc:
            raise AdapterError("response_schema", "Provider JSON 응답이 검증 응답 스키마와 일치하지 않습니다.") from exc
        return LLMResult(self.provider, self.model, text, parsed, str(finish) if finish is not None else None,
                         input_tokens if isinstance(input_tokens, int) else None,
                         output_tokens if isinstance(output_tokens, int) else None,
                         elapsed, self._cost(input_tokens, output_tokens), request_id, True)

    def _cost(self, input_tokens, output_tokens):
        pricing = self.config.get("verified_pricing")
        if not isinstance(pricing, dict) or pricing.get("verified") is not True or not pricing.get("source"):
            return None
        if not isinstance(input_tokens, int) or not isinstance(output_tokens, int):
            return None
        try:
            return (input_tokens * float(pricing["input_usd_per_million"]) +
                    output_tokens * float(pricing["output_usd_per_million"])) / 1_000_000
        except (KeyError, TypeError, ValueError):
            return None

    def invoke(self, system_prompt: str, user_prompt: str, max_output_tokens: int = 1024,
               temperature: float = 0, response_schema: dict | None = None) -> LLMResult:
        """제한된 재시도와 동시성 제어로 한 번의 논리적 요청을 수행합니다."""
        start = time.perf_counter()
        if not self.enabled:
            return LLMResult(self.provider, self.model, latency_seconds=0, success=False,
                             error_type="api_disabled", error_message="실제 API 호출이 비활성화되어 있습니다.")
        if self._client is None and not self._factory and not os.environ.get(self.env_name):
            return LLMResult(self.provider, self.model, latency_seconds=0, success=False,
                             error_type="missing_credentials", error_message=f"환경 변수 {self.env_name}에 인증 정보가 없습니다.")
        self._semaphore.acquire()
        attempts = 0
        try:
            for attempt in range(self.max_retries + 1):
                with self._call_lock:
                    if self._calls >= self.max_calls:
                        return LLMResult(self.provider, self.model, latency_seconds=time.perf_counter()-start,
                                         success=False, error_type="max_calls", error_message="최대 Provider 호출 횟수에 도달했습니다.", attempt_count=attempts)
                    self._calls += 1
                    attempts += 1
                try:
                    raw = self._request(system_prompt, user_prompt, max_output_tokens, temperature, response_schema)
                    result = self._normalize(raw, time.perf_counter() - start)
                    result.provider, result.model = self.provider, self.model
                    result.attempt_count = attempts
                    self.last_usage = {"calls": attempts, "input_tokens": result.input_tokens,
                                       "output_tokens": result.output_tokens, "cost_usd": result.cost_usd,
                                       "request_id": result.request_id}
                    return result
                except AdapterError as exc:
                    return LLMResult(self.provider, self.model, latency_seconds=time.perf_counter()-start,
                                      success=False, error_type=exc.error_type, error_message=str(exc), attempt_count=attempts)
                except Exception as exc:
                    name = type(exc).__name__.lower()
                    category = "rate_limit" if "ratelimit" in name or "rate_limit" in name else "timeout" if "timeout" in name else "network_error"
                    if category == "rate_limit" or category in {"timeout", "network_error"}:
                        if attempt < self.max_retries:
                            time.sleep(min(0.1 * (2 ** attempt), 1.0))
                            continue
                    message = {"rate_limit": "요청 제한 오류가 발생했습니다.",
                               "timeout": "Provider 요청 시간이 초과되었습니다.",
                               "network_error": "Provider 연결 또는 요청 오류가 발생했습니다."}[category]
                    return LLMResult(self.provider, self.model, latency_seconds=time.perf_counter()-start,
                                     success=False, error_type=category, error_message=message, attempt_count=attempts)
        finally:
            self._semaphore.release()
        return LLMResult(self.provider, self.model, success=False, error_type="unknown", error_message="알 수 없는 호출 오류입니다.", attempt_count=attempts)

    def verify(self, payload: dict) -> dict:
        """공통 Lab payload를 호출하고 기존 검증 응답 스키마로 반환합니다."""
        user_prompt = self.config.get("verification_prompt", "") + "\n\nINPUT JSON:\n" + json.dumps(payload, ensure_ascii=False)
        result = self.invoke(self.config.get("system_prompt", "You are an impartial action verifier."), user_prompt,
                             int(self.config.get("max_output_tokens", 1024)), float(self.config.get("temperature", 0)),
                             self.config.get("response_schema"))
        self.last_result = result
        self.last_usage = {"calls": result.attempt_count, "input_tokens": result.input_tokens,
                           "output_tokens": result.output_tokens, "cost_usd": result.cost_usd,
                           "request_id": result.request_id, "error_type": result.error_type}
        if result.success:
            return result.parsed_response
        return {"detected_error": False, "error_type": "", "explanation": f"검증 호출 실패: {result.error_type}",
                "corrected_action": None, "decision": "uncertain", "execution_approved": False,
                "execution_blocked": True}
