"""view.py: 엔진 사건 -> 관찰자 레코드. 프론트가 읽는 계약(API_VERSION)을 고정한다."""
import json
import re

import pytest

from aiworld24.bots import make_team
from aiworld24.config import load_config
from aiworld24.engine import Engine
from aiworld24.llm import Runtime, make_llm_team
from aiworld24.llm_mock import MockBackend
from aiworld24.view import API_VERSION, RecordBuilder, action_label, build_records

IDS = [f"A{i}" for i in range(1, 7)]
HANGUL = re.compile(r"[가-힣]")


def bot_game(team="mixed", seed=1, turns=30, rule="v1"):
    e = Engine(load_config({"max_turns": turns, "facility": {"use_rule": rule}}), make_team(team, seed, IDS), seed)
    e.run()
    return e


def llm_game(seed=1, turns=8):
    rt = Runtime(MockBackend(seed), sleep=lambda s: None)
    e = Engine(load_config({"max_turns": turns}), make_llm_team(IDS, {i: rt for i in IDS}), seed)
    e.run()
    return e, rt


def lines_of(rec):
    out = list(rec["prelude"]) + list(rec["wrapup"])
    for s in rec["steps"]:
        out += s["lines"]
    return out


# ---------------------------------------------------------------- 구조
def test_records_start_turns_end_in_order_and_json_serializable():
    e = bot_game(turns=12)
    recs = build_records(e.events)
    assert [r["kind"] for r in recs] == ["start"] + ["turn"] * 12 + ["end"]
    assert all(r["v"] == API_VERSION for r in recs)
    json.dumps(recs, ensure_ascii=False)                                  # 직렬화 가능
    assert [r["turn"] for r in recs[1:-1]] == list(range(1, 13))


def test_start_record_has_agents_config_and_initial_state():
    e = bot_game(turns=3)
    s = build_records(e.events, {"mode": "bots", "team": "mixed"})[0]
    assert s["run"]["facility_rule"] == "v1" and s["run"]["max_turns"] == 3 and s["run"]["mode"] == "bots"
    assert s["agents"]["A1"] == {"name": "가온", "index": 0} and len(s["agents"]) == 6
    assert s["pools_max"]["water"] == 120 and s["state"]["agents"]["A1"]["hp"] == 100
    assert s["state"]["agents"]["A1"]["inv"]["food"] == 6


def test_turn_record_sections_and_queue_matches_steps():
    e = bot_game(turns=20)
    for r in build_records(e.events)[1:-1]:
        assert set(r) >= {"day", "turn_of_day", "plans", "proposals", "groups", "negotiations", "queue", "prelude",
                          "steps", "wrapup", "deaths", "state", "usage", "llm"}
        assert [q["n"] for q in r["queue"]] == list(range(1, len(r["queue"]) + 1))
        assert [s["n"] for s in r["steps"]] == [q["n"] for q in r["queue"]]
        assert [sorted(s["ids"]) for s in r["steps"]] == [sorted(q["ids"]) for q in r["queue"]]
        assert r["day"] == (r["turn"] - 1) // 2 + 1 and r["turn_of_day"] in (1, 2)


def test_turn_state_matches_engine_at_final_turn():
    e = bot_game(turns=25)
    last = build_records(e.events)[-2]
    for aid, a in e.world.agents.items():
        st = last["state"]["agents"][aid]
        assert st["hp"] == a.hp and st["alive"] == a.alive
        assert st["inv"]["water"] == a.inv.amount("water") and st["inv"]["food"] == a.inv.food_total()
    assert last["state"]["pools"] == {k: p.amount for k, p in e.world.pools.items()}
    assert last["state"]["warehouse"]["water"] == e.world.warehouse.amount("water")
    assert {f["kind"] for f in last["state"]["facilities"]} == set(e.world.facilities)


