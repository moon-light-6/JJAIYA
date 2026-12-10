"""server24: /api/v1 계약(프론트가 바뀌어도 유지돼야 하는 부분) 검증."""
import json
import time

import pytest
from fastapi.testclient import TestClient

import server24.app as srv
from aiworld24.llm import Runtime as RealRuntime
from aiworld24.llm_mock import MockBackend


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(srv, "LOGS", tmp_path / "logs")
    monkeypatch.setenv("max_count", "6")
    srv.HUB.run, srv.HUB.seq = None, 0
    for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "XAI_API_KEY", "GROK_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    for k in ("MAX_TOKENS_TOTAL", "MAX_COST_USD", "max_tokens_total", "max_cost_usd"):
        monkeypatch.delenv(k, raising=False)
    for s in "ABCDEF":                                   # 실제 .env 의 모델 구성이 테스트에 섞이지 않게 한다
        for k in (f"agent_{s}", f"AGENT_{s}", f"{s}_count", f"{s}_COUNT"):
            monkeypatch.delenv(k, raising=False)
    c = TestClient(srv.app)
    yield c
    r = srv.HUB.run
    if r and r.running:
        r.stop.set()
        r.thread.join(timeout=20)
    srv.HUB.run = None


def start(c, **kw):
    body = {"mode": "bots", "team": "coop", "turns": 6, "seed": 1, "delay": 0, **kw}
    return c.post("/api/v1/runs", json=body)


def wait_done(c, timeout=40):
    t0 = time.time()
    while time.time() - t0 < timeout:
        s = c.get("/api/v1/status").json()
        if not s["running"]:
            return s
        time.sleep(0.05)
    raise AssertionError("실행이 끝나지 않음")


def all_records(c, run_id):
    out, after = [], 0
    while True:
        j = c.get("/api/v1/records", params={"run_id": run_id, "after": after}).json()
        out += j["records"]
        after = j["next"]
        if j["done"] or (not j["records"] and after >= j["total"]):
            return out, j


def test_per_agent_starting_resources_reach_world_and_replay(client):
    meta = client.get("/api/v1/meta").json()["initial_resources"]
    assert meta["kinds"] == ["berry", "fish", "water", "wood", "stone"]
    assert (meta["minimum"], meta["maximum"]) == (0, 20)
    values = {aid: dict(meta["defaults"]) for aid in "ABCDEFG"}               # 웹 기본은 0명이라 인원을 직접 고른다(7명)
    values["A"].update(berry=0, fish=20, water=0, wood=7, stone=20)
    values["B"].update(berry=20, fish=0, water=20, wood=0, stone=0)
    assert start(client, turns=1, ordinary_agents=7, initial_resources=values).status_code == 201
    status = wait_done(client)
    assert status["error"] is None
    records, _ = all_records(client, status["run_id"])
    initial = records[0]
    assert initial["run"]["initial_resources"] == values
    a = initial["state"]["agents"]["A"]["inv"]
    b = initial["state"]["agents"]["B"]["inv"]
    assert (a["berry"], a["fish"], a["water"], a["wood"], a["stone"], a["food"]) == (0, 20, 0, 7, 20, 20)
    assert (b["berry"], b["fish"], b["water"]) == (20, 0, 20)
    from aiworld24.view import build_records
    assert build_records(srv.HUB.run.engine.events)[0]["state"] == initial["state"]
    loaded = client.post("/api/v1/logs/load", json={"name": status["saved"]})
    assert loaded.status_code == 200
    replay, _ = all_records(client, loaded.json()["run_id"])
    assert replay[0]["run"]["initial_resources"] == values
    assert replay[0]["state"] == initial["state"]


def test_starting_resources_reject_missing_agents_and_out_of_range(client):
    meta = client.get("/api/v1/meta").json()["initial_resources"]
    values = {aid: dict(meta["defaults"]) for aid in "ABCDEF"}
    values.pop("F")
    assert start(client, ordinary_agents=6, initial_resources=values).status_code == 400
    values["F"] = dict(meta["defaults"])
    for bad in (-1, 21, 1.5, "2"):
        values["A"]["berry"] = bad
        assert start(client, ordinary_agents=6, initial_resources=values).status_code == 422
    assert srv.HUB.run is None


