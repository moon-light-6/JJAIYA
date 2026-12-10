"""에이전트별 모델 구성(.env 또는 화면 입력).

.env 예:
    agent_A = claude-haiku-5-5     # 모델 슬롯 A 에 쓸 모델 (claude* / gpt* / gemini* / grok*, 또는 `공급자:모델`)
    agent_B = gemini-2.5-flash
    A_count = 3                    # 슬롯 A 모델을 쓰는 에이전트 수(기본 0)
    B_count = 3
    # 슬롯은 A~Z. 개수의 합은 max_count 와 정확히 같아야 한다.

이 값은 화면의 초기값이며, 모델 이름과 개수 모두 화면에서 수정할 수 있다.
에이전트는 슬롯 순서대로 배정한다: A 슬롯 개수만큼 A.. 부터, 그다음 B 슬롯 …
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

from .llm_backends import PROVIDERS, env_first, parse_model_spec

SLOTS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


@dataclass
class Slot:
    slot: str
    model: str | None            # .env 에 적은 이름(없으면 None)
    provider: str | None
    model_id: str | None         # 공급자 접두어를 뗀 실제 모델 이름
    count: int                   # .env 의 초기 개수
    error: str | None = None     # 이 슬롯 설정이 잘못된 이유

    @property
    def key_envs(self) -> list[str]:
        return PROVIDERS[self.provider]["key_envs"] if self.provider else []

    def key_ok(self, env=None) -> bool:
        return bool(self.provider) and bool(_first(env, self.key_envs))


def _first(env, names):
    if env is None:
        return env_first(names)
    for n in names:
        if env.get(n):
            return env[n]
    return None


def _get(env, name: str) -> str | None:
    """대소문자를 가리지 않고 환경변수 하나를 읽는다(`agent_A`, `AGENT_A` 모두 허용)."""
    env = os.environ if env is None else env
    for n in (name, name.upper(), name.lower()):
        v = env.get(n)
        if v is not None and str(v).strip() != "":
            return str(v).strip()
    return None


def read_composition(env=None) -> list[Slot]:
    """.env(환경변수)에서 모델 슬롯 A~Z 의 모델과 초기 개수를 읽는다."""
    out = []
    for s in SLOTS:
        raw_model, raw_count = _get(env, f"agent_{s}"), _get(env, f"{s}_count")
        model = provider = model_id = err = None
        if raw_model:
            try:
                provider, model_id = parse_model_spec(raw_model)
                model = raw_model
            except ValueError as e:
                model, err = raw_model, str(e)
        count = 0
        if raw_count is not None:
            try:
                count = int(raw_count)
                if count < 0:
                    raise ValueError
            except ValueError:
                count, err = 0, f"{s}_count 는 0 이상의 정수여야 합니다(현재 '{raw_count}')"
        out.append(Slot(s, model, provider, model_id, count, err))
    return out


def check(slots: list[Slot], counts: dict[str, int], num_agents: int, env=None) -> str | None:
    """실행해도 되는 구성인지 검사한다. 문제가 있으면 한국어 사유, 없으면 None."""
    for s in slots:
        if s.error:
            return s.error
    for k in counts:
        if k not in SLOTS:
            return f"알 수 없는 슬롯 '{k}' (A~Z 만 있습니다)"
    total = 0
    for s in slots:
        n = counts.get(s.slot, 0)
        if not isinstance(n, int) or isinstance(n, bool) or n < 0:
            return f"슬롯 {s.slot} 개수가 올바르지 않습니다"
        total += n
        if n > 0 and not s.model:
            return f"슬롯 {s.slot} 에 에이전트 {n}명을 배정했지만 .env 에 agent_{s.slot} 모델이 없습니다"
    if total != num_agents:
        return f"모델 개수의 합이 {total} 입니다. 에이전트 수 {num_agents} 와 정확히 같아야 실행됩니다"
    for s in slots:
        if counts.get(s.slot, 0) > 0 and not s.key_ok(env):
            return f"슬롯 {s.slot}({s.model}) 의 API 키 {s.key_envs[0]} 가 .env 에 없습니다"
    return None


MODEL_RE = re.compile(r"^[A-Za-z0-9._:/\-]{1,80}$")       # 화면에서 직접 입력하는 모델 이름


def entries_from_env(slots: list[Slot]) -> list[dict]:
    """.env 의 모델 슬롯을 화면 편집용 행 목록으로 바꾼다: [{provider, model, count}] (모델이 있는 슬롯만)."""
    return [{"provider": s.provider, "model": s.model_id, "count": s.count} for s in slots if s.model and not s.error]


def check_entries(entries: list[dict], num_agents: int, env=None) -> str | None:
    """화면에서 만든 구성 행 [{provider, model, count}] 을 검사한다. 문제가 있으면 한국어 사유, 없으면 None."""
    if not entries:
        return "모델 구성이 비어 있습니다"
    if len(entries) > len(SLOTS):
        return f"모델은 최대 {len(SLOTS)}개까지 추가할 수 있습니다"
    total = 0
    for n, e in enumerate(entries, 1):
        prov, model, cnt = e.get("provider"), (e.get("model") or "").strip(), e.get("count", 0)
        if prov not in PROVIDERS:
            return f"{n}번째 모델의 공급자가 올바르지 않습니다(claude/gpt/gemini/grok/deepseek 중 선택)"
        if not isinstance(cnt, int) or isinstance(cnt, bool) or cnt < 0:
            return f"{n}번째 모델의 개수가 올바르지 않습니다"
        if cnt == 0:
            continue
        if not model:
            return f"{n}번째 모델({PROVIDERS[prov]['label']}) 이름을 입력하세요"
        if not MODEL_RE.match(model):
            return f"{n}번째 모델 이름에 쓸 수 없는 글자가 있습니다(영문·숫자 . _ : / - 만)"
        total += cnt
        if not _first(env, PROVIDERS[prov]["key_envs"]):
            return f"{n}번째 모델({PROVIDERS[prov]['label']}) 의 API 키 {PROVIDERS[prov]['key_envs'][0]} 가 .env 에 없습니다"
    if total != num_agents:
        return f"모델 개수의 합이 {total} 입니다. 에이전트 수 {num_agents} 와 정확히 같아야 실행됩니다"
    return None


def assign_entries(entries: list[dict], ids: list[str]) -> dict[str, dict]:
    """행 순서대로 에이전트를 배정한다(개수 0 인 행은 건너뜀). 행 번호는 A, B, … 로 표시한다."""
    out, it = {}, iter(ids)
    for n, e in enumerate(entries):
        for _ in range(e.get("count", 0)):
            model = e["model"].strip()
            out[next(it)] = {"slot": SLOTS[n], "provider": e["provider"], "model": model, "spec": model}
    return out


def default_counts(slots: list[Slot]) -> dict[str, int]:
    return {s.slot: s.count for s in slots}


def assign(slots: list[Slot], counts: dict[str, int], ids: list[str]) -> dict[str, dict]:
    """슬롯 순서대로 에이전트를 배정한다. 반환: {에이전트 id: {slot, provider, model, spec}}."""
    out, it = {}, iter(ids)
    for s in slots:
        for _ in range(counts.get(s.slot, 0)):
            out[next(it)] = {"slot": s.slot, "provider": s.provider, "model": s.model_id, "spec": s.model}
    return out


def public_view(slots: list[Slot], num_agents: int, env=None) -> dict:
    """화면에 보여 줄 구성 정보(키 값은 절대 포함하지 않는다)."""
    counts = default_counts(slots)
    return {"slots": [{"slot": s.slot, "model": s.model, "provider": s.provider,
                       "provider_label": PROVIDERS[s.provider]["label"] if s.provider else None,
                       "count": s.count, "key_ok": s.key_ok(env), "error": s.error} for s in slots],
            "num_agents": num_agents, "total": sum(counts.values()), "error": check(slots, counts, num_agents, env),
            "entries": entries_from_env(slots),          # 화면의 편집 행 초기값(.env 에서 온 것)
            "providers": [{"id": k, "label": v["label"], "key_ok": bool(_first(env, v["key_envs"]))}
                          for k, v in PROVIDERS.items()]}


def total_exceeded(rts: list, max_tokens: int | None, max_cost: float | None) -> bool:
    """여러 Runtime 의 합계가 토큰·비용 상한을 넘었는지(상한은 판 전체에 대한 것)."""
    if max_tokens is not None and sum(r.input_tokens + r.output_tokens for r in rts) >= max_tokens:
        return True
    return max_cost is not None and sum(r.cost for r in rts) >= max_cost


def aggregate_summary(rts: list, agents_by_model: dict[str, list[str]]) -> dict:
    """모델별 Runtime 요약을 합친 연구자용 요약."""
    per = []
    for r in rts:
        s = r.summary()
        per.append({**s, "agents": agents_by_model.get(r.model, [])})
    num = ("call_count", "input_tokens", "output_tokens", "reasoning_tokens", "cached_tokens", "cost_usd",
           "elapsed_seconds", "format_errors", "refusals", "fallbacks", "system_retries")
    tot = {k: round(sum(p[k] for p in per), 6) if k in ("cost_usd", "elapsed_seconds") else sum(p[k] for p in per)
           for k in num}
    by_tag: dict = {}
    for p in per:
        for t, v in p["by_tag"].items():
            b = by_tag.setdefault(t, {"calls": 0, "input": 0, "output": 0})
            for k in b:
                b[k] += v[k]
    return {"model_name": " + ".join(f"{p['model_name']}×{len(p['agents'])}" for p in per),
            "prompt_version": per[0]["prompt_version"] if per else None, **tot,
            "price_assumed": any(p["price_assumed"] for p in per), "by_tag": by_tag, "per_model": per}


def build_team(assignment: dict[str, dict], max_tokens: int | None = None, max_cost: float | None = None,
               backend_factory=None):
    """배정표대로 같은 (공급자, 모델) 은 Runtime 하나를 공유하는 LLM 팀을 만든다.

    반환: (정책, Runtime 목록, {모델: [에이전트 id]}). 상한은 판 전체 합계로 따로 검사한다(total_exceeded).
    backend_factory(provider, model) -> 백엔드. 기본은 실제 공급자(테스트에서는 모의 백엔드를 넣는다).
    """
    from .llm import Runtime, make_llm_team
    from .llm_backends import make_backend
    factory = backend_factory or make_backend
    rts: dict[tuple, Runtime] = {}
    per_agent: dict[str, Runtime] = {}
    by_model: dict[str, list[str]] = {}
    for aid, a in assignment.items():
        key = (a["provider"], a["model"])
        if key not in rts:
            rts[key] = Runtime(factory(a["provider"], a["model"]), max_total_tokens=max_tokens, max_cost_usd=max_cost)
        per_agent[aid] = rts[key]
        by_model.setdefault(rts[key].model, []).append(aid)
    return make_llm_team(list(assignment), per_agent), list(rts.values()), by_model