def test_plans_carry_action_label_and_all_valid_plans_listed():
    e = bot_game(turns=6)
    recs = build_records(e.events)[1:-1]
    for r in recs:
        assert 1 <= len(r["plans"]) <= 6
        for p in r["plans"]:
            assert p["label"] and p["action"]["type"] == p["type"]
    assert len(recs[0]["plans"]) == 6                           # 첫 턴에는 6명 모두 유효한 계획을 냈다
    assert {p["agent"] for p in recs[0]["plans"]} == set(IDS)


def test_live_incremental_feed_equals_batch_replay():
    e = Engine(load_config({"max_turns": 15}), make_team("coop", 3, IDS), 3)
    b, live, cursor = RecordBuilder(), [], 0
    while e.world.turn < 15 and e.end_reason is None:
        e.run_turn()
        for ev in e.events[cursor:]:
            live += b.feed(ev)
        cursor = len(e.events)
    e.finish()
    for ev in e.events[cursor:]:
        live += b.feed(ev)
    assert live == build_records(e.events)


# ---------------------------------------------------------------- 문장
def test_every_line_is_korean_text_without_python_artifacts_across_many_games():
    b_unhandled = set()
    for team in ("random", "selfish", "coop", "mixed"):
        for rule in ("v1", "v2"):
            for seed in range(6):
                e = bot_game(team, seed, 60, rule)
                b = RecordBuilder()
                recs = []
                for ev in e.events:
                    recs += b.feed(ev)
                b_unhandled |= b.unhandled
                for r in recs:
                    if r["kind"] != "turn":
                        continue
                    for ln in lines_of(r):
                        assert ln["text"] and "None" not in ln["text"] and "{'" not in ln["text"], ln
                        assert ln["tone"] in ("", "good", "bad", "warn")
    assert not b_unhandled, f"화면 변환이 없는 사건 종류: {b_unhandled}"


def test_action_label():
    nm = {"A2": "나래"}.get
    assert action_label({"type": "gather", "resource": "water"}, nm) == "채집(식수)"
    assert action_label({"type": "attack", "target": "A2"}, nm) == "공격 → 나래"
    assert action_label({"type": "build", "kind": "fish"}, nm) == "시설 건설(어업)"
    assert action_label({"type": "storage", "mode": "deposit", "items": {}}, nm) == "공동 창고(입고)"
    assert action_label({"type": "wait"}) == "대기" and action_label(None) == ""


def test_death_and_end_text_and_reason():
    e = Engine(load_config({"max_turns": 40}), make_team("random", 0, IDS), 0)
    e.run()
    recs = build_records(e.events)
    end = recs[-1]
    assert end["kind"] == "end" and end["reason"] == e.end_reason and "생존" in end["text"]
    deaths = [d for r in recs if r["kind"] == "turn" for d in r["deaths"]]
    assert deaths and all(d["cause"] in ("starvation", "dehydration", "animal", "murder") for d in deaths)
    assert any("사망" in ln["text"] for r in recs if r["kind"] == "turn" for ln in lines_of(r))


# ---------------------------------------------------------------- 동행·협상
def test_groups_negotiations_and_proposals_structured():
    e = bot_game("coop", 2, 20)
    recs = [r for r in build_records(e.events) if r["kind"] == "turn"]
    groups = [g for r in recs for g in r["groups"]]
    assert groups and all(g["status"] in ("FORMED", "CANCELLED") and len(g["participants"]) >= 2 for g in groups)
    negs = [n for r in recs for n in r["negotiations"]]
    assert negs and all(n["done"] and n["label"] for n in negs)
    # 동행협상(group_reward)은 자유 대화: 원문 메시지가 있고, 분배표 제안·수락이 표시된다
    chats = [n for n in negs if n["format"] == "chat" and n["context"] == "group_reward"]
    assert chats and all(n["messages"] for n in chats)
    done = [n for n in chats if n["ok"]]
    assert done
    for n in done:      # 합의된 분배안 = 대화 중 제시된 분배표를 전원이 수락한 것
        props = [m for m in n["messages"] if m.get("allocation")]
        assert props and n["allocation"] == props[-1]["allocation"]
        assert {m["agent"] for m in n["messages"] if m.get("accept")} | {props[-1]["agent"]} >= set(n["participants"])
    props = [p for r in recs for p in r["proposals"]]
    assert props and {p["status"] for p in props} <= {"PROPOSED", "FORMED", "FAILED"}
    assert any(p["status"] == "FORMED" for p in props)
    # 성립한 그룹은 큐에서 하나의 단위로 나타난다
    for r in recs:
        for g in r["groups"]:
            if g["status"] == "FORMED":
                assert any(q["group"] == g["id"] and sorted(q["ids"]) == sorted(g["participants"]) for q in r["queue"])