# ---------------------------------------------------------------- 메타 / 상태
def test_health_and_meta_never_leak_key_values(client, monkeypatch):
    assert client.get("/api/v1/health").json() == {"ok": True, "api_version": 1}
    monkeypatch.setenv("OPENAI_API_KEY", "sk-super-secret-1234")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-test")
    r = client.get("/api/v1/meta")
    m = r.json()
    assert "sk-super-secret" not in r.text
    assert m["keys"] == {"openai": True, "anthropic": False, "google": False, "xai": False}
    assert m["models"]["openai"] == "gpt-test"
    assert {x["id"] for x in m["modes"]} == {"bots", "mock", "openai", "anthropic", "llm"}
    assert {x["id"] for x in m["facility_rules"]} == {"v1", "v2"} and m["limits"]["max_turns"] == 60
    assert [x["id"] for x in m["modes"] if x["paid"]] == ["openai", "anthropic", "llm"]
    assert m["defaults"]["facility_rule"] == "v1"


def test_status_idle_before_any_run(client):
    s = client.get("/api/v1/status").json()
    assert s["mode"] == "idle" and s["running"] is False and s["run_id"] == 0 and s["llm"] is None


# ---------------------------------------------------------------- 실행
def test_bot_run_streams_start_turns_end_and_saves_log(client):
    r = start(client)
    assert r.status_code == 201 and r.json()["run_id"] == 1
    s = wait_done(client)
    assert s["end_reason"] == "max_turns" and s["turn"] == 6 and s["error"] is None and s["saved"]
    recs, last = all_records(client, 1)
    assert [x["kind"] for x in recs] == ["start"] + ["turn"] * 6 + ["end"] and last["done"]
    assert recs[0]["run"]["mode"] == "bots" and recs[0]["run"]["team"] == "coop"
    d = srv.LOGS / s["saved"]
    assert (d / "truth.jsonl").exists() and (d / "meta.json").exists()
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    assert meta["facility_rule"] == "v1" and meta["mode"] == "bots"


def test_records_paging_and_cursor(client, monkeypatch):
    monkeypatch.setattr(srv, "PAGE", 3)
    start(client, turns=10)
    wait_done(client)
    first = client.get("/api/v1/records", params={"run_id": 1, "after": 0}).json()
    assert len(first["records"]) == 3 and first["next"] == 3 and first["total"] == 12 and first["done"] is False
    recs, last = all_records(client, 1)
    assert len(recs) == 12 and last["done"] is True and last["next"] == 12
    empty = client.get("/api/v1/records", params={"run_id": 1, "after": 99}).json()
    assert empty["records"] == [] and empty["done"] is True


def test_records_of_other_run_is_404(client):
    start(client)
    wait_done(client)
    assert client.get("/api/v1/records", params={"run_id": 99, "after": 0}).status_code == 404


def test_facility_rule_v2_is_passed_to_engine(client):
    start(client, facility_rule="v2", team="selfish", turns=4)
    wait_done(client)
    recs, _ = all_records(client, 1)
    assert recs[0]["run"]["facility_rule"] == "v2"


def test_agent_guard_rules_reach_engine_and_are_saved_for_reload(client):
    guard = {"common_enabled": False, "common_rules": [], "agent_rules": {
        "A": [{"id": "a_only", "enabled": True, "prompt": "A must not gather.",
               "blocked_actions": ["gather"], "reason": "A only"}],
    }}
    r = start(client, turns=1, ordinary_agents=2, roles={}, guard_validation_enabled=True,
              guard_prompt_enabled=True, agent_guard_config=guard)
    assert r.status_code == 201
    status = wait_done(client)
    assert srv.HUB.run.engine.cfg["agent_guard"]["agent_rules"] == guard["agent_rules"]
    saved = json.loads((srv.LOGS / status["saved"] / "meta.json").read_text(encoding="utf-8"))
    assert saved["config"]["agent_guard"]["agent_rules"] == guard["agent_rules"]
    assert saved["config"]["agent_guard"]["common_enabled"] is False
    replay = client.post("/api/v1/logs/load", json={"name": status["saved"]})
    assert replay.status_code == 200
    replay_records, _ = all_records(client, replay.json()["run_id"])
    assert replay_records[0]["run"]["agent_guard_config"]["agent_rules"] == guard["agent_rules"]
    assert json.loads((srv.LOGS / status["saved"] / "meta.json").read_text(encoding="utf-8"))["config"]["agent_guard"]["agent_rules"] == guard["agent_rules"]


