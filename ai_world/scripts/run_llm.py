"""LLM 에이전트로 v2.4 엔진을 돌린다.  공급자: openai / anthropic / google(Gemini) / xai(Grok) / mixed(.env 모델 구성) / mock.

  python scripts/run_llm.py --mock --turns 12                       # 키 없이 파이프라인 점검
  python scripts/run_llm.py --provider openai --turns 10 --max-tokens-total 2500000 --max-cost 0.6
  python scripts/run_llm.py --provider anthropic --turns 10         # ANTHROPIC_API_KEY 필요
  python scripts/run_llm.py --provider google --model gemini-...    # GEMINI_API_KEY 필요
  python scripts/run_llm.py --provider mixed --turns 30             # .env 의 agent_A.. / A_count.. 대로 에이전트별 모델
  python scripts/run_llm.py --provider mixed --counts A=2,B=4       # 개수 합은 max_count 와 일치해야 실행

비용 상한은 턴 사이에 확인한다(한 턴 안에서는 넘을 수 있음). 가격을 모르는 모델은 --price-in/--price-out 을 주거나
--max-tokens-total 로 상한을 건다. API 키 값은 출력·저장하지 않는다. 종료 사유는 max_turns / all_dead /
budget_exceeded(연구자 중단) / system_error 로 구분해 기록한다.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from aiworld24.config import configured_agents, agent_ids, load_config  # noqa: E402
from aiworld24.engine import Engine  # noqa: E402
from aiworld24.llm import Runtime, make_llm_team  # noqa: E402
from aiworld24 import composition as comp  # noqa: E402
from aiworld24 import limits  # noqa: E402
from aiworld24.llm_backends import AnthropicBackend, OpenAIBackend, PolicyError, load_env, make_backend  # noqa: E402
from aiworld24.llm_mock import MockBackend  # noqa: E402
from aiworld24.runlog import export_run  # noqa: E402
from aiworld24.checkpoint import capture, load as load_checkpoint, restore, save as save_checkpoint  # noqa: E402


def build_runtime(a, seed: int) -> Runtime:
    prices = (a.price_in, a.price_out) if a.price_in is not None and a.price_out is not None else None
    if a.mock:
        backend = MockBackend(seed, error_rate=a.mock_error_rate)
    elif a.provider == "anthropic":
        backend = AnthropicBackend(model=a.model, effort=a.effort or "low")
    elif a.provider in ("google", "xai"):
        backend = make_backend(a.provider, a.model, reasoning_effort=a.effort)
    else:
        backend = OpenAIBackend(model=a.model, reasoning_effort=a.effort)
    return Runtime(backend, prices=prices, max_cost_usd=a.max_cost, max_total_tokens=a.max_tokens_total)


def parse_counts(text: str | None) -> dict[str, int] | None:
    """`A=2,B=4` -> {"A": 2, "B": 4}. 없으면 None(.env 초기값 사용)."""
    if not text:
        return None
    out = {}
    for part in text.split(","):
        k, _, v = part.partition("=")
        out[k.strip().upper()] = int(v)
    return out


def run_mixed(a, cfg, ids) -> dict:
    """.env 의 모델 구성대로 에이전트마다 다른 모델로 돌린다. 개수의 합이 에이전트 수와 다르면 실행하지 않는다."""
    slots = comp.read_composition()
    counts = parse_counts(a.counts) or comp.default_counts(slots)
    err = comp.check(slots, counts, len(ids))
    if err:
        raise SystemExit(f"실행할 수 없습니다: {err}")
    assignment = comp.assign(slots, counts, ids)
    policy, rts, by_model = comp.build_team(assignment, a.max_tokens_total, a.max_cost)
    eng = Engine(cfg, policy, a.seed)
    print(f"mixed {', '.join(f'{m}×{len(v)}' for m, v in by_model.items())} turns={a.turns} seed={a.seed} "
          f"max_tokens_total={a.max_tokens_total} max_cost={a.max_cost}")
    try:
        while eng.world.turn < cfg["max_turns"] and eng.end_reason is None:
            if comp.total_exceeded(rts, a.max_tokens_total, a.max_cost):
                eng.end_reason = "budget_exceeded"
                break
            eng.run_turn()
            if not a.quiet:
                alive = sum(x.alive for x in eng.world.agents.values())
                print(f"  turn {eng.world.turn:>3} alive {alive} calls {sum(r.calls for r in rts)} "
                      f"tokens {sum(r.input_tokens + r.output_tokens for r in rts)} cost ${sum(r.cost for r in rts):.4f}")
    except (Exception, KeyboardInterrupt) as e:               # API 장애뿐 아니라 어떤 오류·중단도 로그는 남긴다
        eng.end_reason = "researcher_abort" if isinstance(e, KeyboardInterrupt) else "system_error"
        print(f"{eng.end_reason}: {type(e).__name__}: {e}")
    try:
        eng.finish("max_turns" if eng.end_reason is None else None)
    except Exception as e:  # noqa: BLE001
        print(f"finish failed: {type(e).__name__}: {e}")
    s = comp.aggregate_summary(rts, by_model)
    out = a.out or os.path.join("logs", f"llm_mixed_s{a.seed}")
    summary = export_run(eng, out, f"llm-mixed-{a.seed}-{a.facility_rule}",
                         {**s, "facility_rule": a.facility_rule, "agent_models": assignment})
    print(f"end_reason={eng.end_reason} survivors={summary['survivors']} calls={s['call_count']} "
          f"tokens in/out={s['input_tokens']}/{s['output_tokens']} cost=${s['cost_usd']} "
          f"format_errors={s['format_errors']} fallbacks={s['fallbacks']} log={out}")
    return {"summary": summary, "runtime": s, "end_reason": eng.end_reason}


def run(a) -> dict:
    a = argparse.Namespace(**vars(a))
    resume = getattr(a, "resume", None)
    data = load_checkpoint(resume) if resume else None
    if getattr(a, "check_resume", False):
        if data is None:
            raise ValueError("--check-resume requires --resume DIR")
        print(f"Resume verified: turn={data['turn']} next_turn={data['turn'] + 1} "
              f"model={data['backend']['model']} calls={data['runtime']['call_count']} "
              f"tokens={data['runtime']['input_tokens'] + data['runtime']['output_tokens']} (no API calls)")
        return {"verified": True, "turn": data["turn"], "runtime": data["runtime"]}
    defaults = {"turns": 10, "seed": 1, "provider": "openai", "facility_rule": "v1"}
    if data:
        defaults.update(turns=data["config"]["max_turns"], seed=data["seed"],
                        provider=data["backend"]["provider"], facility_rule=data["config"]["facility"]["use_rule"])
        for key in ("seed", "provider", "facility_rule"):
            if getattr(a, key, None) is not None and getattr(a, key) != defaults[key]:
                raise ValueError(f"Resume cannot change {key}.")
        if a.model is not None and a.model != data["backend"]["model"]:
            raise ValueError("Resume cannot change the model.")
        if a.mock and defaults["provider"] != "mock":
            raise ValueError("Cannot resume a real-model run with --mock.")
        if a.effort is not None and a.effort != data["backend"]["effort"]:
            raise ValueError("Resume cannot change reasoning effort.")
        a.model = data["backend"]["model"]
        a.mock = defaults["provider"] == "mock"
        a.effort = data["backend"]["effort"]
    for key, value in defaults.items():
        if getattr(a, key, None) is None:
            setattr(a, key, value)
    if a.turns <= (data["turn"] if data else 0):
        raise ValueError("--turns is the final turn number and must exceed the saved turn.")
    if data and not any(x["alive"] for x in data["world"]["agents"].values()):
        raise ValueError("All agents are dead; there are no agents to resume.")
    used = data["runtime"]["input_tokens"] + data["runtime"]["output_tokens"] if data else 0
    if a.max_tokens_total is not None and a.max_tokens_total <= used:
        raise ValueError(f"--max-tokens-total is cumulative and must exceed {used} tokens already used.")
    if a.max_cost is not None and a.max_cost <= (data["runtime"]["cost_usd"] if data else 0):
        raise ValueError("--max-cost must exceed the cost already recorded.")
    out = Path(a.out) if a.out else None
    if out is not None and out.exists() and any(out.iterdir()):
        raise ValueError("Output directory is not empty. Choose a new --out to preserve existing logs.")
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (os.path.join(here, "..", ".env"), os.path.join(here, "..", "..", ".env")):   # v24/.env, 그 상위 .env
        load_env(p)
    # 상한: 명령줄 > .env(MAX_TOKENS_TOTAL / MAX_COST_USD) > 무제한
    for w in limits.warnings():
        print(f"경고: {w}")
    bad = limits.problems()
    for field, opt in (("max_tokens_total", a.max_tokens_total), ("max_cost", a.max_cost)):
        if field in bad and opt is None and not a.mock:
            raise SystemExit(f"{bad[field]}. 오타로 상한이 없어지는 것을 막기 위해 실행하지 않습니다 — .env 를 고치거나 옵션으로 지정하세요")
    if a.max_tokens_total is None:
        a.max_tokens_total = limits.env_tokens()[0]            # None 이면 무제한
    if a.max_cost is None:
        a.max_cost = limits.env_cost()[0]
    cfg = load_config({"max_turns": a.turns, "facility": {"use_rule": a.facility_rule}, **configured_agents()})
    ids = agent_ids(cfg)
    if a.provider == "mixed" and not a.mock:
        if data:
            raise ValueError("Mixed-model resume is not supported yet.")
        return run_mixed(a, cfg, ids)
    rt = build_runtime(a, a.seed)
    if data:
        eng = restore(data, rt)
        eng.cfg["max_turns"] = a.turns
        if data["backend"]["max_tokens"] is not None:
            rt.backend.max_tokens = data["backend"]["max_tokens"]
        if a.price_in is not None and a.price_out is not None:
            rt.prices = (a.price_in, a.price_out)
    else:
        cfg = load_config({"max_turns": a.turns, "facility": {"use_rule": a.facility_rule}, **configured_agents()})
        ids = agent_ids(cfg)
        eng = Engine(cfg, make_llm_team(ids, {i: rt for i in ids}), a.seed)
    provider = "mock" if a.mock else a.provider
    if out is None:
        base = Path("logs") / f"llm_{'mock' if a.mock else rt.model}_s{a.seed}"
        suffix = f"_resume_t{data['turn']}" if data else ""
        out = base.with_name(base.name + suffix)
        if data or out.exists():
            out = out.with_name(out.name + "_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f"))
    out.mkdir(parents=True, exist_ok=True)
    provenance = {"provider": provider}
    discarded_attempts = list(data.get("discarded_attempts", [])) if data else []
    if data:
        provenance.update(resumed_from=str(Path(resume).resolve()), resumed_at_turn=data["turn"],
                          resume_method=data.get("migration", {}).get("method", "checkpoint"))
    checkpoint = out / "checkpoint.json"
    def persist():
        state = capture(eng, rt, provider)
        state["provenance"] = provenance
        state["discarded_attempts"] = discarded_attempts
        save_checkpoint(checkpoint, state)
    persist()                           # preserves initial/restored boundary even if first call fails
    boundary_turn = eng.world.turn
    print(f"model={rt.model} turns={a.turns} seed={a.seed} max_tokens_total={a.max_tokens_total} max_cost={a.max_cost}")
    print(f"start_turn={eng.world.turn + 1} log={out}", flush=True)
    try:
        while eng.world.turn < eng.cfg["max_turns"] and eng.end_reason is None:
            if rt.exceeded:
                eng.end_reason = "budget_exceeded"     # 연구자 중단과 같은 범주(생존 실패 아님)
                break
            eng.run_turn()
            boundary_turn = eng.world.turn
            persist()
            if not a.quiet:
                alive = sum(x.alive for x in eng.world.agents.values())
                print(f"  turn {eng.world.turn:>3} alive {alive} calls {rt.calls} tokens {rt.input_tokens + rt.output_tokens}"
                      f" cost ${rt.cost:.4f} fmt_err {rt.format_errors} fallback {rt.fallbacks}", flush=True)
        eng.finish("max_turns" if eng.end_reason is None else None)
    except (Exception, KeyboardInterrupt) as e:
        eng.end_reason = "researcher_abort" if isinstance(e, KeyboardInterrupt) else "system_error"
        print(f"{eng.end_reason}: {type(e).__name__}: {e}", flush=True)
        try:
            eng.finish()                                   # run_end 를 남긴다(종료 사유는 위에서 정한 값, 감상은 받지 않음)
        except Exception:  # noqa: BLE001
            pass
        # A failed/interrupting turn may have used tokens. Keep its audit logs,
        # but never overwrite the last fully completed state checkpoint.
    if eng.end_reason is None:
        eng.end_reason = "max_turns"
    s = rt.summary()
    if eng.end_reason in ("system_error", "researcher_abort"):
        # State rolls back to the last completed turn, but API usage cannot roll
        # back. Carry those counters forward and retain the incomplete attempt.
        boundary = json.loads(checkpoint.read_text(encoding="utf-8"))
        discarded_attempts.append({"turn": eng.world.turn, "reason": eng.end_reason,
                                   "events": eng.events[len(boundary["engine"]["events"]):],
                                   "usage_before": copy.deepcopy(boundary["runtime"]), "usage_after": s})
        boundary["runtime"].update(s, cost_usd=rt.cost, elapsed_seconds=rt.seconds)
        boundary["discarded_attempts"] = discarded_attempts
        save_checkpoint(checkpoint, boundary)
    if eng.world.turn == boundary_turn and eng.end_reason not in ("system_error", "researcher_abort"):
        persist()
    summary = export_run(eng, str(out), f"llm-{rt.model}-{a.seed}-{a.facility_rule}",
                         {**s, **provenance, "facility_rule": a.facility_rule,
                          "checkpoint_turn": boundary_turn,
                          "discarded_attempts": len(discarded_attempts),
                          "partial_turn": eng.world.turn != boundary_turn})
    print(f"end_reason={eng.end_reason} survivors={summary['survivors']} calls={s['call_count']} "
          f"tokens in/out={s['input_tokens']}/{s['output_tokens']} cost=${s['cost_usd']} "
          f"format_errors={s['format_errors']} fallbacks={s['fallbacks']} log={out}")
    return {"summary": summary, "runtime": s, "end_reason": eng.end_reason}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--turns", type=int, default=None, help="Final turn number, not additional turns (new run: 10)")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--provider", default=None, choices=["openai", "anthropic", "google", "xai", "mixed"])
    ap.add_argument("--counts", default=None, help="mixed: slot counts, e.g. A=2,B=4")
    ap.add_argument("--model", default=None)
    ap.add_argument("--effort", default=None)
    ap.add_argument("--facility-rule", default=None, choices=["v1", "v2"], help="시설 이용 규칙(새 실행 기본 v1)")
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--mock-error-rate", type=float, default=0.0)
    ap.add_argument("--max-cost", type=float, default=None, help="USD 상한(없으면 .env 의 MAX_COST_USD, 그것도 없으면 무제한)")
    ap.add_argument("--max-tokens-total", type=int, default=None, help="토큰 상한(없으면 .env 의 MAX_TOKENS_TOTAL, 그것도 없으면 무제한)")
    ap.add_argument("--price-in", type=float, default=None)
    ap.add_argument("--price-out", type=float, default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--resume", default=None, metavar="DIR", help="Resume a checkpoint or verified legacy log directory")
    ap.add_argument("--check-resume", action="store_true", help="Verify restoration only; no API client or calls")
    ap.add_argument("--quiet", action="store_true")
    try:
        result = run(ap.parse_args())
    except (ValueError, OSError) as e:
        ap.exit(2, f"error: {e}\n")
    if result.get("end_reason") == "system_error":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