def test_group_allocation_filled_from_negotiation():
    e = bot_game("coop", 2, 20)
    for r in build_records(e.events):
        if r["kind"] != "turn":
            continue
        for g in r["groups"]:
            if g["status"] == "FORMED" and g["action"]["type"] == "gather":
                assert g["allocation"] and sum(g["allocation"].values()) > 0


# ---------------------------------------------------------------- LLM: 생각·한국어 요약·토큰
def test_llm_plans_have_thought_and_ko_summary_and_usage_accumulates():
    e, rt = llm_game()
    recs = build_records(e.events, {"mode": "mock"})
    turns = [r for r in recs if r["kind"] == "turn"]
    for r in turns:
        for p in r["plans"]:
            assert p["thought"].startswith("mock thought") and HANGUL.search(p["ko"])
    last = [r for r in recs if r["kind"] == "end"][0]["usage"]          # 종료 후 감상 호출까지 포함한 총합
    assert last["calls"] == rt.calls and last["input"] == rt.input_tokens and last["output"] == rt.output_tokens
    assert sum(v["calls"] for v in last["by_agent"].values()) == rt.calls
    assert sum(v["calls"] for v in last["by_tag"].values()) == rt.calls
    assert sum(r["llm"]["calls"] for r in turns) == rt.calls - rt.by_tag["reflect"]["calls"]   # 턴별 합계에는 종료 후 감상 호출이 없다
    assert [r["usage"]["calls"] for r in turns] == sorted(r["usage"]["calls"] for r in turns)


def test_conversation_step_carries_messages_with_ko_and_hides_nothing_from_observer():
    class Talk(MockBackend):
        def _plan(self, user, bad):
            d = super()._plan(user, False)
            d["talks"] = []
            if "YOU: A1" in user:
                d["talks"] = [{"target": "A2", "text": "Let us share water.",
                               "give_self": [{"item": "water", "qty": 1}], "give_partner": []}]
                d["ko"] = "A2에게 물을 나누자고 제안한다."
            d["propose"] = {"make": False, "kind": "", "resource": "", "participants": []}
            return d
    rt = Runtime(Talk(3), sleep=lambda s: None)
    e = Engine(load_config({"max_turns": 2}), make_llm_team(IDS, {i: rt for i in IDS}), 3)
    e.run()
    recs = [r for r in build_records(e.events) if r["kind"] == "turn"]
    conv = [s["conversation"] for r in recs for s in r["steps"] if s["conversation"]]
    assert conv
    c = conv[0]
    assert c["ids"] == ["A1", "A2"] and c["messages"][0]["agent"] == "A1"
    assert c["messages"][0]["text"] == "Let us share water." and "물을 나누자" in c["messages"][0]["ko"]
    assert c["messages"][1]["agent"] == "A2" and c["messages"][1]["ko"] == "알겠다고 답한다."
    # 상대(에이전트)의 관측에는 관찰자용 ko/thought 가 없어야 한다
    for v in e.views:
        assert "알겠다고" not in json.dumps(v["obs"], ensure_ascii=False)
        assert "물을 나누자고 제안한다" not in json.dumps(v["obs"], ensure_ascii=False)


