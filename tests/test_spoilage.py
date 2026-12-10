from aiworld24.config import load_config
from aiworld24.engine import Engine


class P:
    def __init__(self, plans=None):
        self.plans = plans or {}

    def plan(self, eng, a):
        p = self.plans.get(a.id, {"type": "wait"})
        if isinstance(p, list):
            return p[min(eng.world.turn - 1, len(p) - 1)]
        return p


def eng(plans=None, seed=0, **over):
    return Engine(load_config(over or None), P(plans), seed)


def ev(e, t):
    return [x for x in e.events if x["type"] == t]


def test_spoilage_only_at_day_end_not_every_turn():
    e = eng()
    a = e.world.agents["A1"]
    a.inv.lots.clear()
    a.inv.add("berry", 3, expires=1)              # 1턴에 이미 만료일이지만 일일 처리 전까지 유지
    e.run_turn()
    assert a.inv.food_total() == 3
    e.run_turn()                                  # 2턴 = 하루 끝: 소비 2 후 남은 1 폐기
    assert a.inv.food_total() == 0
    assert ev(e, "daily")[0]["spoiled"] == [{"agent": "A1", "discarded": 1, "turn": 2}]


def test_consumption_happens_before_spoilage():
    e = eng()
    a = e.world.agents["A1"]
    a.inv.lots.clear()
    a.inv.add("berry", 2, expires=2)              # 2턴(하루 끝) 만료. 그날 소비에는 쓸 수 있다
    e.run(2)
    rec = ev(e, "daily")[0]["records"][0]
    assert rec["food_short"] == 0 and a.hp == 100          # 만료일 당일 식량도 그날 소비에는 쓸 수 있다
    assert a.inv.food_total() == 0


def test_spoiled_food_causes_shortage_next_day():
    e = eng()
    a = e.world.agents["A1"]
    a.inv.lots.clear()
    a.inv.add("berry", 3, expires=2)              # 하루 끝: 2 소비, 1 폐기
    e.run(4)
    r = ev(e, "daily")[1]["records"][0]
    assert r["agent"] == "A1" and r["food_short"] == 2     # 2일차에는 식량이 없다


def test_gathered_food_expires_six_turns_after_acquisition():
    e = eng({"A1": {"type": "gather", "resource": "berry"}})
    e.world.agents["A1"].inv.lots.clear()
    e.run_turn()
    lots = e.world.agents["A1"].inv.lots
    assert lots and all(l.expires == 7 for l in lots)


def test_warehouse_food_never_spoils_through_days():
    e = eng({"A1": {"type": "storage", "mode": "deposit", "items": {"berry": 6}}})
    e.run(12)
    assert e.world.warehouse.amount("berry") == 6


def test_withdrawn_food_regains_remaining_time():
    plans = {"A1": [{"type": "storage", "mode": "deposit", "items": {"berry": 6}}] + [{"type": "wait"}] * 6 +
             [{"type": "storage", "mode": "withdraw", "items": {"berry": 6}}]}
    e = eng(plans)
    e.world.agents["A1"].inv.plain["water"] = 40
    e.run(8)
    # 입고(턴1) 때 남은 5턴 -> 출고(턴8)에서 만료 13. 턴 8 은 하루 끝이라 식량 2개는 소비되어 4개가 남는다.
    assert [(l.qty, l.expires) for l in e.world.agents["A1"].inv.lots] == [(4, 13)]


def test_spoilage_can_be_disabled_in_config():
    e = eng(spoilage={"enabled": False})
    for a in e.world.agents.values():
        a.inv.add("berry", 5)
    e.run(8)
    assert not any(s["spoiled"] for s in ev(e, "daily"))


def test_traded_food_keeps_original_expiry_and_spoils_with_it():
    from aiworld24.conversation import execute_trade
    e = eng()
    a, b = e.world.agents["A1"], e.world.agents["A2"]
    a.inv.lots.clear()
    a.inv.add("fish", 3, expires=2)
    assert execute_trade(e, a, b, {"A1": {"fish": 3}, "A2": {}})
    e.run(2)
    assert b.inv.amount("fish") == 0              # 만료일을 유지한 채 이전되어 하루 끝에 소비·폐기
