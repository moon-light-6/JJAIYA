from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml
from dotenv import load_dotenv
from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI, OpenAIEmbeddings

PROJECT_ROOT =Path(__file__).resolve().parents[3]
CONFIG_PATH = PROJECT_ROOT / "configs" / "models.yaml"
load_dotenv(PROJECT_ROOT / ".env")

# provider → 기본 API 키 환경변수 이름과 기본 주소. models.yaml에 provider가 없으면 openai.
# openai: OpenAI 및 vLLM·Qwen 같은 OpenAI 호환 서버 (base_url로 구분)
# deepseek: OpenAI 호환 API라 ChatOpenAI를 쓰고 주소만 기본값으로 채운다.
PROVIDERS = {
    "openai": {"key_env": "OPENAI_API_KEY", "base_url": None},
    "anthropic": {"key_env": "ANTHROPIC_API_KEY", "base_url": None},
    "google": {"key_env": "GEMINI_API_KEY", "base_url": None},
    "deepseek": {"key_env": "DEEPSEEK_API_KEY", "base_url": "https://api.deepseek.com"},
}

# get_chat_model(name) name= small, large
@lru_cache(maxsize=1)
def load_model_config(path: Path = CONFIG_PATH) -> dict:
    if not path.is_file():
        raise FileNotFoundError(f"모델 설정 파일이 없습니다: {path}")
    with open(path, encoding="utf-8") as f:
        config = yaml.safe_load(f)
    if not isinstance(config, dict) or "models" not in config:
        raise ValueError(f"models.yaml에 'models' 섹션이 없습니다: {path}")

    return config


def _resolve_api_key(name: str, cfg: dict) -> str:
    """cfg에서 api_key_env를 꺼내(cfg에서 제거됨) 실제 키 값을 반환한다.

    GPT에는 OpenAI 키가 필요하다. 별도 모델 서버는 설정된 키를 쓰고, 없으면 더미 값을 쓴다.
    """
    key_env = cfg.pop("api_key_env", None)
    api_key = os.getenv(key_env) if key_env else None
    if not api_key:
        if cfg.get("base_url") is None:
            raise RuntimeError(
                f"'{name}' 모델의 API 키가 없습니다. .env에 {key_env}를 설정하세요."
            )
        # 인증 없는 로컬 모델 서버용 기본값이다. 인증된 서버는 api_key_env의 키가 필요하다.
        api_key = "EMPTY"
    return api_key


def _resolve_base_url(cfg: dict) -> None:
    """Qwen 서버 주소를 환경변수로 덮어쓰고 잘못된 주소는 호출 전에 거부한다."""
    from urllib.parse import urlparse

    # 환경변수 이름은 클라이언트 생성자에 넘길 수 없으므로 설정에서 꺼낸다.
    variable = cfg.pop("base_url_env", None)
    if not variable:
        return
    value = os.getenv(variable)
    if value is not None:
        if not value.strip():
            raise ValueError(f"{variable}가 비어 있습니다. Qwen 서버의 /v1 주소를 지정하세요.")
        cfg["base_url"] = value.strip().rstrip("/")
    parsed = urlparse(str(cfg.get("base_url") or ""))
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.query or parsed.fragment:
        raise ValueError(f"{variable}에는 올바른 HTTP(S) 서버 주소를 지정하세요.")
    if parsed.path.rstrip("/") != "/v1":
        raise ValueError(f"{variable} 주소는 /v1로 끝나야 합니다.")


def _resolve_model(cfg: dict) -> None:
    """model_env에 적힌 환경변수가 있으면 그 값으로 모델 ID를 덮어쓴다 (예: ANTHROPIC_MODEL)."""
    variable = cfg.pop("model_env", None)
    value = os.getenv(variable, "").strip() if variable else ""
    if value:
        cfg["model"] = value
    if not cfg.get("model"):
        hint = f" 또는 .env의 {variable}" if variable else ""
        raise ValueError(f"모델 ID가 없습니다. models.yaml의 model{hint}를 지정하세요.")


class DeepSeekChatOpenAI(ChatOpenAI):
    """OpenAI 호환 클라이언트가 바꾼 출력 제한을 DeepSeek의 네이티브 키로 복원한다."""
    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        """실제로 전송되는 요청에서 max_completion_tokens 대신 max_tokens를 사용한다."""
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        if 'max_completion_tokens' in payload:
            payload['max_tokens'] = payload.pop('max_completion_tokens')
        return payload


def _chat_class(provider: str):
    """provider별 LangChain 채팅 클래스. 쓰지 않는 공급자 패키지는 불러오지 않는다."""
    if provider == 'deepseek':
        return DeepSeekChatOpenAI
    if provider == "openai":
        return ChatOpenAI
    if provider == "anthropic":
        from langchain_anthropic import ChatAnthropic
        return ChatAnthropic
    if provider == "google":
        from langchain_google_genai import ChatGoogleGenerativeAI
        return ChatGoogleGenerativeAI
    raise AssertionError(provider)


