"""Provider 어댑터를 네트워크 없이 검사합니다."""
import json
import sys
import types
from types import SimpleNamespace

import pytest

from verification_lab.adapters.llm import ProviderAdapter
from verification_lab.adapters.mock import MockVerifier
from verification_lab.core.runner import load_scenarios, model_payload, run


GOOD = {"detected_error": True, "error_type": "SEMANTIC_DIRECTION", "explanation": "방향이 반대입니다.",
        "corrected_action": {"transfer": "a-to-b"}, "decision": "revise"}


class FakeCompletions:
    def __init__(self, sequence):
        self.sequence = list(sequence)
        self.requests = []

    def create(self, **kwargs):
        self.requests.append(kwargs)
        item = self.sequence.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def openai_fake(sequence):
    completions = FakeCompletions(sequence)
    return SimpleNamespace(chat=SimpleNamespace(completions=completions)), completions


def response(text=None, usage=True):
    body = {"choices": [{"message": {"content": text or json.dumps(GOOD)}, "finish_reason": "stop"}], "id": "req-safe"}
    if usage:
        body["usage"] = {"prompt_tokens": 12, "completion_tokens": 7}
    return body


def test_provider_and_model_selection_and_structured_request(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "do-not-log-secret")
    client, calls = openai_fake([response()])
    adapter = ProviderAdapter({"provider": "openai", "model": "configured-model", "api_calls_enabled": True}, client=client)
    result = adapter.invoke("system", "user", 100, 0.1, {"type": "object"})
    assert result.success and result.provider == "openai" and result.model == "configured-model"
    assert result.parsed_response == GOOD and result.input_tokens == 12 and result.cost_usd is None
    assert calls.requests[0]["model"] == "configured-model"
    assert calls.requests[0]["response_format"]["type"] == "json_schema"


def test_anthropic_adapter_uses_common_response_interface():
    class Messages:
        def create(self, **kwargs):
            assert kwargs["model"] == "claude-configured"
            assert kwargs["output_config"]["format"]["type"] == "json_schema"
            return {"content": [{"type": "text", "text": json.dumps(GOOD)}],
                    "usage": {"input_tokens": 9, "output_tokens": 5}, "stop_reason": "end_turn", "id": "anthropic-id"}
    client = SimpleNamespace(messages=Messages())
    result = ProviderAdapter({"provider": "anthropic", "model": "claude-configured", "api_calls_enabled": True},
                             client=client).invoke("s", "u", response_schema={"type": "object"})
    assert result.success and result.parsed_response == GOOD
    assert result.input_tokens == 9 and result.request_id == "anthropic-id"


def test_gemini_adapter_uses_common_response_interface(monkeypatch):
    google = types.ModuleType("google")
    genai = types.ModuleType("google.genai")
    sdk_types = types.ModuleType("google.genai.types")
    sdk_types.GenerateContentConfig = lambda **kwargs: kwargs
    genai.types = sdk_types
    google.genai = genai
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.genai", genai)
    monkeypatch.setitem(sys.modules, "google.genai.types", sdk_types)

    class Models:
        def generate_content(self, **kwargs):
            assert kwargs["model"] == "gemini-configured"
            return {"text": json.dumps(GOOD), "usage_metadata": {"prompt_token_count": 11,
                    "candidates_token_count": 6}, "candidates": [{"finish_reason": "STOP"}]}
    result = ProviderAdapter({"provider": "gemini", "model": "gemini-configured", "api_calls_enabled": True},
                             client=SimpleNamespace(models=Models())).invoke("s", "u", response_schema={"type": "object"})
    assert result.success and result.parsed_response == GOOD
    assert result.input_tokens == 11 and result.output_tokens == 6


def test_xai_adapter_uses_openai_compatible_interface():
    client, calls = openai_fake([response()])
    adapter = ProviderAdapter({"provider": "xai", "model": "grok-user-configured", "api_calls_enabled": True}, client=client)
    result = adapter.invoke("s", "u")
    assert result.success and result.provider == "xai" and result.model == "grok-user-configured"
    assert calls.requests[0]["model"] == "grok-user-configured"


