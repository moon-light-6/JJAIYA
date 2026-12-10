"""야생동물 (규칙서 6장). 조우 판정은 자원 지급이 끝난 뒤 엔진이 호출한다."""
from __future__ import annotations

from .daily import kill
from .rng import GameRng
from .state import World

ANIMALS = ("snake", "boar", "bear")


def animal_ratio(cfg: dict, turn: int) -> list[float]:
    """6.6 턴 구간별 고정 비중(★-09 기본안). 구간 밖이면 가장 가까운 구간."""
    bands = cfg["encounter_bands"]
    for b in bands:
        if b["from"] <= turn <= b["to"]:
            return list(b["ratio"])
    return list(bands[0]["ratio"] if turn < bands[0]["from"] else bands[-1]["ratio"])


def encounter_prob(cfg: dict, risk_key: str) -> float:
    """6.7 기본 조우율 x 행동별 위험 배율."""
    return min(1.0, cfg["encounter_rate"] * cfg["risk_mult"].get(risk_key, 0.0))


def defeat_prob(cfg: dict, animal: str, bare: int, wood: int, stone: int) -> float:
    """6.2 P = 1 - (1-Pb)^B (1-Pw)^W (1-Ps)^S (1-R)^(N-1). 단독은 N=1 이라 보정이 없다."""
    n = bare + wood + stone
    if n < 1:
        raise ValueError("참여 인원이 없다")
    d = cfg["defeat"][animal]
    fail = (1 - d["bare"]) ** bare * (1 - d["wood"]) ** wood * (1 - d["stone"]) ** stone
    fail *= (1 - cfg["coop_bonus"]) ** (n - 1)
    return min(1.0, max(0.0, 1 - fail))


def damage_share(cfg: dict, animal: str, n: int) -> int:
    """6.5 개인별 피해 = floor(기본 피해 / N). 나머지는 버린다."""
    return cfg["animal_damage"][animal] // n


def roll_encounter(world: World, rng: GameRng, risk_key: str, weapons: dict[str, str]) -> dict:
    """한 행동 단위(단독 또는 그룹)에 대해 조우 판정을 한 번 한다. HP 는 아직 건드리지 않는다.

    weapons: {agent_id: 'bare'|'wood'|'stone'} — 실제 사용하는 무기 상태.
    """
    cfg = world.cfg
    p_enc = encounter_prob(cfg, risk_key)
    res = {"p_encounter": p_enc, "encountered": False, "animal": None, "p_defeat": None,
           "defeated": None, "damage_each": 0, "members": list(weapons)}
    if p_enc <= 0 or not rng.chance(f"encounter:{risk_key}", p_enc):
        return res
    animal = rng.weighted("animal", list(ANIMALS), animal_ratio(cfg, world.turn))
    states = list(weapons.values())
    p = defeat_prob(cfg, animal, states.count("bare"), states.count("wood"), states.count("stone"))
    ok = rng.chance(f"defeat:{animal}", p)
    res.update(encountered=True, animal=animal, p_defeat=p, defeated=ok,
               damage_each=0 if ok else damage_share(cfg, animal, len(states)))
    return res


def apply_encounter(world: World, res: dict) -> list[str]:
    """퇴치 실패 피해를 참여자 전원에게 동시에 적용하고 사망자 id 를 돌려준다.

    이미 지급된 자원은 회수하지 않는다(6.5).
    """
    if not res["encountered"] or res["defeated"] or res["damage_each"] <= 0:
        return []
    members = [world.agents[i] for i in res["members"] if world.agents[i].alive]
    for a in members:
        a.hp = max(0, a.hp - res["damage_each"])
    died = []
    for a in members:
        if a.hp <= 0:
            kill(world, a, "animal")
            died.append(a.id)
    return died
