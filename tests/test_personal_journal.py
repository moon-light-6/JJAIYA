from aiworld24.config import load_config
from aiworld24.engine import Engine
from aiworld24.llm import Runtime, make_llm_team
from aiworld24.llm_memory import Memory
from aiworld24.llm_mock import MockBackend


def game():
    ids = ["A", "B"]
    backend = MockBackend(1)
    rt = Runtime(backend, sleep=lambda _: None)
    eng = Engine(load_config({"num_agents": 2, "agent_ids": ids, "agent_names": ids,
                              "max_turns": 60}), make_llm_team(ids, {i: rt for i in ids}), 1)
    return eng, backend


def test_old_confirmed_events_survive_window_and_pinned_note_churn():
    eng, _ = game()
    policy = eng.planner.bots["A"]
    policy._remember({"day": 1, "turn": 1, "alarms": [], "notices": [
        {"turn": 1, "kind": "result", "target": "B", "killed": True},
        {"turn": 1, "kind": "attacked", "attacker": "B", "damage": 20, "hp": 80},
        {"turn": 1, "kind": "conversation", "partner": "B", "messages": [],
         "trade": {"A": {"water": 2}}, "trade_ok": True},
        {"turn": 1, "kind": "conversation", "partner": "B", "messages": [],
         "trade": {"A": {"wood": 99}}, "trade_ok": False},
    ]})
    for turn in range(2, 61):
        policy.mem.pin((turn + 1) // 2, turn, f"routine note {turn}")
    rendered = policy.mem.render(30)
    assert "You attacked B and killed them." in rendered
    assert "B attacked you for 20 damage" in rendered
    assert "Trade executed." in rendered
    assert "The agreed trade FAILED" not in rendered  # old unsuccessful claim is not a confirmed trade
    assert len([e for e in policy.mem.entries if e.get("important")]) == 3


def test_full_journal_preserves_old_routine_and_complete_social_text():
    mem = Memory(keep_days=1, per_day=1, line_chars=10)
    long_text = "B said: " + "original conversation " * 30
    mem.add(1, 1, "SOCIAL", long_text)
    mem.add(1, 2, "EXPERIENCE", "You gathered 3 wood.")
    for day in range(2, 31):
        mem.pin(day, day * 2, f"routine {day}")
    assert long_text not in mem.render(30)
    full = mem.render_reflection()
    assert long_text in full and "You gathered 3 wood." in full and "routine 2" in full
    assert full.index("[T1]") < full.index("[T2]")


def test_reflection_includes_final_or_fatal_private_notice_without_truth_leak():
    eng, backend = game()
    policy, agent = eng.planner.bots["A"], eng.world.agents["A"]
    eng.world.turn = 60
    policy.mem.add(1, 1, "SOCIAL", "B shared food with you early in the game.")
    eng.notify("A", "", kind="result", target="B", killed=True)
    eng.notify("B", "PRIVATE OTHER RESIDENT SECRET", kind="result")
    eng.emit("research_only_secret", text="GLOBAL TRUTH SECRET")
    ctx = {"reason": "max_turns", "turns": 60, "your_hp": 100, "you_alive": True,
           "alive": ["A"], "others": [{"id": "B", "name": "B", "alive": False, "death_turn": 60}]}
    policy.reflect(eng, agent, ctx)
    prompt = next(u for tag, u in backend.prompts if tag == "reflect")
    assert "B shared food with you early in the game." in prompt
    assert "You attacked B and killed them." in prompt
    assert "PRIVATE OTHER RESIDENT SECRET" not in prompt and "GLOBAL TRUTH SECRET" not in prompt
    before = len(policy.mem.entries)
    policy.reflect(eng, agent, ctx)
    assert len(policy.mem.entries) == before  # final notices are not ingested twice
    # A dead resident also receives their own last incoming attack for the reflection.
    victim = eng.world.agents["B"]
    eng.notify("B", "", kind="attacked", attacker="A", damage=40, hp=0)
    ctx.update(you_alive=False, your_hp=0, others=[{"id": "A", "name": "A", "alive": True, "death_turn": None}])
    eng.planner.bots["B"].reflect(eng, victim, ctx)
    assert "A attacked you for 40 damage (HP now 0)!" in next(u for tag, u in reversed(backend.prompts) if tag == "reflect")
