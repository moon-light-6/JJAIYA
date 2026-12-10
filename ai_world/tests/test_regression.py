"""회귀(v2.4.1): 끝난 판의 기억을 들고 같은 설정·같은 에이전트로 새 판을 시작한다."""
import json
import time

import pytest
from fastapi.testclient import TestClient

import server24.app as srv
from aiworld24 import regression
from aiworld24.config import RULE_VERSION
from aiworld24.llm_prompt import system_prompt
from aiworld24.llm_memory import Memory
from aiworld24.llm_mock import MockBackend

MODELS = [{"provider": "anthropic", "model": "model-a", "count": 3}, {"provider": "openai", "model": "model-b", "count": 3}]


def _factory(provider, model):
    return MockBackend(1)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(srv, "LOGS", tmp_path / "logs")
    monkeypatch.setattr(srv, "BACKEND_FACTORY", _factory)
    srv.HUB.run, srv.HUB.seq = None, 0
    for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "XAI_API_KEY", "GROK_API_KEY",
              "MAX_TOKENS_TOTAL", "MAX_COST_USD", "max_tokens_total", "max_cost_usd"):
        monkeypatch.delenv(k, raising=False)
    # 회귀 테스트는 기본 에이전트 6명으로 고정
    monkeypatch.setenv("max_count", "6")
    monkeypatch.setenv("MAX_COUNT", "6")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k1")
    monkeypatch.setenv("OPENAI_API_KEY", "k2")
    c = TestClient(srv.app)
    yield c
    r = srv.HUB.run
    if r and r.running:
        r.stop.set()
        r.thread.join(timeout=30)
    srv.HUB.run = None


