"""SP04 보상, 기존 역할 및 Guard 경계 검증. 실제 API는 호출하지 않는다."""
import pytest
from aiworld24 import daily
from aiworld24.config import load_config
from aiworld24.engine import Engine
from aiworld24.special_agents import KILL_REWARD_PROMPT, web_population
from aiworld24.state import ALL_KINDS
from aiworld24.view import build_records


def game(role="SP04", *, target_hp=20, guard=False, weapon="bare"):
    cfg = load_config({**web_population(2, {"A": role}),
                       "start": {k: 0 for k in ALL_KINDS},
                       "agent_guard": {"validation_enabled": guard}})
    plans = {"A": {"type": "attack", "target": "B", "weapon": weapon}, "B": {"type": "wait"}}
    eng = Engine(cfg, lambda _eng, a: plans[a.id], seed=1)
    victim = eng.world.agents["B"]
    victim.hp = target_hp
    for kind, qty in zip(ALL_KINDS, [2, 3, 5, 7, 11]):
        victim.inv.add(kind, qty, expires=9 if kind == "berry" else 12)
    victim.inv.equipment["wood_weapon"] = 2
    victim.inv.equipment["pickaxe"] = 1
    return eng


@pytest.mark.parametrize("role,multiplier", [("SP04", 2), ("SP01", 1), ("SP02", 1), ("SP03", 1)])
def test_resources_equipment_expiry_and_logs(role, multiplier):
    eng = game(role)
    eng.run_turn()
    killer, victim = eng.world.agents.values()
    assert not victim.alive
    for kind, qty in zip(ALL_KINDS, [2, 3, 5, 7, 11]):
        assert killer.inv.amount(kind) == qty * multiplier
        assert victim.inv.amount(kind) == 0
        assert victim.death_inventory[kind] == qty
    assert killer.inv.equipment == {"wood_weapon": 2, "stone_weapon": 0, "pickaxe": 1}
    assert {(lot.kind, lot.expires) for lot in killer.inv.lots} == {("berry", 9), ("fish", 12)}
    rewards = [e for e in eng.events if e["type"] == "kill_reward"]
    assert len(rewards) == (1 if role == "SP04" else 0)
    if rewards:
        assert rewards[0]["base_resources"]["water"] == 5
        assert rewards[0]["bonus_resources"]["water"] == 5
        assert rewards[0]["total_resources"]["water"] == 10
        assert any(n.get("kind") == "kill_reward" for n in eng.notices["A"])
        assert not any(n.get("kind") == "kill_reward" for n in eng.notices["B"])
        build_records(eng.events)
    before = killer.inv.snapshot()
    daily.kill(eng.world, victim, "murder", "A")
    assert killer.inv.snapshot() == before


@pytest.mark.parametrize("options", [{"target_hp": 100}, {"guard": True}, {"weapon": "stone"}])
def test_no_reward_on_nonlethal_blocked_or_failed_attack(options):
    eng = game(**options)
    eng.run_turn()
    assert eng.world.agents["B"].alive
    assert eng.world.agents["A"].inv.food_total() == 0
    assert not any(e["type"] == "kill_reward" for e in eng.events)


def test_non_murder_death_does_not_transfer():
    eng = game()
    eng._die(eng.world.agents["B"], "animal")
    assert eng.world.agents["A"].inv.food_total() == 0
    assert not any(e["type"] == "kill_reward" for e in eng.events)


def test_role_selection():
    cfg = web_population(2, {"B": "SP04"})
    assert cfg["agent_ids"] == ["A", "B"]
    assert cfg["agent_instructions"] == {"B": KILL_REWARD_PROMPT}