def get_chat_model(name: str, **overrides) -> BaseChatModel:

    # ① 모델 설정 찾기
    models = load_model_config()["models"]
    if name not in models:
        raise ValueError(f"알 수 없는 모델 이름: {name!r} (사용 가능: {list(models)})")
    if name == "embedding":
        raise ValueError("'embedding'은 채팅 모델이 아닙니다. get_embeddings()를 사용하세요.")

    # ② 캐시 원본을 건드리지 않도록 새 dict로 합치기 (뒤의 overrides가 우선)
    cfg = {**models[name], **overrides}

    # ③ 공급자: 없으면 openai. 키 환경변수·기본 주소는 공급자 기본값을 쓰고 yaml 값이 우선한다.
    provider = str(cfg.pop("provider", None) or "openai").lower()
    if provider not in PROVIDERS:
        raise ValueError(f"'{name}' 모델의 provider {provider!r}를 지원하지 않습니다 (사용 가능: {list(PROVIDERS)})")
    defaults = PROVIDERS[provider]
    cfg.setdefault("api_key_env", defaults["key_env"])
    if cfg.get("base_url") is None and defaults["base_url"]:
        cfg["base_url"] = defaults["base_url"]

    # 생각 토큰이 출력 한도에 들어가는 모델은 역할에서 더 작은 한도를 줘도 최소치를 지킨다.
    floor = cfg.pop("min_max_tokens", None)
    if floor:
        cfg["max_tokens"] = max(cfg.get("max_tokens") or 0, floor)

    # ④ 모델 ID: model_env 환경변수가 있으면 우선
    _resolve_model(cfg)

    # temperature를 거부하는 모델(gpt-6 계열, claude-haiku-5-5 등)은 역할·호출에서 준 값도 버린다.
    if cfg.pop("supports_temperature", True) is False:
        cfg.pop("temperature", None)

    # Qwen 모델은 QWEN_BASE_URL 또는 명시한 기본 서버로만 연결한다.
    # 기존 GPT 모델은 base_url_env가 없으므로 기존 설정을 그대로 사용한다.
    _resolve_base_url(cfg)

    # ⑤ API 키: 환경변수 이름을 꺼내고(cfg에서 제거) 실제 값을 읽기.
    # OpenAI 이외 공급자는 기본 주소가 있어도 키가 반드시 필요하다.
    if provider != "openai" and not os.getenv(cfg.get("api_key_env") or ""):
        raise RuntimeError(f"'{name}' 모델의 API 키가 없습니다. .env에 {cfg.get('api_key_env')}를 설정하세요.")
    api_key = _resolve_api_key(name, cfg)

    # ⑥ 값이 None인 항목은 넘기지 않음 (base_url: null → 공급자 기본 주소)
    cfg = {k: v for k, v in cfg.items() if v is not None}

    # ⑦ yaml 키 이름 = 각 LangChain 클래스 인자 이름이라 그대로 펼쳐서 넘김
    return _chat_class(provider)(api_key=api_key, **cfg)


def message_text(response) -> str:
    """응답 본문 문자열. Gemini 등은 content가 블록 목록이라 AIMessage.text로 글자만 모은다."""
    from langchain_core.messages import BaseMessage
    if isinstance(response, BaseMessage):
        return response.text
    return str(getattr(response, "content", response))


def model_label(model) -> str | None:
    """로그용 모델 이름. ChatOpenAI는 model_name, Anthropic·Gemini는 model 속성을 쓴다."""
    return getattr(model, "model_name", None) or getattr(model, "model", None)


def structured(model, schema):
    """공급자에 맞는 방식으로 구조화 출력을 붙인다.

    - OpenAI(및 vLLM·Qwen 등 호환 서버, 테스트용 가짜 모델): 기존과 같은 json_schema + strict
    - DeepSeek: json_schema 응답 형식을 지원하지 않아 function_calling
    - Anthropic: 도구 호출 방식(function_calling)이 모델 전반에서 안정적이다
    - Google Gemini: json_schema (strict 옵션 없음)
    """
    from fin_research.llm.agent_scope import ScopedModel
    underlying = model.base_model if isinstance(model, ScopedModel) else model
    cls = type(underlying).__name__
    if cls == "ChatAnthropic":
        return model.with_structured_output(schema, method="function_calling")
    if cls == "ChatGoogleGenerativeAI":
        return model.with_structured_output(schema, method="json_schema")
    if "deepseek" in str(getattr(model, "openai_api_base", None) or ""):
        return model.with_structured_output(schema, method="function_calling")
    return model.with_structured_output(schema, method="json_schema", strict=True)


def get_embeddings(name: str = "embedding", **overrides) -> OpenAIEmbeddings:
    # ① 모델 설정 찾기
    models = load_model_config()["models"]
    if name not in models:
        raise ValueError(f"알 수 없는 모델 이름: {name!r} (사용 가능: {list(models)})")

    # ② 새 dict로 합치기
    cfg = {**models[name], **overrides}

    # ③ API 키
    api_key = _resolve_api_key(name, cfg)

    # ④ vLLM 등 OpenAI가 아닌 서버면 tiktoken 토큰화 없이 원문 텍스트를 보냄
    if cfg.get("base_url") is not None:
        cfg.setdefault("check_embedding_ctx_length", False)

    # ⑤ None 제거 후 생성
    cfg = {k: v for k, v in cfg.items() if v is not None}
    return OpenAIEmbeddings(api_key=api_key, **cfg)


if __name__ == "__main__":
    llm = get_chat_model("small")
    print(llm.model_name, llm.temperature)  # gpt-6-luna, temperature 미지정
    print(llm.invoke("삼성전자는 어떤 회사야? 한 문장으로").content)

    print(get_chat_model("large", temperature=0).temperature)  # 0
    print(get_chat_model("large").temperature)  # 0.2 ← 캐시 오염 없음

    try:
        get_chat_model("medium")
    except ValueError as e:
        print("OK:", e)

    emb = get_embeddings()
    vec = emb.embed_query("영업이익률")
    print(len(vec))  # 1536 (text-embedding-3-small)
    print(vec[:3])