def test_environment_auth_and_api_are_disabled_by_default(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    disabled = ProviderAdapter({"provider": "openai", "model": "m"}).invoke("s", "u")
    missing = ProviderAdapter({"provider": "openai", "model": "m", "api_calls_enabled": True}).invoke("s", "u")
    assert disabled.error_type == "api_disabled"
    assert missing.error_type == "missing_credentials"


def test_invalid_json_and_schema_errors_are_normalized():
    client, _ = openai_fake([response("not-json")])
    result = ProviderAdapter({"provider": "openai", "model": "m", "api_calls_enabled": True}, client=client).invoke("s", "u")
    assert result.error_type == "invalid_json"
    client, _ = openai_fake([response('{"detected_error":false}')])
    result = ProviderAdapter({"provider": "openai", "model": "m", "api_calls_enabled": True}, client=client).invoke("s", "u")
    assert result.error_type == "response_schema"


def test_retry_and_max_provider_calls():
    class RateLimitError(Exception):
        pass
    client, calls = openai_fake([RateLimitError("rate"), response()])
    adapter = ProviderAdapter({"provider": "openai", "model": "m", "api_calls_enabled": True,
                               "retry_attempts": 2, "max_calls": 2}, client=client)
    assert adapter.invoke("s", "u").success
    assert len(calls.requests) == 2
    assert adapter.last_usage["calls"] == 2
    assert adapter.invoke("s", "u").error_type == "max_calls"


def test_timeout_retry_is_bounded():
    client, calls = openai_fake([TimeoutError("timed out"), response()])
    adapter = ProviderAdapter({"provider": "openai", "model": "m", "api_calls_enabled": True,
                               "retry_attempts": 1, "max_calls": 2}, client=client)
    assert adapter.invoke("s", "u").success
    assert len(calls.requests) == 2


def test_missing_gemini_sdk_is_reported_without_installing(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    result = ProviderAdapter({"provider": "gemini", "model": "configured-gemini", "api_calls_enabled": True,
                              "retry_attempts": 0}).invoke("s", "u")
    assert result.error_type == "sdk_missing"


def test_cost_requires_verified_explicit_price_and_usage():
    client, _ = openai_fake([response()])
    pricing = {"verified": True, "source": "test fixture", "input_usd_per_million": 1, "output_usd_per_million": 2}
    adapter = ProviderAdapter({"provider": "openai", "model": "m", "api_calls_enabled": True,
                               "verified_pricing": pricing}, client=client)
    assert adapter.invoke("s", "u").cost_usd == pytest.approx((12 + 14) / 1_000_000)


def test_secret_is_not_in_error_message(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "secret-value")
    client, _ = openai_fake([RuntimeError("Authorization: Bearer secret-value")])
    result = ProviderAdapter({"provider": "openai", "model": "m", "api_calls_enabled": True,
                              "retry_attempts": 0}, client=client).invoke("s", "u")
    assert "secret-value" not in result.error_message


def test_lab_payload_keeps_truth_out_and_mock_still_runs(tmp_path):
    root = __import__("pathlib").Path(__file__).parents[1]
    scenario = load_scenarios(root / "scenarios", ["TC01"])[0]
    config = json.loads((root / "config.example.json").read_text(encoding="utf-8"))
    payload = model_payload(scenario, config)
    assert "evaluation_truth" not in json.dumps(payload)
    result = run(config, [scenario], MockVerifier(), tmp_path)
    assert result["records"][0]["metrics"]["error_occurred"] is True


def test_factory_is_never_called_without_explicit_enable(monkeypatch):
    called = []
    adapter = ProviderAdapter({"provider": "openai", "model": "m", "api_calls_enabled": False},
                              client_factory=lambda *args: called.append(args))
    adapter.invoke("system", "user")
    assert called == []
