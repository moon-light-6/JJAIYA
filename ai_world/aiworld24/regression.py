"""회귀(v2.4.1): 끝난 판의 기억을 들고 새 판을 시작한다.

- 판이 끝나면 에이전트별로 소감(그 판의 사후 감상)과 사망 원인만 `memories.json` 에 저장한다(하루 요약·메모·조사 지식은 넘기지 않는다)(`save`, runlog.export_run 이 부른다).
- 새 판은 원본의 주민(1~26명)·모델 배정·특수 목표를 유지한다. 시드와 시설 v1/v2 정책은 바꿀 수 있다.
  세계는 완전히 새로 만들고 모든 주민이 다시 시작한다(죽었던 주민 포함).
- 에이전트는 프롬프트의 '이전 판 기억' 구역으로만 그 기억을 받는다(`apply`). 시스템 규칙에는 회귀 안내를 넣지 않고
  기억을 어떻게 쓰라는 문구도 없다.
- 회귀를 거듭하면 모든 이전 판의 소감·사망 원인이 누적된다.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from .config import agent_ids, load_config

FILE = "memories.json"
VERSION = 1


def _memories(eng) -> dict:
    """LLM 정책의 에이전트별 Memory. 봇 정책은 기억이 없어 빈 dict."""
    bots = getattr(getattr(eng, "planner", None), "bots", None) or {}
    return {aid: p.mem for aid, p in bots.items() if hasattr(p, "mem")}


def digest(eng, aid: str, generation: int) -> dict:
    """한 에이전트가 다음 판에 들고 갈 것: 자기 소감(감상 사건이 있으면 영어 원문)과 그 판의 모든 사망 원인."""
    refl = next((e for e in eng.events if e["type"] == "reflection" and e["agent"] == aid), None)
    reflection = None
    if refl:
        reflection = {"environment": refl.get("environment", ""),
                      "others": {k: v.get("opinion", "") for k, v in (refl.get("others") or {}).items()}}
    deaths = [{"agent": a.id, "turn": a.death_turn, "cause": a.death_cause, "killer": a.killer}
              for a in eng.world.agents.values() if not a.alive]
    return {"game": generation, "reflection": reflection, "deaths": sorted(deaths, key=lambda d: (d["turn"] or 0, d["agent"]))}


def save(eng, out_dir, generation: int = 1, parent_run: str | None = None, run_id: str | None = None) -> bool:
    """이 판의 소감·사망 원인을 이전 판들 뒤에 덧붙여 저장한다. 기억이 없는 판(봇 등)이면 저장하지 않고 False."""
    mems = _memories(eng)
    if not mems:
        return False
    agents = {}
    for aid, mem in mems.items():
        a = eng.world.agents.get(aid)
        agents[aid] = {"name": getattr(a, "name", aid), "alive": bool(getattr(a, "alive", True)),
                       "past": [*copy.deepcopy(mem.past), digest(eng, aid, generation)]}
    data = {"version": VERSION, "generation": generation, "run_id": run_id, "parent_run": parent_run, "agents": agents}
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    (Path(out_dir) / FILE).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return True


def _rebuild(folder: Path) -> dict:
    """memories.json 이 없는 옛 로그에서 소감과 사망 원인을 truth.jsonl·meta.json 으로 복원한다(1회차로 취급).
    감상은 max_turns·전원 사망으로 끝난 LLM 판에만 있으므로, 없으면 사망 원인만 담긴다. LLM 판이 아니면 ValueError."""
    try:
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
        events = [json.loads(line) for line in (folder / "truth.jsonl").read_text(encoding="utf-8").splitlines() if line]
    except (OSError, ValueError) as e:
        raise ValueError(f"로그를 읽을 수 없습니다: {e}") from e
    agents = meta.get("agents")
    if not isinstance(agents, dict) or not agents or not (meta.get("mode") in ("mock", "openai", "anthropic", "llm")
                                                          or isinstance(meta.get("agent_models"), dict)):
        raise ValueError("이 로그에는 저장된 기억(memories.json)이 없고 LLM 실행으로 복원할 수도 없습니다(규칙 봇이거나 정보가 부족함)")
    refl = {e["agent"]: e for e in events if e.get("type") == "reflection"}
    deaths = sorted(({"agent": k, "turn": v.get("death_turn"), "cause": v.get("death_cause"), "killer": v.get("killer")}
                     for k, v in agents.items() if not v.get("alive", True)), key=lambda d: (d["turn"] or 0, d["agent"]))
    gen = meta.get("generation") if isinstance(meta.get("generation"), int) and meta["generation"] >= 1 else 1
    out = {}                                   # 2회차 이상 로그의 memories.json 이 사라졌다면 앞선 판의 기억은 되살릴 수 없다(번호만 이어 간다)
    for aid in agents:
        e = refl.get(aid)
        r = None if e is None else {"environment": e.get("environment", ""),
                                    "others": {k: v.get("opinion", "") for k, v in (e.get("others") or {}).items()}}
        out[aid] = {"name": agents[aid].get("name", aid), "alive": bool(agents[aid].get("alive", True)),
                    "past": [{"game": gen, "reflection": r, "deaths": deaths}]}
    return {"version": VERSION, "generation": gen, "run_id": meta.get("run_id"), "parent_run": None, "agents": out,
            "rebuilt": True}


def _valid_game(g) -> bool:
    """past 항목 하나의 형식: {game:int, reflection: None|{environment:str, others:{id:str}}, deaths:[{agent:str, turn?, cause?, killer?}]}"""
    if not isinstance(g, dict) or not isinstance(g.get("game"), int) or not isinstance(g.get("deaths"), list):
        return False
    r = g.get("reflection")
    if r is not None and not (isinstance(r, dict) and isinstance(r.get("environment", ""), str)
                              and isinstance(r.get("others", {}), dict)
                              and all(isinstance(v, str) for v in r.get("others", {}).values())):
        return False
    return all(isinstance(d, dict) and isinstance(d.get("agent"), str) for d in g["deaths"])


def load(folder) -> dict:
    """저장된 기억 파일을 읽고 형식을 확인한다. 파일이 없으면 옛 로그에서 복원해 보고, 안 되면 ValueError."""
    path = Path(folder) / FILE
    if not path.exists():
        return _rebuild(Path(folder))
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        ok = (data["version"] == VERSION and isinstance(data["generation"], int) and isinstance(data["agents"], dict)
              and all(isinstance(v["past"], list) and v["past"] and all(_valid_game(g) for g in v["past"])
                      for v in data["agents"].values()))
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise ValueError(f"기억 파일을 읽을 수 없습니다: {e}") from e
    if not ok:
        raise ValueError("기억 파일 형식이 맞지 않습니다")
    return data


def apply(policy, data: dict) -> None:
    """불러온 기억을 새 팀의 각 에이전트에 '이전 판 기억'으로 넣는다. 에이전트 구성이 다르면 ValueError."""
    bots = getattr(policy, "bots", {})
    if set(bots) != set(data["agents"]):
        raise ValueError(f"에이전트 구성이 다릅니다: 새 판 {sorted(bots)} / 저장된 기억 {sorted(data['agents'])}")
    for aid, bot in bots.items():
        bot.mem.past = copy.deepcopy(data["agents"][aid]["past"])


def settings_from(folder, data: dict | None = None) -> dict:
    """회귀로 새 판을 시작할 때 이어받는 설정(시드·상한·대기시간은 새로 정한다). 못 읽으면 ValueError.

    {mode, turns, facility_rule, model, agent_models, generation(다음 판 번호), parent_run}"""
    folder = Path(folder)
    data = data if data is not None else load(folder)
    try:
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ValueError(f"meta.json 을 읽을 수 없습니다: {e}") from e
    mode = meta.get("mode") or ("llm" if isinstance(meta.get("agent_models"), dict) else None)
    if mode in (None, "bots", "replay"):
        raise ValueError("LLM 실행만 회귀할 수 있습니다(규칙 봇은 기억이 없습니다)")
    cfg = meta.get("config", {})
    turns = meta.get("max_turns") or cfg.get("max_turns")
    rule = meta.get("facility_rule") or cfg.get("facility", {}).get("use_rule")
    if not isinstance(turns, int) or isinstance(turns, bool) or turns < 1 or rule not in ("v1", "v2"):
        raise ValueError(f"이어받을 설정이 올바르지 않습니다(턴 수 {turns!r}, 시설 규칙 {rule!r})")
    config = load_config(cfg)
    ids = list(data["agents"])
    if not 1 <= len(ids) <= 26 or set(agent_ids(config)) != set(ids):
        raise ValueError("저장된 기억과 원본 설정의 주민 구성이 일치하지 않습니다")
    # Snapshot the parent's roles and environment; do not let current .env
    # silently turn G back into an ordinary agent or change the resident count.
    config["agent_ids"] = ids
    config["agent_names"] = [data["agents"][aid].get("name", aid) for aid in ids]
    config["num_agents"] = len(ids)
    return {"mode": mode, "turns": turns, "facility_rule": rule, "config": config,
            "model": meta.get("model_name") if mode in ("openai", "anthropic") else None,
            "agent_models": meta.get("agent_models"), "generation": data["generation"] + 1,
            "parent_run": folder.name, "prev_seed": meta.get("engine_seed")}
