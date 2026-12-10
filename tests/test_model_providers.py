"""models.yaml의 provider별 모델 생성과 구조화 출력 방식 선택 (실제 API 호출 없음)."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from langchain_anthropic import ChatAnthropic
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI
from pydantic import BaseModel

from fin_research.llm import client
from fin_research.llm.client import get_chat_model, message_text, model_label, structured

CONFIG = {"models": {
    "gpt": {"model": "gpt-test", "api_key_env": "OPENAI_API_KEY", "temperature": 0.0},
    "claude": {"provider": "anthropic", "model": None, "model_env": "ANTHROPIC_MODEL", "max_tokens": 100,
               "supports_temperature": False},
    "gemini": {"provider": "google", "model": "gemini-test", "model_env": "GEMINI_MODEL"},
    "deepseek": {"provider": "deepseek", "model": "deepseek-test"},
    "weird": {"provider": "nope", "model": "x"},
}}
KEYS = {"OPENAI_API_KEY": "sk-fake", "ANTHROPIC_API_KEY": "sk-ant-fake",
        "GEMINI_API_KEY": "gm-fake", "DEEPSEEK_API_KEY": "ds-fake",
        "ANTHROPIC_MODEL": "claude-test", "GEMINI_MODEL": ""}


class Schema(BaseModel):
    answer: str


class ProviderTest(unittest.TestCase):
    def setUp(self):
        patches = [patch.object(client, "load_model_config", return_value=CONFIG),
                   patch.dict(os.environ, KEYS)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_default_provider_is_openai(self):
        model = get_chat_model("gpt")
        self.assertIsInstance(model, ChatOpenAI)
        self.assertEqual(model_label(model), "gpt-test")

    def test_anthropic_reads_model_id_from_env(self):
        model = get_chat_model("claude")
        self.assertIsInstance(model, ChatAnthropic)
        self.assertEqual(model_label(model), "claude-test")
        self.assertEqual(model.max_tokens, 100)

    def test_google_uses_gemini_key_and_yaml_model_when_env_empty(self):
        model = get_chat_model("gemini")
        self.assertIsInstance(model, ChatGoogleGenerativeAI)
        self.assertEqual(model_label(model), "gemini-test")

    def test_deepseek_is_openai_compatible_with_default_url(self):
        model = get_chat_model("deepseek")
        self.assertIsInstance(model, ChatOpenAI)
        self.assertEqual(model.openai_api_base, "https://api.deepseek.com")

    def test_missing_key_for_hosted_provider_raises(self):
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}):
            with self.assertRaisesRegex(RuntimeError, "DEEPSEEK_API_KEY"):
                get_chat_model("deepseek")

    def test_missing_model_id_raises(self):
        with patch.dict(os.environ, {"ANTHROPIC_MODEL": ""}):
            with self.assertRaisesRegex(ValueError, "ANTHROPIC_MODEL"):
                get_chat_model("claude")

    def test_unknown_provider_raises(self):
        with self.assertRaisesRegex(ValueError, "provider"):
            get_chat_model("weird")

    def test_overrides_do_not_mutate_cached_config(self):
        get_chat_model("claude", temperature=0.5)
        self.assertNotIn("temperature", CONFIG["models"]["claude"])
        self.assertIn("model_env", CONFIG["models"]["claude"])
        self.assertIn("supports_temperature", CONFIG["models"]["claude"])

    def test_temperature_dropped_when_model_rejects_it(self):
        # 역할(writer 0.3 등)에서 준 temperature도 보내지 않는다
        self.assertIsNone(get_chat_model("claude", temperature=0.3).temperature)
        self.assertEqual(get_chat_model("gpt", temperature=0.3).temperature, 0.3)

    def test_message_text_joins_block_content(self):
        from langchain_core.messages import AIMessage
        blocks = AIMessage(content=[{"type": "text", "text": "서"}, {"type": "text", "text": "울"}])
        self.assertEqual(message_text(blocks), "서울")
        self.assertEqual(message_text(AIMessage("서울")), "서울")


class StructuredTest(unittest.TestCase):
    def setUp(self):
        p = patch.object(client, "load_model_config", return_value=CONFIG)
        p.start()
        self.addCleanup(p.stop)
        e = patch.dict(os.environ, KEYS)
        e.start()
        self.addCleanup(e.stop)

    def _kwargs(self, name):
        model = get_chat_model(name)
        with patch.object(type(model), "with_structured_output", return_value="ok") as call:
            self.assertEqual(structured(model, Schema), "ok")
        return call.call_args.kwargs

    def test_openai_keeps_strict_json_schema(self):
        self.assertEqual(self._kwargs("gpt"), {"method": "json_schema", "strict": True})

    def test_anthropic_uses_function_calling(self):
        self.assertEqual(self._kwargs("claude"), {"method": "function_calling"})

    def test_google_uses_json_schema_without_strict(self):
        self.assertEqual(self._kwargs("gemini"), {"method": "json_schema"})

    def test_deepseek_uses_function_calling(self):
        self.assertEqual(self._kwargs("deepseek"), {"method": "function_calling"})


class RealConfigTest(unittest.TestCase):
    def test_models_yaml_roles_still_valid(self):
        from fin_research.llm.router import validate_roles
        validate_roles()


if __name__ == "__main__":
    unittest.main()
