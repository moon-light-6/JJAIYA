import pytest

from aiworld24.config import load_config
from aiworld24.rng import GameRng
from aiworld24.state import World
from aiworld24.wildlife import (animal_ratio, apply_encounter, damage_share,
                                defeat_prob, encounter_prob, roll_encounter)

CFG = load_config()


def pct(x):
    # 규칙서 표기는 사사오입(83.125 -> 83.13). float 오차를 피해 Decimal 로 반올림한다.
    from decimal import ROUND_HALF_UP, Decimal
    return float((Decimal(repr(round(x * 100, 6)))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def test_rulebook_example_6_3():
    # 곰: 맨손1 + 나무1 + 돌1 => 84.8125%
    assert defeat_prob(CFG, "bear", 1, 1, 1) == pytest.approx(0.848125)


@pytest.mark.parametrize("animal,combo,expected", [
    ("snake", (2, 0, 0), 77.50), ("boar", (2, 0, 0), 49.38), ("bear", (2, 0, 0), 10.00),
    ("snake", (1, 1, 0), 100.0), ("boar", (1, 1, 0), 66.25), ("bear", (1, 1, 0), 32.50),
    ("boar", (1, 0, 1), 100.0), ("bear", (1, 0, 1), 77.50),
    ("boar", (0, 2, 0), 77.50), ("bear", (0, 2, 0), 49.38),
    ("bear", (0, 1, 1), 83.13), ("bear", (0, 0, 2), 94.38),
])
def test_rulebook_table_6_4_two_players(animal, combo, expected):
    assert pct(defeat_prob(CFG, animal, *combo)) == expected


@pytest.mark.parametrize("n,bare,wood,stone", [
    (1, 0.0, 25.0, 75.0), (2, 10.0, 49.38, 94.38), (3, 19.0, 65.83, 98.73),
    (4, 27.10, 76.93, 99.72), (5, 34.39, 84.43, 99.94), (6, 40.95, 89.49, 99.99),
])
def test_rulebook_bear_by_group_size(n, bare, wood, stone):
    assert pct(defeat_prob(CFG, "bear", n, 0, 0)) == bare
    assert pct(defeat_prob(CFG, "bear", 0, n, 0)) == wood
    assert pct(defeat_prob(CFG, "bear", 0, 0, n)) == stone


def test_solo_has_no_coop_bonus():
    assert defeat_prob(CFG, "boar", 1, 0, 0) == 0.25
    assert defeat_prob(CFG, "boar", 0, 1, 0) == 0.5
    assert defeat_prob(CFG, "snake", 0, 0, 1) == 1.0


def test_no_participants_is_error():
    with pytest.raises(ValueError):
        defeat_prob(CFG, "bear", 0, 0, 0)


def test_damage_split_floor_and_remainder_dropped():
    assert damage_share(CFG, "boar", 3) == 11      # 35 // 3, 나머지 2는 버림
    assert damage_share(CFG, "bear", 1) == 60
    assert damage_share(CFG, "snake", 6) == 1


@pytest.mark.parametrize("turn,ratio", [
    (1, [90, 10, 0]), (14, [90, 10, 0]), (15, [75, 20, 5]), (29, [75, 20, 5]),
    (30, [65, 25, 10]), (44, [65, 25, 10]), (45, [40, 35, 25]), (60, [40, 35, 25]),
])
def test_animal_ratio_bands_fixed(turn, ratio):
    assert animal_ratio(CFG, turn) == ratio


def test_encounter_prob_by_action():
    assert encounter_prob(CFG, "berry") == pytest.approx(0.30)
    assert encounter_prob(CFG, "facility_use") == pytest.approx(0.30)
    for k in ("rest", "talk", "craft", "build"):
        assert encounter_prob(CFG, k) == 0.0


def test_no_roll_for_zero_risk_actions():
    w = World(CFG)
    rng = GameRng(1)
    res = roll_encounter(w, rng, "build", {"A1": "bare"})
    assert not res["encountered"] and rng.log == []


def test_encounter_rate_about_30_percent():
    w = World(CFG)
    w.turn = 1
    rng = GameRng(123)
    hits = sum(roll_encounter(w, rng, "berry", {"A1": "stone"})["encountered"] for _ in range(4000))
    assert 0.27 < hits / 4000 < 0.33


def test_early_game_never_meets_bear():
    w = World(CFG)
    w.turn = 5
    rng = GameRng(9)
    seen = {roll_encounter(w, rng, "berry", {"A1": "bare"})["animal"] for _ in range(3000)}
    assert "bear" not in seen and {"snake", "boar"} <= seen


def test_failed_group_defeat_splits_damage_and_can_kill():
    w = World(CFG)
    w.turn = 50
    for i in ("A1", "A2", "A3"):
        w.agents[i].hp = 100
    w.agents["A3"].hp = 20
    res = {"encountered": True, "defeated": False, "animal": "bear", "damage_each": 20,
           "members": ["A1", "A2", "A3"]}
    died = apply_encounter(w, res)
    assert w.agents["A1"].hp == 80 and w.agents["A2"].hp == 80
    assert died == ["A3"] and not w.agents["A3"].alive and w.agents["A3"].death_cause == "animal"


def test_defeated_or_no_encounter_changes_nothing():
    w = World(CFG)
    res = {"encountered": True, "defeated": True, "animal": "bear", "damage_each": 0, "members": ["A1"]}
    assert apply_encounter(w, res) == []
    assert w.agents["A1"].hp == 100
    assert apply_encounter(w, {"encountered": False, "members": ["A1"], "damage_each": 0}) == []


def test_given_resources_not_revoked_on_failure():
    w = World(CFG)
    a = w.agents["A1"]
    a.inv.add("wood", 5)
    apply_encounter(w, {"encountered": True, "defeated": False, "animal": "snake",
                        "damage_each": 10, "members": ["A1"]})
    assert a.hp == 90 and a.inv.amount("wood") == 5


def test_roll_is_reproducible():
    w = World(CFG)
    w.turn = 20

    def run(seed):
        rng = GameRng(seed)
        return [roll_encounter(w, rng, "fish", {"A1": "wood", "A2": "bare"}) for _ in range(30)]
    assert run(5) == run(5)
