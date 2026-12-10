"""9장 자원 부족 협상(잔량 소진 시점): 앞서 받은 단위는 건드리지 않고, 부족을 맞은 단위와 뒤쪽 같은 자원 단위가 나눈다."""
import pytest

from test_companion_engine import GP, even, eng, ev, gprop

GATHER = lambda res: {"type": "gather", "resource": res}


def fixed_cfg(res, n):
    """단독 채집량을 n 으로 고정."""
    return {"solo_yield": {res: [n, n]}}


def solo_pol(res, ids, offer=even, votes=None, **kw):
    plans = {i: GATHER(res) for i in ids}
    return GP(plans=plans, offers={i: [offer] * 20 for i in ids}, votes=votes or {}, **kw)


def gathered(e):
    return {x["agent"]: x["actual"] for x in ev(e, "gather")}


def test_bare_stone_gatherers_participate_in_scarcity_negotiation():
    e = eng(solo_pol("stone", ["A1", "A2"]), solo_yield={"stone": [2, 2]})
    e.world.agents["A1"].inv.equipment["pickaxe"] = 1
    e.world.pools["stone"].amount = 1
    e.run_turn()
    claims = ev(e, "scarcity")[0]["claimants"]
    assert dict(claims) == {"A1": 2, "A2": 1}
    assert sum(gathered(e).values()) == 1


# ---------------------------------------------------------------- 기본 동작
def test_earlier_unit_keeps_its_full_amount_later_ones_negotiate_remaining():
    e = eng(solo_pol("wood", ["A1", "A2", "A3"]), **fixed_cfg("wood", 3))
    e.world.pools["wood"].amount = 5          # 3 + (2 남음: 두 번째가 부족을 맞는다)
    e.run_turn()
    order = [x["agent"] for x in ev(e, "gather")]
    got = gathered(e)
    assert got[order[0]] == 3                                    # 앞 단위는 협상 없이 전량
    assert got[order[1]] + got[order[2]] == 2                    # 남은 2를 두 단위가 나눔
    sc = ev(e, "scarcity")
    assert len(sc) == 1 and sc[0]["available"] == 2 and len(sc[0]["claimants"]) == 2
    assert sc[0]["claimants"][0][0] == order[1]                  # 부족을 맞은 단위가 첫 제안자 쪽
    assert e.world.pools["wood"].amount == 0


def test_agreed_allocation_is_applied():
    def trigger_gets_nothing(ctx):
        a, b = ctx["participants"]
        return {a: 0, b: ctx["total"]}
    e = eng(solo_pol("wood", ["A1", "A2", "A3"], offer=trigger_gets_nothing), **fixed_cfg("wood", 3))
    e.world.pools["wood"].amount = 5
    e.run_turn()
    order = [x["agent"] for x in ev(e, "gather")]
    got = gathered(e)
    assert (got[order[1]], got[order[2]]) == (0, 2)
    assert ev(e, "scarcity")[0]["agreed"] is True


def test_rejected_falls_back_to_equal_split_with_seeded_remainder():
    votes = {i: False for i in ("A1", "A2", "A3")}
    e = eng(solo_pol("wood", ["A1", "A2", "A3"], votes=votes), **fixed_cfg("wood", 3))
    e.world.pools["wood"].amount = 5
    e.run_turn()
    order = [x["agent"] for x in ev(e, "gather")]
    got = gathered(e)
    assert got[order[0]] == 3 and got[order[1]] == 1 and got[order[2]] == 1
    assert ev(e, "scarcity")[0]["agreed"] is False
    assert not any(r["label"] == "scarcity_split:wood" for r in e.rng.log)   # 나머지가 없으면 난수를 쓰지 않음


def test_equal_split_remainder_goes_to_seeded_units_and_is_reproducible():
    ids = ["A1", "A2", "A3", "A4"]

    def run(seed):
        e = eng(solo_pol("wood", ids, votes={i: False for i in ids}), seed, **fixed_cfg("wood", 3))
        e.world.pools["wood"].amount = 5   # 첫 단위 3, 잔량 2 -> 나머지 3단위가 2를 균등: 몫 0, 나머지 2개는 난수
        e.run_turn()
        return gathered(e), e.rng.log
    a, b = run(4), run(4)
    assert a == b                                               # 같은 시드면 같은 결과
    assert sorted(a[0].values()) == [0, 1, 1, 3]
    zero_holders = {tuple(k for k, v in run(s)[0].items() if v == 0) for s in range(40)}
    assert len(zero_holders) > 1                                # 시드에 따라 0을 받는 사람이 달라진다


