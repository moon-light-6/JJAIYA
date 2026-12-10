"""JSON turn-boundary checkpoints and verified, API-free migration of old LLM logs.

Legacy migration re-executes recorded responses rather than inventing food ages,
memories or RNG state. A mismatch fails closed before a live backend is created.
"""
from __future__ import annotations

import copy
import json
import os
from dataclasses import asdict
from pathlib import Path

from . import llm_prompt as P
from .engine import Engine
from .llm import Runtime, make_llm_team
from .llm_backends import Result
from .state import Agent, Facility, Inventory, Lot, ResourcePool, Warehouse

VERSION = 1
COUNTERS = {"call_count": "calls", "input_tokens": "input_tokens", "output_tokens": "output_tokens",
            "reasoning_tokens": "reasoning_tokens", "cached_tokens": "cached_tokens", "cost_usd": "cost",
            "elapsed_seconds": "seconds", "format_errors": "format_errors", "refusals": "refusals", "fallbacks": "fallbacks",
            "system_retries": "system_retries", "by_tag": "by_tag"}


def _tuples(value):
    return tuple(_tuples(v) for v in value) if isinstance(value, list) else value


def _inventory(inv):
    return {"plain": dict(inv.plain), "lots": [asdict(lot) for lot in inv.lots],
            "equipment": dict(inv.equipment)}


def _load_inventory(data, warehouse=False):
    inv = Warehouse() if warehouse else Inventory()
    inv.plain = dict(data["plain"])
    inv.lots = [Lot(**lot) for lot in data["lots"]]
    inv.equipment = dict(data["equipment"])
    return inv


def capture(eng, rt, provider: str) -> dict:
    """Call only before turn 1 or immediately after a complete run_turn()."""
    w = eng.world
    backend = {"provider": provider, "model": rt.model,
               "max_tokens": getattr(rt.backend, "max_tokens", None),
               "effort": getattr(rt.backend, "reasoning_effort", getattr(rt.backend, "effort", None))}
    if provider == "mock":
        backend["mock_state"] = {k: copy.deepcopy(v) for k, v in vars(rt.backend).items()
                                 if k not in ("rng", "prompts")}
        backend["rng_state"] = rt.backend.rng.getstate()
    policies = {}
    for aid, policy in eng.planner.bots.items():
        mem = policy.mem
        policies[aid] = {"memory": {"entries": copy.deepcopy(mem.entries), "pinned": list(mem.pinned),
                                    "knowledge": copy.deepcopy(mem.knowledge), "past": copy.deepcopy(mem.past),
                                    "keep_days": mem.keep_days, "per_day": mem.per_day,
                                    "line_chars": mem.line_chars, "pin_max": mem.pin_max},
                         "obs": copy.deepcopy(policy._obs)}
    return {"checkpoint_version": VERSION, "prompt_version": P.PROMPT_VERSION,
            "config": copy.deepcopy(eng.cfg), "turn": w.turn, "seed": eng.rng.seed,
            "backend": backend, "runtime": {**rt.summary(), "cost_usd": rt.cost,
                                              "elapsed_seconds": rt.seconds, "prices": rt.prices},
            "world": {"agents": {aid: {**{k: v for k, v in vars(a).items() if k != "inv"},
                                          "inv": _inventory(a.inv)} for aid, a in w.agents.items()},
                      "pools": {k: asdict(v) for k, v in w.pools.items()},
                      "warehouse": _inventory(w.warehouse),
                      "facilities": {k: asdict(v) for k, v in w.facilities.items()},
                      "facility_ban": dict(w.facility_ban), "removed_facilities": copy.deepcopy(w.removed_facilities)},
            "engine": {k: copy.deepcopy(getattr(eng, k)) for k in
                       ("events", "notices", "cursor", "views", "public", "prompts", "system_prompt")},
            "rng_state": eng.rng._r.getstate(), "rng_log": copy.deepcopy(eng.rng.log),
            "policies": policies, "end_reason": eng.end_reason}


