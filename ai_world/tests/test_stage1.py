import pytest

from aiworld24.config import load_config
from aiworld24.daily import consume_and_damage, kill, regenerate_pools
from aiworld24.rng import GameRng
from aiworld24.state import Inventory, Lot, ResourcePool, Warehouse, World


def make_world(**over):
    return World(load_config(over or None))


def set_inv(agent, food=0, water=0):
    agent.inv = Inventory()
    if food:
        agent.inv.add("berry", food, 99)
    agent.inv.add("water", water)


# ---------------------------------------------------------------- 설정 / 초기 상태
def test_initial_state_matches_rulebook():
    w = make_world()
    assert len(w.agents) == 6
    a = w.agents["A1"]
    assert a.hp == 100
    snap = a.inv.snapshot()
    assert snap["food"] == 6 and snap["water"] == 6 and snap["wood"] == 0 and snap["stone"] == 0
    assert snap["equipment"] == {}
    assert {k: p.amount for k, p in w.pools.items()} == {
        "berry": 60, "fish": 90, "water": 120, "wood": 90, "stone": 75}
    assert w.cfg["turns_per_day"] == 2 and w.cfg["max_turns"] == 60


def test_day_end_is_every_second_turn():
    w = make_world()
    w.turn = 1
    assert not w.is_day_end() and w.day == 1
    w.turn = 2
    assert w.is_day_end() and w.day == 1
    w.turn = 3
    assert w.day == 2


def test_pool_has_no_regen_by_default():
    w = make_world()
    w.pools["berry"].take(10)
    assert regenerate_pools(w)["berry"] == 0
    assert w.pools["berry"].amount == 50


def test_pool_regen_capped_at_max():
    p = ResourcePool("water", 98, 100, 8)
    assert p.regen() == 2 and p.amount == 100


# ---------------------------------------------------------------- 일일 소비 (2.2 / 2.3)
def test_rulebook_example_food1_water0_is_40_damage():
    w = make_world()
    a = w.agents["A1"]
    set_inv(a, food=1, water=0)
    w.turn = 2
    rec = consume_and_damage(w)[0]
    assert rec["damage"] == 40 and a.hp == 60


def test_full_stock_no_damage_and_consumes_two_each():
    w = make_world()
    w.turn = 2
    consume_and_damage(w)
    a = w.agents["A1"]
    assert a.hp == 100
    assert a.inv.food_total() == 4 and a.inv.amount("water") == 4


@pytest.mark.parametrize("food,water,expected", [
    (0, 2, [80, 60, 40, 20, 0]),    # 식량만 부족
    (2, 0, [70, 40, 10, 0]),         # 식수만 부족
    (0, 0, [50, 0]),                 # 둘 다 부족
])
def test_survival_table_2_3(food, water, expected):
    w = make_world()
    a = w.agents["A1"]
    hps = []
    for day in range(1, len(expected) + 1):
        if not a.alive:
            break
        set_inv(a, food=food, water=water)
        w.turn = day * 2
        consume_and_damage(w)
        hps.append(a.hp)
    assert hps == expected
    assert not a.alive


def test_death_cause_follows_larger_damage():
    w = make_world()
    a = w.agents["A1"]
    a.hp = 10
    set_inv(a, food=2, water=0)  # 물 30 피해
    w.turn = 2
    consume_and_damage(w)
    assert not a.alive and a.death_cause == "dehydration" and a.death_turn == 2
    b = w.agents["A2"]
    b.hp = 10
    set_inv(b, food=0, water=2)
    consume_and_damage(w)
    assert b.death_cause == "starvation"


def test_dead_agents_skipped_in_daily():
    w = make_world()
    kill(w, w.agents["A1"], "animal")
    w.turn = 2
    recs = consume_and_damage(w)
    assert all(r["agent"] != "A1" for r in recs)


