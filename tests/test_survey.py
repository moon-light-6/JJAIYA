from test_engine_actions import ev, make


def info_of(e, aid):
    return [n for n in e.notices[aid] if "info" in n][-1]


def test_survey_returns_pools_recipes_facilities_to_actor_only():
    e = make({"A1": {"type": "survey"}})
    e.world.pools["berry"].take(7)
    e.run_turn()
    i = info_of(e, "A1")["info"]
    assert i["pools"]["berry"] == 53 and i["pools"]["stone"] == 75
    assert i["recipes"]["pickaxe"] == {"wood": 4}
    assert i["facility_rules"]["build_cost"][0] == {"wood": 6, "stone": 3}
    assert i["facilities"] == {}
    assert all(not any("info" in n for n in e.notices[a]) for a in ("A2", "A3"))


def test_survey_focus_limits_output():
    e = make({"A1": {"type": "survey", "focus": "pools"}})
    e.run_turn()
    assert set(info_of(e, "A1")["info"]) == {"pools"}


def test_survey_invalid_focus_rejected():
    e = make()
    assert "조사 범위" in e.validate_plan("A1", {"type": "survey", "focus": "moon"})


def test_survey_uses_action_slot_priority_4_and_no_encounter():
    e = make({"A1": {"type": "survey"}, "A2": {"type": "craft", "item": "pickaxe"},
              "A3": {"type": "investigate", "target": "A4"}})
    e.world.agents["A4"].alive = False
    for seed in range(1):
        e.run_turn()
    order = [t for _, t in ev(e, "queue")[0]["order"]]
    assert order.index("survey") < order.index("craft") and order.index("investigate") < order.index("craft")
    assert not ev(e, "encounter")


def test_survey_does_not_change_state():
    e = make({"A1": {"type": "survey"}})
    before = {k: p.amount for k, p in e.world.pools.items()}
    e.run_turn()
    assert {k: p.amount for k, p in e.world.pools.items()} == before
    assert e.world.agents["A1"].hp == 100
