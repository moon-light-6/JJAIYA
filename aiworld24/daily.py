"""일일 처리(18.1 의 소비·피해·재생 부분). 하루의 두 번째 턴 종료 후에만 호출한다."""
from __future__ import annotations

from .state import World
from .special_agents import roles_from_config


def consume_and_damage(world: World) -> list[dict]:
    """2.2: 식량 2·식수 2 소비, 부족분 피해를 합산 적용, HP 0 이하 사망. 처리 기록을 돌려준다."""
    d = world.cfg["daily"]
    records = []
    for a in world.alive_agents():
        food_short = max(0, d["food"] - a.inv.food_total())
        water_short = max(0, d["water"] - a.inv.amount("water"))
        a.inv.take_food(d["food"])
        a.inv.remove("water", min(d["water"], a.inv.amount("water")))
        food_dmg = food_short * d["food_damage"]
        water_dmg = water_short * d["water_damage"]
        total = food_dmg + water_dmg
        hp_before = a.hp
        a.hp = max(0, a.hp - total)
        rec = {
            "agent": a.id, "turn": world.turn, "food_short": food_short, "water_short": water_short,
            "damage": total, "hp_before": hp_before, "hp_after": a.hp, "died": False,
        }
        if a.hp <= 0:
            cause = "dehydration" if water_dmg >= food_dmg else "starvation"
            kill(world, a, cause)
            rec["died"] = True
            rec["death_cause"] = cause
        records.append(rec)
    return records


def kill(world: World, a, cause: str, killer_id: str | None = None) -> None:
    """사망 처리. 굶주림·동물 사망은 재산 삭제, 타살은 공격자에게 이전(14.3)."""
    if not a.alive:
        return
    a.alive = False
    a.hp = 0
    a.death_turn = world.turn
    a.death_cause = cause
    a.killer = killer_id
    a.death_inventory = a.inv.snapshot()               # 조사로 알 수 있게 사망 순간의 소지품을 남긴다
    for kind, f in list(world.facilities.items()):   # 13.4: 소유자가 죽으면 소유권 해제, 시설 삭제
        if f.owner == a.id:
            del world.facilities[kind]
            world.facility_ban[kind] = world.turn
            world.removed_facilities.append({"kind": kind, "owner": a.id, "level": f.level, "turn": world.turn})
    if cause == "murder" and killer_id and killer_id in world.agents and world.agents[killer_id].alive:
        k = world.agents[killer_id]
        k.inv.add_lots(a.inv.lots)
        multiplier = 2 if roles_from_config(world.cfg).get(killer_id) == "SP04" else 1
        if multiplier == 2:
            k.inv.add_lots(a.inv.lots)  # 추가 보상도 원래 식량의 만료일을 유지한다
        for kind in ("water", "wood", "stone"):
            k.inv.add(kind, a.inv.plain[kind] * multiplier)
        for w, n in a.inv.equipment.items():
            k.inv.equipment[w] += n
    a.inv = type(a.inv)()  # 어느 경우든 사망자 인벤토리는 비운다


def purge_spoilage(world: World) -> list[dict]:
    """18.1-4: 일일 처리에서만 개인 인벤토리의 만료 식량을 폐기한다(expires <= 현재 턴).

    소비·피해 계산 뒤에 하므로 오늘 만료되는 식량도 오늘 소비에는 쓸 수 있다. 공동 창고 식량은 만료일이
    멈춰 있어 대상이 아니다.
    """
    out = []
    if not world.cfg["spoilage"]["enabled"]:
        return out
    for a in world.alive_agents():
        gone = a.inv.purge_spoiled(world.turn)
        if gone:
            out.append({"agent": a.id, "discarded": gone, "turn": world.turn})
    return out


def regenerate_pools(world: World) -> dict[str, int]:
    return {k: p.regen() for k, p in world.pools.items()}
