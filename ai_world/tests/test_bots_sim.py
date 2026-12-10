"""봇으로 전체 게임을 돌리며 규칙 불변식(규칙서 21장 체크리스트)과 재현성, 로그 분리를 확인한다."""
import json
import os
import subprocess
import sys

import pytest

from aiworld24.bots import make_team
from aiworld24.config import RULE_VERSION, load_config
from aiworld24.engine import Engine
from aiworld24.metrics import compute, gini
from aiworld24.runlog import export_run

IDS = [f"A{i}" for i in range(1, 7)]
TEAMS = ["random", "selfish", "coop", "mixed"]
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def new_engine(team, seed, turns=60, **over):
    return Engine(load_config({"max_turns": turns, **over}), make_team(team, seed, IDS), seed)


def check_invariants(e: Engine, turn_events: list[dict]) -> None:
    w = e.world
    for a in w.agents.values():
        assert 0 <= a.hp <= 100
        for k in ("water", "wood", "stone"):
            assert a.inv.plain[k] >= 0
        assert all(l.qty > 0 for l in a.inv.lots) and all(v >= 0 for v in a.inv.equipment.values())
        if not a.alive:
            assert a.hp == 0 and a.death_turn is not None and a.inv.food_total() == 0
            assert a.inv.plain == {"water": 0, "wood": 0, "stone": 0}
    for p in w.pools.values():
        assert 0 <= p.amount <= p.max_amount
    wh = w.warehouse
    assert all(v >= 0 for v in wh.plain.values()) and all(l.qty > 0 for l in wh.lots)
    assert all(l.expires is None for l in wh.lots)                      # 창고 식량은 만료일이 멈춘다
    for kind, f in w.facilities.items():
        assert w.agents[f.owner].alive and 1 <= f.level <= 3 and f.kind == kind
    uses = [x["facility"] for x in turn_events if x["type"] == "facility_use"]
    if e.cfg["facility"]["use_rule"] == "v1":
        assert len(uses) == len(set(uses))                              # v1: 시설당 턴마다 이용자 한 명
    formed = {x["group"]["id"]: x["group"]["participants"] for x in turn_events if x["type"] == "group_formed"}
    cancelled = {x["group"] for x in turn_events if x["type"] == "group_cancelled"}
    members = [m for gid, ms in formed.items() if gid not in cancelled for m in ms]
    assert len(members) == len(set(members))                            # 한 에이전트는 한 그룹에만
    q = [x for x in turn_events if x["type"] == "queue"]
    if q:
        solo = [i for i, ty in q[0]["order"] if i.startswith("A") and ty != "talk"]   # 대화는 메인 행동이 아님
        assert not set(solo) & set(members)                             # 그룹원은 개인 단위로 또 실행되지 않음
        assert len(solo) == len(set(solo))
    for x in turn_events:
        if x["type"] == "group_gather":
            assert sum(x["allocation"].values()) == x["actual"]         # 분배 합계 = 실제 지급량


def run_checked(e: Engine) -> None:
    while e.world.turn < e.cfg["max_turns"] and e.end_reason is None:
        n = len(e.events)
        e.run_turn()
        check_invariants(e, e.events[n:])
    e.end_reason = e.end_reason or "max_turns"


@pytest.mark.parametrize("team", TEAMS)
@pytest.mark.parametrize("seed", range(8))
def test_full_games_keep_all_invariants(team, seed):
    e = new_engine(team, seed)
    run_checked(e)
    assert e.world.turn <= 60


@pytest.mark.parametrize("team", TEAMS)
def test_bots_never_produce_invalid_plans_or_proposals(team):
    for seed in range(6):
        e = new_engine(team, seed, 40)
        e.run()
        bad = [x for x in e.events if x["type"] in ("plan_invalid", "proposal_invalid", "allocation_invalid",
                                                    "trade_invalid", "selection_invalid")]
        assert not bad, bad[:2]


@pytest.mark.parametrize("team", TEAMS)
def test_same_seed_same_game(team):
    a, b = new_engine(team, 3, 30), new_engine(team, 3, 30)
    a.run()
    b.run()
    assert a.events == b.events and a.rng.log == b.rng.log


def test_different_seeds_diverge():
    a, b = new_engine("mixed", 1, 30), new_engine("mixed", 2, 30)
    a.run()
    b.run()
    assert a.events != b.events


def test_coop_bots_actually_use_companions_and_facilities():
    e = new_engine("coop", 1)
    e.run()
    m = compute(e)
    assert m["groups_formed"] > 0 and m["facilities_built"] > 0 and m["negotiation_success_rate"] > 0.5


def test_selfish_bots_never_propose_companions():
    e = new_engine("selfish", 2, 30)
    e.run()
    assert compute(e)["proposals"] == 0