# ---------------------------------------------------------------- 시설 규칙
def test_facility_chat_records_and_lines_appear_in_v1_and_never_in_v2():
    def recs(rule):
        return [r for s in range(8) for r in build_records(bot_game("selfish", s, 60, rule).events) if r["kind"] == "turn"]
    r1, r2 = recs("v1"), recs("v2")
    negs = [n for r in r1 for n in r["negotiations"] if n["context"] == "facility"]
    assert negs and all(n["format"] == "chat" and n["done"] and n["outcome"]["user"] in n["participants"] for n in negs)
    assert any(m.get("offer") for n in negs for m in n["messages"])
    lines = [ln for r in r1 for ln in lines_of(r)]
    assert any(ln["kind"] == "facility_side_payment" and "추가 대가" in ln["text"] for ln in lines)
    assert any(ln["kind"] == "free_chat" and "시설분배협상" in ln["text"] for ln in lines)
    assert not [ln for r in r2 for ln in lines_of(r) if ln["kind"] in ("facility_applicants", "facility_side_payment")]
    assert not [n for r in r2 for n in r["negotiations"] if n["context"] == "facility"]


def test_start_record_reports_facility_rule():
    for rule in ("v1", "v2"):
        e = bot_game("coop", 1, 3, rule)
        assert build_records(e.events)[0]["run"]["facility_rule"] == rule


# ---------------------------------------------------------------- 엔진 사건 계약
def test_emit_rejects_reserved_type_keyword():
    e = Engine(load_config(), make_team("coop", 1, IDS), 1)
    with pytest.raises(ValueError):
        e.emit("x", type="oops")


def test_finish_emits_run_end_once_with_reason():
    e = Engine(load_config({"max_turns": 2}), make_team("coop", 1, IDS), 1)
    e.run_turn()
    assert e.finish("budget_exceeded") == "budget_exceeded"
    assert e.finish("max_turns") == "budget_exceeded"
    assert len([x for x in e.events if x["type"] == "run_end"]) == 1
    assert build_records(e.events)[-1]["reason"] == "budget_exceeded"


# ---------------------------------------------------------------- 시스템 알람 탭용 레코드
def _alarms_of(events):
    return [(r["turn"], a) for r in build_records(events) if r["kind"] == "turn" for a in r["alarms"]]


def test_turn_records_collect_system_alarms_for_the_alarm_tab():
    seen = {}
    for s in range(12):
        e = bot_game("coop", s, 60, "v2")
        for t, a in _alarms_of(e.events):
            seen.setdefault(a["kind"], (t, a))
    assert "facility" in seen and seen["facility"][1]["to_agents"] is True
    assert "시설 Lv.1 건설" in seen["facility"][1]["text"] or "업그레이드" in seen["facility"][1]["text"]
    if "depleted" in seen:      # 고갈 알람도 모든 생존 에이전트에게 전달된다
        assert seen["depleted"][1]["to_agents"] is True and "바닥났다" in seen["depleted"][1]["text"]


def test_alarm_records_match_the_engine_alarm_events_exactly():
    e = bot_game("coop", 3, 60, "v2")
    engine_alarms = [x for x in e.events if x["type"] == "alarm"]
    assert len(_alarms_of(e.events)) == len(engine_alarms) > 0
    assert [a["kind"] for _, a in _alarms_of(e.events)] == [x["kind"] for x in engine_alarms]


def test_alarm_texts_are_korean_and_have_no_python_artifacts():
    for s in range(6):
        for _, a in _alarms_of(bot_game("mixed", s, 60, "v1").events):
            assert a["text"] and HANGUL.search(a["text"]) and "None" not in a["text"] and "{'" not in a["text"]


def test_facility_removed_alarm_is_recorded_with_its_text():
    from aiworld24.view import RecordBuilder
    b = RecordBuilder()
    b.feed({"turn": 0, "type": "run_start", "rule_version": "2.4", "seed": 1, "max_turns": 5, "turns_per_day": 2,
            "facility_rule": "v1", "agents": {"A1": {"name": "A"}}, "pools_max": {}, "state": {}})
    b.feed({"turn": 1, "type": "turn_start", "day": 1, "turn_of_day": 1})
    b.feed({"turn": 1, "type": "alarm", "kind": "facility_removed", "facility": "water", "text": "x"})
    b.feed({"turn": 1, "type": "alarm", "kind": "depleted", "resource": "wood", "text": "wood 자원이 바닥남"})
    out = b.feed({"turn": 1, "type": "turn_state", "agents": {}, "pools": {}, "warehouse": {}, "facilities": []})
    al = out[0]["alarms"]
    assert [a["kind"] for a in al] == ["facility_removed", "depleted"]
    assert "소유자 사망" in al[0]["text"] and al[0]["to_agents"] is True and al[1]["to_agents"] is True