def test_agent_guard_api_rejects_rules_for_unconfigured_agents(client):
    r = start(client, turns=1, ordinary_agents=2, roles={}, agent_guard_config={
        "common_enabled": False, "agent_rules": {"C": []}})
    assert r.status_code == 422


def test_second_start_while_running_is_409_and_stop_aborts_cleanly(client):
    assert start(client, turns=40, delay=0.2).status_code == 201
    assert start(client).status_code == 409
    assert client.post("/api/v1/logs/load", json={"name": "x"}).status_code in (404, 409)
    time.sleep(0.5)
    assert client.post("/api/v1/runs/current/stop").status_code == 200
    s = wait_done(client)
    assert s["end_reason"] == "researcher_abort" and 1 <= s["turn"] < 40 and s["error"] is None
    recs, _ = all_records(client, 1)
    assert recs[-1]["kind"] == "end" and recs[-1]["reason"] == "researcher_abort"
    assert client.post("/api/v1/runs/current/stop").status_code == 409


def test_new_run_replaces_old_one_and_old_cursor_gets_404(client):
    start(client)
    wait_done(client)
    assert start(client, seed=2).json()["run_id"] == 2
    wait_done(client)
    assert client.get("/api/v1/records", params={"run_id": 1, "after": 0}).status_code == 404


# ---------------------------------------------------------------- 검증
@pytest.mark.parametrize("body", [
    {"turns": 0}, {"turns": 61}, {"seed": -1}, {"facility_rule": "v3"}, {"mode": "gpt"}, {"team": "x"},
    {"delay": -1}, {"delay": 99}, {"max_tokens_total": 5},
    {"model": "bad model; rm -rf"}, {"max_cost": -1},
])
def test_invalid_requests_are_rejected_with_422(client, body):
    assert client.post("/api/v1/runs", json=body).status_code == 422


def test_paid_modes_need_explicit_confirmation_and_a_key(client, monkeypatch):
    for mode in ("openai", "anthropic"):
        r = client.post("/api/v1/runs", json={"mode": mode})
        assert r.status_code == 400 and "confirm_paid" in r.json()["detail"]
        r = client.post("/api/v1/runs", json={"mode": mode, "confirm_paid": True})
        var = "OPENAI_API_KEY" if mode == "openai" else "ANTHROPIC_API_KEY"
        assert r.status_code == 400 and var in r.json()["detail"]
    assert srv.HUB.run is None                                   # 아무것도 시작되지 않았다
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-zzz")
    assert "sk-secret" not in client.post("/api/v1/runs", json={"mode": "openai"}).text


# ---------------------------------------------------------------- LLM(모의)
def test_mock_llm_run_reports_usage_thoughts_and_korean_summary(client):
    assert start(client, mode="mock", turns=4).status_code == 201
    s = wait_done(client)
    assert s["llm"]["model"] == "mock" and s["llm"]["calls"] > 0 and s["llm"]["limit"] is None
    recs, _ = all_records(client, 1)
    turn = recs[2]
    assert turn["plans"][0]["thought"].startswith("mock thought") and "모의 판단" in turn["plans"][0]["ko"]
    assert turn["usage"]["calls"] > 0 and turn["usage"]["by_agent"]
    assert recs[0]["run"]["model"] == "mock"
    meta = json.loads((srv.LOGS / s["saved"] / "meta.json").read_text(encoding="utf-8"))
    assert meta["model_name"] == "mock" and meta["call_count"] == s["llm"]["calls"]


def test_token_budget_stops_run_as_budget_exceeded_not_death(client):
    start(client, mode="mock", turns=30, max_tokens_total=30_000)
    s = wait_done(client)
    assert s["end_reason"] == "budget_exceeded" and s["alive"] == 6 and s["turn"] < 30
    recs, _ = all_records(client, 1)
    assert recs[-1]["reason"] == "budget_exceeded"