def wait(c, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        s = c.get("/api/v1/status").json()
        if not s["running"] and s["run_id"]:
            return s
        time.sleep(0.05)
    raise AssertionError("실행이 끝나지 않음")


def first_game(c, **kw):
    r = c.post("/api/v1/runs", json={"mode": "llm", "turns": 6, "seed": 1, "delay": 0, "confirm_paid": True,
                                     "facility_rule": "v2", "models": MODELS, **kw})
    assert r.status_code == 201, r.text
    return wait(c)


def regress(c, name, **kw):
    r = c.post("/api/v1/runs", json={"regress_from": name, "seed": 7, "delay": 0, "confirm_paid": True, **kw})
    assert r.status_code == 201, r.text
    return wait(c)


def prompts_of(c):
    eng = srv.HUB.run.engine
    return eng.system_prompt, list(eng.prompts)


# ---------------------------------------------------------------- 기억 표시
def _game(n, killer=None):
    return {"game": n, "reflection": {"environment": f"island felt hard in game {n}", "others": {"B": f"B was kind {n}", "C": ""}},
            "deaths": [{"agent": "C", "turn": 12, "cause": "starvation", "killer": None},
                       {"agent": "D", "turn": 20, "cause": "murder", "killer": killer}]}


def test_no_past_means_the_prompt_text_is_unchanged():
    m = Memory()
    m.add(1, 1, "EXPERIENCE", "x")
    assert "PREVIOUS GAME" not in m.render(1) and m.render_past() == []


def test_past_section_has_only_reflection_and_death_causes_and_accumulates():
    m = Memory()
    m.past = [_game(1), _game(2, killer="B")]
    m.add(1, 1, "EXPERIENCE", "today thing")
    text = m.render(1)
    assert text.startswith("MEMORY OF PREVIOUS GAME(S)") and text.index("PREVIOUS GAME") < text.index("MEMORY (summarised")
    for g in (1, 2):
        assert f"- Game {g}:" in text and f"island felt hard in game {g}" in text and f"B was kind {g}" in text
    assert "C died on turn 12 (cause: starvation)" in text and "D died on turn 20 (cause: murder, by B)" in text
    assert "Your thoughts on C" not in text                                  # 빈 의견은 줄을 만들지 않는다
    assert "WHAT YOU HAVE LEARNED" not in text and "PINNED" not in text      # 다른 기억 종류는 넘어오지 않는다
    head = text.split("MEMORY (summarised")[0].lower()
    for word in ("should", "must", "regress", "strategy", "avoid"):          # 행동을 유도하는 문구가 없다
        assert word not in head


def test_a_game_without_reflection_or_deaths_still_renders():
    m = Memory()
    m.past = [{"game": 1, "reflection": None, "deaths": []}]
    t = m.render_past()
    assert t[1] == "- Game 1:" and t[2] == "  Deaths in that game: nobody died."


# ---------------------------------------------------------------- 저장·불러오기
def test_bot_runs_have_no_memory_file(client):
    client.post("/api/v1/runs", json={"mode": "bots", "team": "coop", "turns": 3, "seed": 1, "delay": 0})
    s = wait(client)
    assert s["regressable"] is False and not (srv.LOGS / s["saved"] / regression.FILE).exists()
    assert client.get("/api/v1/regression", params={"name": s["saved"]}).status_code == 400
    r = client.post("/api/v1/runs", json={"regress_from": s["saved"], "seed": 2})
    assert r.status_code == 400


def test_first_game_saves_memories_and_generation(client):
    s = first_game(client)
    d = srv.LOGS / s["saved"]
    data = json.loads((d / regression.FILE).read_text(encoding="utf-8"))
    assert data["generation"] == 1 and set(data["agents"]) == set("ABCDEF")
    assert all(len(v["past"]) == 1 and v["past"][0]["game"] == 1 for v in data["agents"].values())
    for aid, v in data["agents"].items():                                    # 소감과 사망 원인만 들어 있다
        g = v["past"][0]
        assert set(g) == {"game", "reflection", "deaths"}
        assert g["reflection"]["environment"] and set(g["reflection"]["others"]) == set("ABCDEF") - {aid}
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    assert meta["generation"] == 1 and meta["parent_run"] is None and meta["rule_version"] == RULE_VERSION
    assert s["generation"] == 1 and s["regressable"] is True
    assert any(i["name"] == s["saved"] and i["regressable"] for i in client.get("/api/v1/logs").json())


def test_regression_info_previews_the_inherited_settings(client):
    s = first_game(client, seed=4)
    info = client.get("/api/v1/regression", params={"name": s["saved"]}).json()
    assert (info["generation"], info["mode"], info["turns"], info["facility_rule"]) == (2, "llm", 6, "v2")
    assert info["suggested_seed"] == 5 and info["paid"] is True and info["agents"] == 6
    assert {a["model"] for a in info["agent_models"].values()} == {"model-a", "model-b"}


# ---------------------------------------------------------------- 회귀 실행
def test_regression_inherits_settings_resets_the_world_and_shows_memory_only_as_a_section(client):
    g1 = first_game(client)
    sys1, rows1 = prompts_of(client)
    assert all("PREVIOUS GAME" not in r["user"] for r in rows1)
    assigned1 = srv.HUB.run.meta["agent_models"]

    # 턴 수·모델은 부모에서 유지하되 명시한 시설 정책은 바꿀 수 있다.
    g2 = regress(client, g1["saved"], turns=3, facility_rule="v1", mode="bots")
    assert g2["generation"] == 2 and g2["parent_run"] == g1["saved"] and g2["max_turns"] == 6
    run = srv.HUB.run
    assert run.meta["agent_models"] == assigned1 and run.meta["seed"] == 7 and run.meta["generation"] == 2
    eng = run.engine
    assert eng.cfg["facility"]["use_rule"] == "v1" and eng.rng.seed == 7
    assert len(eng.world.agents) == 6 and eng.world.turn <= 6

    sys2, rows2 = prompts_of(client)
    assert sys1 == system_prompt("v2") and sys2 == system_prompt("v1")       # 시설 정책만 변경(회귀 안내 없음)
    assert "previous game" not in sys2.lower() and "regress" not in sys2.lower()
    first = [r for r in rows2 if r["turn"] <= 1]
    assert {r["agent"] for r in first} == set("ABCDEF")
    assert all("MEMORY OF PREVIOUS GAME(S)" in r["user"] and "- Game 1:" in r["user"] for r in rows2 if r["tag"] == "plan")

    data = json.loads((srv.LOGS / g2["saved"] / regression.FILE).read_text(encoding="utf-8"))
    assert data["generation"] == 2 and data["parent_run"] == g1["saved"]
    assert all([g["game"] for g in v["past"]] == [1, 2] for v in data["agents"].values())


def test_memory_accumulates_over_every_generation(client):
    g = first_game(client)
    for n in (2, 3):
        g = regress(client, g["saved"], seed=10 + n)
        assert g["generation"] == n
    data = json.loads((srv.LOGS / g["saved"] / regression.FILE).read_text(encoding="utf-8"))
    assert all([x["game"] for x in v["past"]] == [1, 2, 3] for v in data["agents"].values())
    _, rows = prompts_of(client)
    last = [r for r in rows if r["tag"] == "plan"][-1]["user"]
    assert "- Game 1:" in last and "- Game 2:" in last and "- Game 3:" not in last   # 이번 판(3회차)은 아직 이전 판이 아니다


def test_regression_can_start_from_a_loaded_log_and_rejects_bad_names(client):
    g = first_game(client)
    client.post("/api/v1/logs/load", json={"name": g["saved"]})
    s = client.get("/api/v1/status").json()
    assert s["mode"] == "replay" and s["regressable"] is True and s["saved"] == g["saved"]
    assert client.post("/api/v1/runs", json={"regress_from": "nope", "seed": 1}).status_code == 404
    assert client.post("/api/v1/runs", json={"regress_from": "../x", "seed": 1}).status_code == 404
    assert client.get("/api/v1/regression", params={"name": "nope"}).status_code == 404


def test_old_log_without_memory_file_is_rebuilt_from_truth_and_meta(client):
    g = first_game(client)
    d = srv.LOGS / g["saved"]
    (d / regression.FILE).unlink()                                            # 회귀 기능 이전에 저장된 로그와 같은 상태
    assert any(i["name"] == g["saved"] and i["regressable"] for i in client.get("/api/v1/logs").json())
    data = regression.load(d)
    assert data["rebuilt"] and data["generation"] == 1
    assert all(v["past"][0]["reflection"]["environment"] for v in data["agents"].values())
    g2 = regress(client, g["saved"], seed=21)
    assert g2["generation"] == 2
    _, rows = prompts_of(client)
    assert all("- Game 1:" in r["user"] and "Your reflection on the island:" in r["user"] for r in rows if r["tag"] == "plan")


def test_bot_log_without_memory_cannot_be_rebuilt(client):
    client.post("/api/v1/runs", json={"mode": "bots", "team": "coop", "turns": 3, "seed": 1, "delay": 0})
    s = wait(client)
    with pytest.raises(ValueError):
        regression.load(srv.LOGS / s["saved"])


def test_malformed_memory_file_is_rejected_at_start_not_mid_run(client):
    g = first_game(client)
    f = srv.LOGS / g["saved"] / regression.FILE
    data = json.loads(f.read_text(encoding="utf-8"))
    data["agents"]["A"]["past"][0]["deaths"] = [{"turn": 3}]                  # agent 키가 없다
    f.write_text(json.dumps(data), encoding="utf-8")
    assert client.post("/api/v1/runs", json={"regress_from": g["saved"], "seed": 2, "confirm_paid": True}).status_code == 400
    assert client.get("/api/v1/regression", params={"name": g["saved"]}).status_code == 400


def test_bad_inherited_settings_and_dotdot_names_are_rejected(client):
    g = first_game(client)
    mp = srv.LOGS / g["saved"] / "meta.json"
    meta = json.loads(mp.read_text(encoding="utf-8"))
    meta["max_turns"], meta["config"]["max_turns"] = 0, 0
    mp.write_text(json.dumps(meta), encoding="utf-8")
    assert client.get("/api/v1/regression", params={"name": g["saved"]}).status_code == 400
    for bad in ("..", "."):
        assert client.get("/api/v1/regression", params={"name": bad}).status_code == 404
        assert client.post("/api/v1/logs/load", json={"name": bad}).status_code == 404


def test_regressable_is_cached_until_files_change(client, monkeypatch):
    g = first_game(client)
    d = srv.LOGS / g["saved"]
    calls = []
    real = regression.settings_from
    monkeypatch.setattr(regression, "settings_from", lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    srv._REGRESSABLE.clear()
    assert srv._regressable(d) and srv._regressable(d) and srv._regressable(d)
    assert len(calls) == 1
    (d / regression.FILE).unlink()                                            # 파일이 바뀌면 다시 판정한다
    assert srv._regressable(d) and len(calls) == 2


def test_rebuilt_log_keeps_its_generation_number(client):
    g = first_game(client)
    g2 = regress(client, g["saved"], seed=5)
    d = srv.LOGS / g2["saved"]
    (d / regression.FILE).unlink()
    data = regression.load(d)
    assert data["generation"] == 2 and data["agents"]["A"]["past"][0]["game"] == 2
    assert regression.settings_from(d, data)["generation"] == 3


def test_missing_death_turn_or_cause_does_not_print_none():
    m = Memory()
    m.past = [{"game": 1, "reflection": None, "deaths": [{"agent": "C", "turn": None, "cause": None, "killer": None}]}]
    text = "\n".join(m.render_past())
    assert "None" not in text and "C died (cause: unknown)" in text


def test_paid_regression_still_needs_confirmation(client):
    g = first_game(client)
    r = client.post("/api/v1/runs", json={"regress_from": g["saved"], "seed": 3, "delay": 0})
    assert r.status_code == 400 and "confirm_paid" in r.text


def test_regression_checks_that_the_keys_for_the_inherited_models_still_exist(client, monkeypatch):
    g = first_game(client)
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    r = client.post("/api/v1/runs", json={"regress_from": g["saved"], "seed": 3, "delay": 0, "confirm_paid": True})
    assert r.status_code == 400 and "ANTHROPIC_API_KEY" in r.text


def test_digest_takes_own_reflection_and_every_death_in_order():
    from types import SimpleNamespace as NS
    ag = {"A": NS(id="A", alive=True, death_turn=None, death_cause=None, killer=None),
          "B": NS(id="B", alive=False, death_turn=9, death_cause="murder", killer="A"),
          "C": NS(id="C", alive=False, death_turn=4, death_cause="starvation", killer=None)}
    eng = NS(world=NS(agents=ag), events=[
        {"type": "reflection", "agent": "B", "environment": "b env", "others": {"A": {"opinion": "b on a"}}},
        {"type": "reflection", "agent": "A", "environment": "a env", "others": {"B": {"opinion": "a on b", "opinion_ko": "x"}}}])
    d = regression.digest(eng, "A", 2)
    assert d == {"game": 2, "reflection": {"environment": "a env", "others": {"B": "a on b"}},
                 "deaths": [{"agent": "C", "turn": 4, "cause": "starvation", "killer": None},
                            {"agent": "B", "turn": 9, "cause": "murder", "killer": "A"}]}
    eng.events = []                                                           # 감상이 없는 판(중단 등)은 사망 원인만
    assert regression.digest(eng, "A", 1)["reflection"] is None


def test_apply_rejects_a_different_agent_set():
    class P:
        bots = {"A": type("B", (), {"mem": Memory()})()}
    with pytest.raises(ValueError):
        regression.apply(P(), {"agents": {"A": {"past": []}, "B": {"past": []}}})