def test_zero_remaining_gives_nothing_without_negotiation():
    e = eng(solo_pol("wood", ["A1", "A2"]), **fixed_cfg("wood", 3))
    e.world.pools["wood"].amount = 0
    e.run_turn()
    assert set(gathered(e).values()) == {0}
    assert not ev(e, "negotiation_end") and not ev(e, "scarcity")


def test_lone_unit_at_boundary_takes_remaining_without_negotiation():
    e = eng(solo_pol("wood", ["A1"]), **fixed_cfg("wood", 3))
    e.world.pools["wood"].amount = 2
    e.run_turn()
    assert gathered(e) == {"A1": 2} and not ev(e, "negotiation_end")


def test_no_negotiation_when_everyone_fits():
    e = eng(solo_pol("wood", ["A1", "A2", "A3"]), **fixed_cfg("wood", 3))
    e.run_turn()
    assert not ev(e, "scarcity") and set(gathered(e).values()) == {3}


def test_only_same_resource_units_compete():
    plans = {"A1": GATHER("wood"), "A2": GATHER("wood"), "A3": GATHER("water")}
    pol = GP(plans=plans, offers={i: [even] * 5 for i in plans})
    e = eng(pol, solo_yield={"wood": [3, 3], "water": [5, 5]})
    e.world.pools["wood"].amount = 4
    e.run_turn()
    assert gathered(e)["A3"] == 5
    assert all(s["resource"] == "wood" for s in ev(e, "scarcity")) or not ev(e, "scarcity")


def test_negotiation_context_describes_units_and_remaining():
    seen = []

    def spy(ctx):
        seen.append(ctx)
        return even(ctx)
    e = eng(solo_pol("wood", ["A1", "A2", "A3"], offer=spy), **fixed_cfg("wood", 3))
    e.world.pools["wood"].amount = 5
    e.run_turn()
    c = [x for x in seen if x["kind"] == "scarcity"][0]
    assert c["total"] == 2 and c["resource"] == "wood" and len(c["units"]) == 2
    assert all(u["want"] == 3 for u in c["units"])


# ---------------------------------------------------------------- 몫은 희망량을 넘지 않는다
def test_allotment_capped_at_want_leftover_stays_in_pool():
    # 그룹(열매 2명 = 4)과 단독(열매 2). 잔량 3. 합의안이 단독에게 3 을 몰아줘도 단독은 2 만 가져간다.
    def all_to_a3(c):   # A3 가 있는 협상(= 부족 협상)에서만 A3 에게 전부를 몰아준다
        if "A3" in c["participants"]:
            return {p: (c["total"] if p == "A3" else 0) for p in c["participants"]}
        return even(c)
    for seed in range(120):
        pol = GP(plans={"A3": GATHER("berry")}, proposals={"A1": gprop("A1", "A2", res="berry")},
                 offers={"A1": [all_to_a3] * 6})
        e = eng(pol, seed, **fixed_cfg("berry", 2))
        e.world.pools["berry"].amount = 3
        e.run_turn()
        sc = ev(e, "scarcity")
        if not sc:          # 단독이 먼저 실행되면 부족 협상이 열리지 않는다 -> 그룹이 먼저인 시드만 본다
            continue
        assert sc[0]["agreed"] and sc[0]["allotment"] == {"A1": 0, "A3": 2}   # 3 을 몰아줘도 몫은 희망량 2
        assert gathered(e)["A3"] == 2 and ev(e, "group_gather")[0]["actual"] == 0
        assert e.world.pools["berry"].amount == 1                              # 남은 1은 풀에 그대로
        return
    pytest.fail("그룹이 먼저 실행되는 시드를 찾지 못함")