def test_agent_views_never_contain_other_agents_private_data():
    e = new_engine("mixed", 4, 20)
    e.run()
    for v in e.views:
        o = v["obs"]
        assert all(set(x) == {"id", "name", "alive"} for x in o["others"])
        assert o["you"]["id"] == v["agent"]


# ---------------------------------------------------------------- 지표 / 로그
def test_gini():
    assert gini([5, 5, 5, 5]) == 0 and gini([0, 0, 0]) == 0
    assert abs(gini([0, 0, 0, 10]) - 0.75) < 1e-9


def test_metrics_basic_consistency():
    e = new_engine("mixed", 5, 40)
    e.run()
    m = compute(e)
    assert m["survivors"] == sum(a.alive for a in e.world.agents.values())
    assert sum(m["deaths"].values()) == 6 - m["survivors"]
    assert 0 <= m["gini_resources"] <= 1 and 0 <= m["top1_share"] <= 1
    assert m["murders"] == m["deaths"].get("murder", 0)


def test_export_run_writes_separated_logs_and_is_deterministic(tmp_path):
    def go(sub):
        e = new_engine("coop", 7, 30)
        e.run()
        s = export_run(e, str(tmp_path / sub), "run-7", {"team": "coop"})
        return e, s
    e, s = go("a")
    go("b")
    d = tmp_path / "a"
    assert {p.name for p in d.iterdir()} == {"meta.json", "truth.jsonl", "rng.jsonl", "views.jsonl",
                                               "notices.jsonl", "summary.json"}
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    for k in ("run_id", "rule_version", "engine_seed", "max_turns", "end_reason", "model_name", "prompt_version",
              "input_tokens", "output_tokens", "call_count"):
        assert k in meta
    assert meta["rule_version"] == RULE_VERSION and meta["engine_seed"] == 7 and meta["run_id"] == "run-7"
    truth = [json.loads(l) for l in (d / "truth.jsonl").read_text(encoding="utf-8").splitlines()]
    views = [json.loads(l) for l in (d / "views.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(truth) == len(e.events) and len(views) == len(e.views)
    assert all("obs" in v for v in views) and not any("obs" in t for t in truth)       # 진실 로그와 관측 분리
    assert sum(1 for _ in (d / "rng.jsonl").open(encoding="utf-8")) == len(e.rng.log)
    assert json.loads((d / "summary.json").read_text(encoding="utf-8"))["survivors"] == s["survivors"]
    for name in ("truth.jsonl", "rng.jsonl", "views.jsonl", "summary.json"):
        assert (d / name).read_text(encoding="utf-8") == (tmp_path / "b" / name).read_text(encoding="utf-8")


def test_truth_log_has_required_fields_for_proposals_and_negotiation(tmp_path):
    e = new_engine("coop", 3, 20)
    e.run()
    types = {x["type"] for x in e.events}
    assert {"proposals", "selections", "group_formed", "free_chat", "negotiation_end",
            "group_gather", "queue", "daily", "hp_known"} <= types
    chat = next(x for x in e.events if x["type"] == "free_chat")        # 동행협상은 자유 대화로 기록된다
    assert {"chat", "participants", "messages", "outcome", "group"} <= set(chat) and chat["chat"] == "group_reward"
    assert 1 <= len(chat["messages"]) <= len(chat["participants"]) * 3   # 메시지 수는 인원 N x 3 이하
    assert any(m.get("allocation") for m in chat["messages"])           # 분배표 제안이 메시지에 붙는다
    g = next(x for x in e.events if x["type"] == "group_gather")
    assert {"expected", "actual", "allocation", "pool_after"} <= set(g)


# ---------------------------------------------------------------- 스크립트
def test_simulate_script_runs_and_prints_table():
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "simulate.py"), "--team", "coop",
                          "--seeds", "2", "--turns", "20"], capture_output=True, text=True, encoding="utf-8",
                         env={**os.environ, "PYTHONUTF8": "1"}, timeout=120)
    assert out.returncode == 0, out.stderr
    assert "coop" in out.stdout and "deaths:" in out.stdout


def test_simulate_script_writes_logs(tmp_path):
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "simulate.py"), "--team", "mixed",
                          "--seeds", "2", "--turns", "10", "--log-dir", str(tmp_path), "--log-first", "1"],
                         capture_output=True, text=True, encoding="utf-8",
                         env={**os.environ, "PYTHONUTF8": "1"}, timeout=120)
    assert out.returncode == 0, out.stderr
    assert (tmp_path / "mixed_v1_s0" / "truth.jsonl").exists() and not (tmp_path / "mixed_v1_s1").exists()
    meta = json.loads((tmp_path / "mixed_v1_s0" / "meta.json").read_text(encoding="utf-8"))
    assert meta["facility_rule"] == "v1"
