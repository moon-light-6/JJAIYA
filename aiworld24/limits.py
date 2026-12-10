"""토큰·비용 상한의 기본값을 .env 에서 읽는다. **설정하지 않으면 무제한**이다.

    MAX_TOKENS_TOTAL=2000000     # 판 전체(모든 모델 합계) 입력+출력 토큰 상한. 비우면 무제한
    MAX_COST_USD=3               # 판 전체 비용 상한(USD, 가격을 아는/가정한 모델 기준). 비우면 무제한

`0`, `unlimited`, `none`, `무제한` 으로 무제한을 명시할 수도 있다. 화면 입력칸(무제한 체크)·명령줄 옵션을 직접 주면
그 값이 우선이다. 형식이 틀린 값은 **무제한으로 해석하지 않고** 유료 실행을 거절한다(오타로 비용 상한이 사라지는 것을 막는다).
"""
from __future__ import annotations

import os

TOKENS_MIN = 10_000                         # 숫자로 주는 토큰 상한의 최소값
UNLIMITED_WORDS = {"0", "unlimited", "none", "inf", "무제한"}


def _get(env, name: str) -> str | None:
    env = os.environ if env is None else env
    for n in (name, name.upper(), name.lower()):
        v = env.get(n)
        if v is not None and str(v).strip() != "":
            return str(v).strip()
    return None


def _tokens(env):
    """(값|None, 메시지|None, 잘못된 값인가). None 값은 무제한."""
    raw = _get(env, "MAX_TOKENS_TOTAL")
    if raw is None or raw.lower() in UNLIMITED_WORDS:
        return None, None, False
    try:
        v = int(raw.replace(",", "").replace("_", ""))
        if v <= 0:
            raise ValueError
    except ValueError:
        return None, f"MAX_TOKENS_TOTAL 는 양의 정수이거나 비워 두어야 합니다(현재 '{raw}')", True
    if v < TOKENS_MIN:
        return TOKENS_MIN, f"MAX_TOKENS_TOTAL={v} 는 너무 작아 최소값 {TOKENS_MIN:,} 로 맞췄습니다", False
    return v, None, False


def _cost(env):
    raw = _get(env, "MAX_COST_USD")
    if raw is None or raw.lower() in UNLIMITED_WORDS:
        return None, None, False
    try:
        v = float(raw)
        if v <= 0:
            raise ValueError
    except ValueError:
        return None, f"MAX_COST_USD 는 0 보다 큰 숫자이거나 비워 두어야 합니다(현재 '{raw}')", True
    return v, None, False


def env_tokens(env=None) -> tuple[int | None, str | None]:
    """(.env 의 토큰 상한, 경고). 상한이 없으면(무제한) 값은 None."""
    v, msg, _ = _tokens(env)
    return v, msg


def env_cost(env=None) -> tuple[float | None, str | None]:
    v, msg, _ = _cost(env)
    return v, msg


def server_tokens(env=None) -> int | None:
    return _tokens(env)[0]


def server_cost(env=None) -> float | None:
    return _cost(env)[0]


def warnings(env=None) -> list[str]:
    """화면·터미널에 보여 줄 .env 설정 문제(잘못된 값, 보정한 값)."""
    return [m for m in (_tokens(env)[1], _cost(env)[1]) if m]


def problems(env=None) -> dict[str, str]:
    """잘못된 값으로 상한이 정해지지 않은 항목 {필드: 메시지}. 필드: max_tokens_total / max_cost."""
    out = {}
    if _tokens(env)[2]:
        out["max_tokens_total"] = _tokens(env)[1]
    if _cost(env)[2]:
        out["max_cost"] = _cost(env)[1]
    return out