# ---------------------------------------------------------------- 그룹은 하나의 요청 단위
def test_group_competes_as_one_unit_and_splits_internally():
    found = False
    for seed in range(80):
        pol = GP(plans={"A4": GATHER("water")}, proposals={"A1": gprop("A1", "A2", "A3", res="water")},
                 offers={"A1": [even] * 10, "A4": [even] * 10}, votes={})
        e = eng(pol, seed, **fixed_cfg("water", 8))
        e.world.pools["water"].amount = 10          # 그룹 16 + 단독 8 > 10
        e.run_turn()
        sc = ev(e, "scarcity")
        taken = 120 - 120 + (10 - e.world.pools["water"].amount)
        gains = ev(e, "group_gather")[0]["actual"] + gathered(e)["A4"]
        assert gains == taken <= 10 and e.world.pools["water"].amount >= 0
        grp = ev(e, "group_gather")[0]
        assert sum(grp["allocation"].values()) == grp["actual"]       # 그룹 내부 분배 합 = 실제 지급량
        if sc:
            found = True
            assert ("A1", 16) in [tuple(c) for c in sc[0]["claimants"]]  # 대표 = 동행 제안자
    assert found


def test_fish_failure_units_do_not_compete():
    found = False
    for seed in range(80):
        plans = {i: GATHER("fish") for i in ("A1", "A2", "A3")}
        e = eng(GP(plans=plans, offers={i: [even] * 5 for i in plans}), seed, solo_yield={"fish": [5, 5]})
        e.world.pools["fish"].amount = 6
        e.run_turn()
        wants = [x["expected"] for x in ev(e, "gather")]
        for s in ev(e, "scarcity"):
            assert all(w > 0 for _, w in s["claimants"])
            found = True
        assert e.world.pools["fish"].amount >= 0 and sum(x["actual"] for x in ev(e, "gather")) <= 6
        assert all(w in (0, 5) for w in wants)
    assert found


# ---------------------------------------------------------------- 창고 출고 (12장)
def test_warehouse_withdrawal_scarcity_uses_same_procedure():
    plans = {i: {"type": "storage", "mode": "withdraw", "items": {"wood": 3}} for i in ("A1", "A2", "A3")}
    e = eng(GP(plans=plans, offers={i: [even] * 5 for i in plans}))
    e.world.warehouse.add("wood", 4)
    e.run_turn()
    moved = [x["moved"]["wood"] for x in ev(e, "storage")]
    assert sorted(moved) == [0, 1, 3] or sorted(moved) == [1, 0, 3] or sum(moved) == 4
    assert sum(moved) == 4 and e.world.warehouse.amount("wood") == 0
    sc = ev(e, "scarcity")
    assert sc and sc[0]["source"] == "wh"


def test_warehouse_scarcity_reports_short_per_agent():
    plans = {i: {"type": "storage", "mode": "withdraw", "items": {"wood": 3}} for i in ("A1", "A2")}
    e = eng(GP(plans=plans, offers={i: [even] * 5 for i in plans}))
    e.world.warehouse.add("wood", 4)
    e.run_turn()
    shorts = sorted(x["short"].get("wood", 0) for x in ev(e, "storage"))
    assert shorts == [0, 2]


# ---------------------------------------------------------------- 불변식
@pytest.mark.parametrize("seed", range(30))
def test_pool_never_negative_and_gains_equal_pool_decrease(seed):
    ids = [f"A{i}" for i in range(1, 7)]
    pol = GP(plans={i: GATHER("wood") for i in ids}, offers={i: [even] * 10 for i in ids},
             votes={i: (seed % 3 != 0) for i in ids})
    e = eng(pol, seed)
    e.world.pools["wood"].amount = 7 + seed % 5
    start = e.world.pools["wood"].amount
    e.run_turn()
    got = sum(gathered(e).values())
    assert e.world.pools["wood"].amount >= 0 and got == start - e.world.pools["wood"].amount
    assert got <= start


def test_scarcity_run_is_reproducible():
    def build(seed):
        ids = ["A1", "A2", "A3", "A4"]
        e = eng(GP(plans={i: GATHER("wood") for i in ids}, offers={i: [even] * 30 for i in ids}), seed,
                max_turns=6, pools={"wood": {"amount": 20, "regen": 0}})
        return e
    e1, e2 = build(5), build(5)
    e1.run()
    e2.run()
    assert e1.events == e2.events and e1.rng.log == e2.rng.log