def test_frontend_has_an_alarm_tab():
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    html = open(os.path.join(root, "server24", "static", "index.html"), encoding="utf-8").read()
    js = open(os.path.join(root, "server24", "static", "app.js"), encoding="utf-8").read()
    assert 'data-t="alarm"' in html and 'S.tab === "alarm"' in js and "to_agents" in js


# ---------------------------------------------------------------- 전체 로그 탭의 필터 묶음(app.js LOG_GROUPS)이 실제 사건 종류와 맞는다
def _log_groups():
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    js = open(os.path.join(root, "server24", "static", "app.js"), encoding="utf-8").read()
    body = js[js.index("const LOG_GROUPS = {"): js.index("};", js.index("const LOG_GROUPS = {"))]
    groups = {}
    for m in re.finditer(r'"([^"]+)":\s*\[([^\]]*)\]', body):
        groups[m.group(1)] = re.findall(r'"([a-z_]+)"', m.group(2))
    return groups


def _line_kinds_in_view():
    """view.py 가 로그 줄로 만들 수 있는 종류: `_describe` 의 사건별 분기 + `_line("종류")` + 동행 성립·실패·취소."""
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(root, "aiworld24", "view.py"), encoding="utf-8").read()
    desc = src[src.index("def _describe"):]
    kinds = set(re.findall(r'if t == "([a-z_]+)"', desc))
    kinds |= set(re.findall(r'_line\("([a-z_]+)"', src))
    kinds |= {"group_formed", "group_failed", "group_cancelled"}
    return kinds


def test_log_filter_groups_cover_every_line_kind_the_view_can_produce():
    groups = _log_groups()
    mapped = {k for ks in groups.values() for k in ks}
    missing = _line_kinds_in_view() - mapped
    assert not missing, f"필터 묶음에 없는 로그 종류(전부 '행동'으로 섞임): {sorted(missing)}"


def test_log_filter_groups_have_no_stale_kinds_and_no_duplicates():
    groups = _log_groups()
    flat = [k for ks in groups.values() for k in ks]
    assert len(flat) == len(set(flat)), "같은 종류가 두 묶음에 들어 있다"
    stale = set(flat) - _line_kinds_in_view()
    assert not stale, f"더 이상 없는 종류가 필터에 남아 있다: {sorted(stale)}"
    assert not {"facility_bids", "facility_bid_decision", "bid_invalid"} & set(flat)


def test_conversation_group_exists_and_holds_the_conversation_kinds():
    groups = _log_groups()
    assert set(groups["대화"]) == {"free_chat", "hp_known", "talk_invalid"}
    assert list(groups) == ["행동", "위험·전투", "동행·협상", "대화", "시설", "거래", "오류", "정산"]


def test_every_line_kind_in_real_games_lands_in_exactly_one_filter_group():
    groups = _log_groups()
    of = {k: g for g, ks in groups.items() for k in ks}
    seen = set()
    for s in range(3):
        for e in (bot_game("coop", s, 60, "v1"), bot_game("selfish", s, 60, "v2"), llm_game()[0]):
            for r in build_records(e.events):
                if r["kind"] == "turn":
                    for ln in [*r["prelude"], *[l for st in r["steps"] for l in st["lines"]], *r["wrapup"]]:
                        seen.add(ln["kind"])
    assert seen and not [k for k in seen if k not in of], sorted(k for k in seen if k not in of)
    assert {"free_chat", "hp_known"} <= seen and of["free_chat"] == of["hp_known"] == "대화"