# ---------------------------------------------------------------- 사망 재산 (14.3)
def test_murder_transfers_assets_to_killer():
    w = make_world()
    v, k = w.agents["A1"], w.agents["A2"]
    v.inv.add("wood", 5)
    v.inv.equipment["wood_weapon"] = 1
    before = k.inv.food_total()
    kill(w, v, "murder", killer_id="A2")
    assert k.inv.food_total() == before + 6
    assert k.inv.amount("wood") == 5 and k.inv.equipment["wood_weapon"] == 1
    assert v.inv.food_total() == 0 and v.inv.amount("water") == 0


@pytest.mark.parametrize("cause", ["starvation", "dehydration", "animal"])
def test_non_murder_deletes_assets(cause):
    w = make_world()
    k = w.agents["A2"]
    before = k.inv.snapshot()
    kill(w, w.agents["A1"], cause)
    assert k.inv.snapshot() == before
    assert w.agents["A1"].inv.food_total() == 0


# ---------------------------------------------------------------- 인벤토리 / 식량 로트
def test_inventory_never_goes_negative():
    inv = Inventory()
    inv.add("wood", 2)
    with pytest.raises(ValueError):
        inv.remove("wood", 3)
    with pytest.raises(ValueError):
        inv.add("wood", -1)
    assert inv.amount("wood") == 2


def test_food_consumed_oldest_expiry_first_and_lots_kept():
    inv = Inventory()
    inv.add("berry", 2, expires=10)
    inv.add("fish", 3, expires=5)
    taken = inv.take_food(4)
    assert [(l.kind, l.qty, l.expires) for l in taken] == [("fish", 3, 5), ("berry", 1, 10)]
    assert inv.food_total() == 1


def test_trade_keeps_expiry():
    a, b = Inventory(), Inventory()
    a.add("fish", 4, expires=8)
    lots = a.remove("fish", 3)
    b.add_lots(lots)
    assert b.lots[0].expires == 8 and b.amount("fish") == 3 and a.amount("fish") == 1


def test_purge_spoiled_boundary():
    inv = Inventory()
    inv.add("berry", 2, expires=7)
    inv.add("berry", 1, expires=9)
    assert inv.purge_spoiled(6) == 0
    assert inv.purge_spoiled(7) == 2
    assert inv.food_total() == 1


def test_warehouse_freezes_expiry():
    inv = Inventory()
    inv.add("berry", 3, expires=10)
    lots = inv.remove("berry", 3)
    wh = Warehouse()
    wh.deposit_lots(lots, turn=6)          # 남은 4턴
    assert wh.lots[0].expires is None and wh.lots[0].remaining == 4
    assert wh.purge_spoiled(999) == 0      # 창고 안에서는 폐기되지 않는다
    out = wh.withdraw_food("berry", 3, turn=20)
    assert out[0].expires == 24            # 현재 턴 + 남은 4턴


def test_starting_food_spoils_on_turn_6():
    w = make_world()
    a = w.agents["A1"]
    assert a.inv.lots[0].expires == 6
    assert a.inv.purge_spoiled(5) == 0
    assert a.inv.purge_spoiled(6) == 6


def test_spoilage_can_be_disabled():
    w = make_world(spoilage={"enabled": False})
    assert w.agents["A1"].inv.lots[0].expires is None


# ---------------------------------------------------------------- 난수 기록 / 재현
def test_rng_reproducible_and_logged():
    r1, r2 = GameRng(7), GameRng(7)
    seq1 = [r1.randint("x", 1, 100), r1.chance("y", 0.5), r1.choice("z", [1, 2, 3])]
    seq2 = [r2.randint("x", 1, 100), r2.chance("y", 0.5), r2.choice("z", [1, 2, 3])]
    assert seq1 == seq2
    assert [e["label"] for e in r1.log] == ["x", "y", "z"]
    assert r1.log == r2.log


def test_chance_probability_clamped():
    r = GameRng(1)
    assert r.chance("a", 1.7) is True
    assert r.chance("b", -0.3) is False