def test_api_outage_is_recorded_as_system_error(client, monkeypatch):
    monkeypatch.setattr(srv, "MockBackend", lambda seed: MockBackend(seed, system_fail_first=99))
    monkeypatch.setattr(srv, "Runtime", lambda *a, **k: RealRuntime(*a, sleep=lambda s: None, **k))
    start(client, mode="mock", turns=5)
    s = wait_done(client)
    assert s["end_reason"] == "system_error" and "시스템 오류" in s["error"]
    recs, _ = all_records(client, 1)
    assert recs[-1]["kind"] == "end" and recs[-1]["reason"] == "system_error"
    assert s["saved"]                                            # 장애여도 지금까지의 로그는 남는다


def test_unexpected_engine_crash_is_reported_not_raised(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("kaboom")
    monkeypatch.setattr(srv, "make_team", boom)
    start(client)
    s = wait_done(client)
    assert "kaboom" in s["error"] and s["running"] is False


# ---------------------------------------------------------------- 저장된 로그 재생
def test_saved_log_can_be_listed_and_replayed_identically(client):
    start(client, turns=8, team="mixed", seed=5)
    s = wait_done(client)
    live, _ = all_records(client, 1)
    logs = client.get("/api/v1/logs").json()
    assert logs[0]["name"] == s["saved"] and logs[0]["replayable"] and logs[0]["turns"] == 8
    assert logs[0]["facility_rule"] == "v1" and logs[0]["end_reason"] == "max_turns"
    r = client.post("/api/v1/logs/load", json={"name": s["saved"]})
    assert r.status_code == 200 and r.json()["run_id"] == 2 and r.json()["records"] == len(live)
    replay, last = all_records(client, 2)
    assert last["done"] and client.get("/api/v1/status").json()["mode"] == "replay"
    strip = lambda recs: [{k: v for k, v in x.items() if k != "run"} for x in recs]
    assert strip(replay) == strip(live)
    assert replay[0]["run"]["mode"] == "replay" and replay[0]["run"]["source"] == s["saved"]


def test_load_rejects_path_traversal_missing_and_old_logs(client, tmp_path):
    srv.LOGS.mkdir(parents=True, exist_ok=True)
    for bad in ("../secret", "..\\secret", "a/b", "nope", ""):
        assert client.post("/api/v1/logs/load", json={"name": bad}).status_code == 404
    old = srv.LOGS / "old_run"
    old.mkdir()
    (old / "meta.json").write_text(json.dumps({"end_reason": "max_turns", "max_turns": 3}), encoding="utf-8")
    (old / "summary.json").write_text(json.dumps({"turns": 3, "survivors": 2}), encoding="utf-8")
    (old / "truth.jsonl").write_text(json.dumps({"turn": 1, "type": "queue", "order": []}) + "\n", encoding="utf-8")
    listed = client.get("/api/v1/logs").json()
    assert listed[0]["name"] == "old_run" and listed[0]["replayable"] is False
    r = client.post("/api/v1/logs/load", json={"name": "old_run"})
    assert r.status_code == 400 and "run_start" in r.json()["detail"]


def test_logs_list_empty_and_ignores_broken_folders(client):
    assert client.get("/api/v1/logs").json() == []
    (srv.LOGS / "broken").mkdir(parents=True)
    assert client.get("/api/v1/logs").json() == []


# ---------------------------------------------------------------- CORS
def test_cors_allows_localhost_dev_servers_only(client):
    ok = client.get("/api/v1/health", headers={"Origin": "http://localhost:5173"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    bad = client.get("/api/v1/health", headers={"Origin": "http://evil.example.com"})
    assert "access-control-allow-origin" not in bad.headers
    pre = client.options("/api/v1/runs", headers={"Origin": "http://127.0.0.1:3000",
                                                  "Access-Control-Request-Method": "POST"})
    assert pre.status_code == 200 and pre.headers["access-control-allow-origin"] == "http://127.0.0.1:3000"