def save(path, data):
    """Atomic replacement leaves the last complete turn intact if writing fails."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    temporary.replace(path)


def restore(data, rt):
    if data.get("checkpoint_version") != VERSION or data.get("prompt_version") != P.PROMPT_VERSION:
        raise ValueError("Checkpoint/prompt version mismatch; cannot resume safely.")
    if rt.model != data["backend"]["model"]:
        raise ValueError("Resume must use the original model.")
    cfg = copy.deepcopy(data["config"])
    ids = list(data["world"]["agents"])
    eng = Engine(cfg, make_llm_team(ids, {aid: rt for aid in ids}), data["seed"])
    w, source = eng.world, data["world"]
    w.turn = data["turn"]
    w.agents = {aid: Agent(**{k: v for k, v in a.items() if k != "inv"}, inv=_load_inventory(a["inv"]))
                for aid, a in source["agents"].items()}
    w.pools = {k: ResourcePool(**v) for k, v in source["pools"].items()}
    w.warehouse = _load_inventory(source["warehouse"], warehouse=True)
    w.facilities = {k: Facility(**v) for k, v in source["facilities"].items()}
    w.facility_ban = dict(source["facility_ban"])
    w.removed_facilities = copy.deepcopy(source["removed_facilities"])
    for key, value in data["engine"].items():
        setattr(eng, key, copy.deepcopy(value))
    eng.events = [e for e in eng.events if e["type"] != "run_end"]
    eng.rng._r.setstate(_tuples(data["rng_state"]))
    eng.rng.log = copy.deepcopy(data["rng_log"])
    eng.rng.turn = w.turn
    for aid, state in data["policies"].items():
        policy = eng.planner.bots[aid]
        for key, value in state["memory"].items():
            setattr(policy.mem, key, copy.deepcopy(value))
        policy._obs = copy.deepcopy(state["obs"])
    for key, attr in COUNTERS.items():
        setattr(rt, attr, copy.deepcopy(data["runtime"].get(key, 0) if key == "refusals" else data["runtime"][key]))
    rt.prices = data["runtime"].get("prices")
    if data["backend"]["provider"] == "mock":
        for key, value in data["backend"]["mock_state"].items():
            setattr(rt.backend, key, copy.deepcopy(value))
        rt.backend.rng.setstate(_tuples(data["backend"]["rng_state"]))
    return eng


class RecordedBackend:
    """Local response tape: never imports/creates a network client."""
    def __init__(self, model, calls):
        self.model, self.calls, self.pos = model, calls, 0

    def complete(self, system, user, schema):
        if self.pos >= len(self.calls):
            raise ValueError("Legacy log is missing LLM responses.")
        row = self.calls[self.pos]
        self.pos += 1
        return Result(row["response"], row["input_tokens"], row["output_tokens"], row["stop"],
                      row.get("request_id"), row.get("reasoning_tokens", 0), row.get("cached_tokens", 0))


def _rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _canonical(value):
    return json.loads(json.dumps(value, ensure_ascii=False))


def load_legacy(directory):
    directory = Path(directory)
    meta = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
    if meta.get("agent_models"):
        raise ValueError("Mixed-model resume is not supported yet.")
    if meta.get("prompt_version") != P.PROMPT_VERSION:
        raise ValueError("Legacy prompt version mismatch.")
    events = _rows(directory / "truth.jsonl")
    turns = [e["turn"] for e in events if e["type"] == "turn_state"]
    if not turns or max(e["turn"] for e in events if e["type"] != "run_end") != turns[-1]:
        raise ValueError("Legacy log does not end at a complete turn boundary.")
    calls = [e for e in events if e["type"] == "llm_call"]
    # Legacy response fields were clipped at 3000 characters. Do not guess the missing text.
    for row in calls:
        if row["stop"] == "end":
            try:
                json.loads(row["response"])
            except ValueError as exc:
                raise ValueError("Legacy response is truncated/invalid; exact migration is unavailable.") from exc
    model = meta["model_name"]
    provider = meta.get("provider") or ("openai" if model.startswith("gpt-") else
                                        "anthropic" if model.startswith("claude-") else None)
    if provider is None:
        raise ValueError("Legacy migration requires a real-model log; mock RNG state is unavailable.")
    backend = RecordedBackend(model, calls)
    rt = Runtime(backend, sleep=lambda _: None)
    cfg = copy.deepcopy(meta["config"])
    ids = list(meta["agents"])
    eng = Engine(cfg, make_llm_team(ids, {aid: rt for aid in ids}), meta["engine_seed"])
    for _ in range(turns[-1]):
        eng.run_turn()
    if any(row["tag"].startswith("reflect") for row in calls):
        # Newer upstream runs include observer-only reflections after the last
        # turn. Replay them too, stopping exactly at the recorded usage total.
        rt.max_total_tokens = meta["input_tokens"] + meta["output_tokens"]
        eng.finish(meta["end_reason"])
    # Verify the entire event sequence, ignoring only call timing and estimated price.
    def comparable(rows):
        result = []
        for e in rows:
            if e["type"] == "run_end":
                continue
            row = dict(e)
            if row["type"] == "llm_call":
                row.pop("seconds", None)
                row.pop("cost_usd", None)
            result.append(row)
        return _canonical(result)
    checks = (backend.pos == len(calls), comparable(eng.events) == comparable(events),
              _canonical(eng.rng.log) == _rows(directory / "rng.jsonl"),
              eng.views == _rows(directory / "views.jsonl"),
              [{"agent": aid, **n} for aid, notes in eng.notices.items() for n in notes]
              == _rows(directory / "notices.jsonl"))
    if not all(checks):
        raise ValueError(f"Legacy replay verification failed (calls/events/RNG/views/notices): {checks}")
    eng.events = copy.deepcopy(events)
    for key, attr in COUNTERS.items():
        setattr(rt, attr, copy.deepcopy(meta.get(key, 0) if key == "refusals" else meta[key]))
    eng.end_reason = meta["end_reason"]
    data = capture(eng, rt, provider)
    data["migration"] = {"method": "verified_response_replay", "source": str(directory.resolve())}
    return data


def load_legacy_mixed(directory):
    """Verify and rebuild the last complete turn of a legacy mixed-model run, offline."""
    from . import composition as comp
    directory = Path(directory)
    meta = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
    assignment = meta.get("agent_models")
    if not isinstance(assignment, dict) or not assignment:
        raise ValueError("This is not a mixed-model run.")
    if meta.get("prompt_version") != P.PROMPT_VERSION:
        raise ValueError("Legacy prompt version mismatch.")
    all_events = _rows(directory / "truth.jsonl")
    completed = [e.get("turn", 0) for e in all_events if e.get("type") == "turn_state"]
    if not completed:
        raise ValueError("No completed turn is available to resume.")
    boundary = max(completed)
    events = [e for e in all_events if e.get("type") != "run_end" and e.get("turn", 0) <= boundary]
    calls = [e for e in events if e.get("type") == "llm_call"]
    tapes = {}
    for event in calls:                         # preserve each model's original interleaved call order
        a = assignment.get(event.get("agent"))
        if a is None: raise ValueError("Recorded mixed call has no agent model assignment.")
        tapes.setdefault((a["provider"], a["model"]), []).append(event)
    class Tape:
        def __init__(self, model, rows): self.model, self.rows, self.pos = model, rows, 0
        def complete(self, system, user, schema):
            if self.pos >= len(self.rows): raise ValueError("Missing recorded response during mixed replay.")
            row = self.rows[self.pos]; self.pos += 1
            return Result(row["response"], row["input_tokens"], row["output_tokens"], row["stop"],
                          row.get("request_id"), row.get("reasoning_tokens", 0), row.get("cached_tokens", 0))
    tape_backends = {key: Tape(key[1], rows) for key, rows in tapes.items()}
    policy, rts, by_model = comp.build_team(assignment, backend_factory=lambda provider, model: tape_backends[(provider, model)])
    cfg = copy.deepcopy(meta["config"]); ids = list(meta["agents"])
    eng = Engine(cfg, policy, meta["engine_seed"])
    for _ in range(boundary): eng.run_turn()
    def comparable(rows):
        out = []
        for e in rows:
            row = dict(e)
            if row.get("type") == "llm_call": row.pop("seconds", None); row.pop("cost_usd", None)
            out.append(row)
        return _canonical(out)
    checks = (comparable(eng.events) == comparable(events),
              _canonical(eng.rng.log) == _canonical([e for e in _rows(directory / "rng.jsonl") if e.get("turn", 0) <= boundary]),
              _canonical(eng.views) == _canonical([e for e in _rows(directory / "views.jsonl") if e.get("turn", 0) <= boundary]),
              _canonical([{"agent": aid, **n} for aid, notes in eng.notices.items() for n in notes]) ==
              _canonical([e for e in _rows(directory / "notices.jsonl") if e.get("turn", 0) <= boundary]),
              all(tape_backends[k].pos == len(tapes[k]) for k in tapes))
    if not all(checks): raise ValueError(f"Mixed legacy replay verification failed (events/RNG/views/notices/calls): {checks}")
    # Preserve recorded cumulative billing, including successful calls made during the discarded partial turn.
    per = meta.get("per_model", [])
    snapshots = []
    for rt in rts:
        agents = by_model.get(rt.model, [])
        item = next((x for x in per if x.get("model_name") == rt.model and set(x.get("agents", [])) == set(agents)), None)
        if item:
            for key, attr in COUNTERS.items():
                if key in item: setattr(rt, attr, copy.deepcopy(item[key]))
            rt.cost = item.get("cost_usd", rt.cost); rt.seconds = item.get("elapsed_seconds", rt.seconds)
        snapshots.append({**rt.summary(), "cost_usd": rt.cost, "elapsed_seconds": rt.seconds, "prices": rt.prices})
    data = capture(eng, rts[0], "mixed")
    data["mixed_assignment"] = assignment
    data["mixed_runtime_keys"] = list(tapes)
    data["mixed_runtimes"] = snapshots
    data["migration"] = {"method": "verified_mixed_response_replay", "source": str(directory.resolve()), "discarded_partial_turn": boundary + 1}
    return data


def load(directory):
    directory = Path(directory)
    path = directory / "checkpoint.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
    else:
        try:
            data = load_legacy_mixed(directory)
        except ValueError as e:
            if "not a mixed-model run" not in str(e): raise
            data = load_legacy(directory)
    if data.get("checkpoint_version") != VERSION or data.get("prompt_version") != P.PROMPT_VERSION:
        raise ValueError("Checkpoint/prompt version mismatch.")
    return data
