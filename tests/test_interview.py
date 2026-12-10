"""끝난 판의 인터뷰(v2.4.2): 에이전트 한 명 또는 전체에게 질문한다. 질문·답은 기억·회귀로 넘어가지 않는다."""
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

import server24.app as srv
from aiworld24 import interview as iv_mod
from aiworld24 import regression
from aiworld24.llm_backends import Result
from aiworld24.llm_mock import MockBackend
from aiworld24.llm_prompt import system_prompt

MODELS = [{"provider": "anthropic", "model": "model-a", "count": 3}, {"provider": "openai", "model": "model-b", "count": 3}]


class AskMock(MockBackend):
    """게임 호출은 모의 백엔드처럼, 인터뷰 호출은 프롬프트를 기록하고 정해진 답을 낸다."""

    def __init__(self, seed, model):
        super().__init__(seed, model=model)
        self.asked: list[tuple[str, str]] = []

    def complete(self, system, user, schema):
        if schema is iv_mod.SCHEMA:
            self.asked.append((system, user))
            n = len(self.asked)
            return Result(json.dumps({"answer": f"{self.model} 답변 {n}"}, ensure_ascii=False), 1000, 50, "end", f"ask-{n}")
        return super().complete(system, user, schema)


BACKENDS: dict[str, AskMock] = {}


def _factory(provider, model):
    return BACKENDS.setdefault(model, AskMock(1, model))


@pytest.fixture()
def client(tmp_path, monkeypatch):
    BACKENDS.clear()
    monkeypatch.setattr(srv, "LOGS", tmp_path / "logs")
    monkeypatch.setattr(srv, "BACKEND_FACTORY", _factory)
    srv.HUB.run, srv.HUB.seq = None, 0
    for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "XAI_API_KEY", "GROK_API_KEY",
              "MAX_TOKENS_TOTAL", "MAX_COST_USD", "max_tokens_total", "max_cost_usd"):
        monkeypatch.delenv(k, raising=False)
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


def game(c, **kw):
    r = c.post("/api/v1/runs", json={"mode": "llm", "turns": 6, "seed": 1, "delay": 0, "confirm_paid": True,
                                     "facility_rule": "v2", "models": MODELS, **kw})
    assert r.status_code == 201, r.text
    return wait(c)


def ask(c, target, question):
    return c.post("/api/v1/interview", json={"target": target, "question": question})


# ---------------------------------------------------------------- 사용 가능 여부
def test_available_after_llm_game(client):
    s = game(client)
    assert s["interview"] is True
    d = client.get("/api/v1/interview").json()
    assert [a["id"] for a in d["agents"]] == list("ABCDEF") and d["records"] == []
    assert {a["model"] for a in d["agents"]} == {"model-a", "model-b"}


def test_not_available_while_running_or_before_any_run(client):
    assert client.get("/api/v1/interview").status_code == 409
    assert client.get("/api/v1/status").json().get("interview") in (None, False)


def test_not_available_for_bots_and_mock_and_loaded_logs(client):
    r = client.post("/api/v1/runs", json={"mode": "bots", "team": "mixed", "turns": 4, "seed": 1, "delay": 0})
    assert r.status_code == 201
    assert wait(client)["interview"] is False
    assert client.get("/api/v1/interview").status_code == 409
    r = client.post("/api/v1/runs", json={"mode": "mock", "turns": 4, "seed": 1, "delay": 0, "confirm_paid": True})
    assert r.status_code == 201, r.text
    assert wait(client)["interview"] is False
    # 저장된 옛 로그를 불러온 화면은 질문할 수 없다(에이전트의 게임 중 기억 전체가 로그에 없다)
    s = game(client)
    assert client.post("/api/v1/logs/load", json={"name": s["saved"]}).status_code in (200, 201)
    assert client.get("/api/v1/status").json()["interview"] is False
    assert client.get("/api/v1/interview").status_code == 409


# ---------------------------------------------------------------- 한 명에게 묻기
def test_ask_one_agent_prompt_and_answer(client):
    game(client)
    run = srv.HUB.run
    r = ask(client, "A", "왜 시설을 지었나요?")
    assert r.status_code == 200
    rec = r.json()["records"]
    assert len(rec) == 1 and rec[0]["agent"] == "A" and rec[0]["target"] == "A" and not rec[0]["error"]
    assert rec[0]["answer"].endswith("답변 1") and rec[0]["model"] == "model-a"
    system, user = BACKENDS["model-a"].asked[-1]
    assert system == system_prompt("v2")                                   # 게임과 같은 규칙 설명
    assert "THE GAME HAS ENDED" in user and "FULL PERSONAL JOURNAL" in user      # 자기 개인 기억 전체
    assert "QUESTION: 왜 시설을 지었나요?" in user
    assert "Earlier in this interview" not in user and "every survivor separately" not in user
    assert run.interview.history["A"] == [("왜 시설을 지었나요?", rec[0]["answer"])]


def test_follow_up_sees_earlier_questions_of_same_agent_only(client):
    game(client)
    ask(client, "A", "첫 질문")
    ask(client, "B", "B에게만 한 질문")
    r = ask(client, "A", "이어지는 질문")
    assert r.status_code == 200
    user = BACKENDS["model-a"].asked[-1][1]
    assert "Earlier in this interview" in user and "Q: 첫 질문" in user and "model-a 답변 1" in user
    assert "B에게만 한 질문" not in user


def test_dead_agent_can_answer(client):
    game(client)
    run = srv.HUB.run
    a = run.engine.world.agents["C"]
    a.alive, a.death_turn = False, 3                                        # 이미 끝난 판이라 상태만 바꿔 확인
    assert any(x["id"] == "C" and not x["alive"] for x in client.get("/api/v1/interview").json()["agents"])
    ask(client, "C", "무슨 일이 있었나요?")
    assert "You died on turn 3" in BACKENDS["model-a"].asked[-1][1]


# ---------------------------------------------------------------- 전체에게 묻기
def test_ask_all_each_answers_separately(client):
    game(client)
    r = ask(client, "all", "이 섬에서 가장 힘든 점은?")
    assert r.status_code == 200
    rec = r.json()["records"]
    assert [x["agent"] for x in rec] == list("ABCDEF") and all(x["target"] == "all" and not x["error"] for x in rec)
    assert len({x["id"] for x in rec}) == 6 and len({x["time"] for x in rec}) == 1
    for model in ("model-a", "model-b"):
        for _system, user in BACKENDS[model].asked:
            assert "every survivor separately" in user and "QUESTION: 이 섬에서 가장 힘든 점은?" in user
    # 각자의 질문 기록에는 전체 질문과 자기 답만 남는다
    run = srv.HUB.run
    assert run.interview.history["D"] == [("이 섬에서 가장 힘든 점은?", next(x["answer"] for x in rec if x["agent"] == "D"))]
    ask(client, "D", "더 설명해 주세요")
    assert "Q: 이 섬에서 가장 힘든 점은?" in BACKENDS["model-b"].asked[-1][1]


def test_all_runs_in_parallel_threads(client):
    game(client)
    seen = set()
    orig = AskMock.complete

    def spy(self, system, user, schema):
        if schema is iv_mod.SCHEMA:
            seen.add(threading.get_ident())
            time.sleep(0.05)
        return orig(self, system, user, schema)
    AskMock.complete = spy
    try:
        assert ask(client, "all", "질문").status_code == 200
    finally:
        AskMock.complete = orig
    assert len(seen) > 1


# ---------------------------------------------------------------- 검증·오류
def test_validation_errors(client):
    game(client)
    assert ask(client, "Z", "질문").status_code == 400
    assert ask(client, "A", "   ").status_code in (400, 422)
    assert ask(client, "A", "").status_code == 422
    assert ask(client, "A", "x" * 1001).status_code == 422
    assert client.get("/api/v1/interview").json()["records"] == []          # 거절된 질문은 기록되지 않는다


def test_busy_returns_409(client):
    game(client)
    srv.HUB.run.interview._busy.acquire()
    try:
        assert ask(client, "A", "질문").status_code == 409
    finally:
        srv.HUB.run.interview._busy.release()


def test_failed_agent_shows_error_and_is_not_added_to_history(client):
    game(client)

    class Boom:
        model = "model-b"

        def complete(self, system, user, schema):
            raise ValueError("boom")
    run = srv.HUB.run
    for rt in run.rts:
        if rt.model == "model-b":
            rt.backend = Boom()
    rec = ask(client, "all", "질문").json()["records"]
    by = {x["agent"]: x for x in rec}
    assert not by["A"]["error"] and by["A"]["answer"]
    assert "ValueError" in by["D"]["error"] and by["D"]["answer"] == ""
    assert run.interview.history["D"] == [] and len(run.interview.history["A"]) == 1


def test_empty_answer_is_an_error(client):
    game(client)
    orig = AskMock.complete
    AskMock.complete = lambda self, s, u, sc: (Result('{"answer": "  "}', 10, 1, "end") if sc is iv_mod.SCHEMA else orig(self, s, u, sc))
    try:
        rec = ask(client, "A", "질문").json()["records"]
    finally:
        AskMock.complete = orig
    assert "빈 답변" in rec[0]["error"]


# ---------------------------------------------------------------- 게임·집계와 분리
def test_game_state_and_token_totals_untouched(client):
    game(client)
    run = srv.HUB.run
    eng, bots = run.engine, run.interview.bots
    before_events = len(eng.events)
    before_mem = {a: (list(b.mem.entries), dict(b.mem.knowledge), list(b.mem.past)) for a, b in bots.items()}
    llm_before = run.status()["llm"]
    out = ask(client, "all", "질문").json()
    assert len(eng.events) == before_events                                  # 엔진 이벤트가 늘지 않는다
    assert {a: (list(b.mem.entries), dict(b.mem.knowledge), list(b.mem.past)) for a, b in bots.items()} == before_mem
    llm_after = run.status()["llm"]
    assert llm_after["calls"] == llm_before["calls"] and llm_after["input"] == llm_before["input"]
    assert out["usage"]["calls"] == 6 and out["usage"]["input"] == 6000 and out["usage"]["output"] == 300
    assert out["usage"]["cost"] >= 0


# ---------------------------------------------------------------- 기록 파일
def test_interviews_jsonl_written_next_to_the_log(client):
    s = game(client)
    ask(client, "A", "첫 질문")
    ask(client, "all", "둘째 질문")
    rows = [json.loads(x) for x in (srv.LOGS / s["saved"] / iv_mod.FILE).read_text(encoding="utf-8").splitlines()]
    assert [r["target"] for r in rows] == ["A"] + ["all"] * 6 and [r["id"] for r in rows] == list(range(1, 8))
    assert rows[0]["question"] == "첫 질문" and rows[1]["agent"] == "A"


# ---------------------------------------------------------------- 회귀로 넘어가지 않는다
def test_questions_and_answers_never_reach_regression_memory(client):
    s = game(client)
    folder = srv.LOGS / s["saved"]
    mem_before = (folder / regression.FILE).read_text(encoding="utf-8")
    secret_q = "비밀질문ZXQ"
    answers = [x["answer"] for x in ask(client, "all", secret_q).json()["records"]] + \
              [x["answer"] for x in ask(client, "B", secret_q + "2").json()["records"]]
    assert (folder / regression.FILE).read_text(encoding="utf-8") == mem_before     # 회귀 기억 파일은 그대로
    assert secret_q not in mem_before
    data = regression.load(folder)                                                  # 회귀가 읽는 값에도 없다
    blob = json.dumps(data, ensure_ascii=False)
    assert secret_q not in blob and not any(a in blob for a in answers)
    # 이 판에서 회귀한 새 판의 프롬프트에도 질문·답이 없다
    r = client.post("/api/v1/runs", json={"regress_from": s["saved"], "seed": 7, "delay": 0, "confirm_paid": True})
    assert r.status_code == 201, r.text
    s2 = wait(client)
    eng = srv.HUB.run.engine
    text = eng.system_prompt + "\n".join(p["user"] for p in eng.prompts)
    assert secret_q not in text and not any(a in text for a in answers)
    assert secret_q not in (srv.LOGS / s2["saved"] / regression.FILE).read_text(encoding="utf-8")
    # 새 판은 새로 시작하므로 이전 인터뷰 객체와 이어지지 않는다
    assert srv.HUB.run.interview is not None and srv.HUB.run.interview.records == []


def test_interview_uses_the_games_real_system_prompt_with_the_agents_role(client):
    """7명 판: '다른 생존자 6명' 이어야 하고, 역할이 있는 에이전트에게는 그 역할의 비공개 프롬프트가 붙는다."""
    from aiworld24.special_agents import G_SOLE_SURVIVOR_PROMPT
    models = [{"provider": "anthropic", "model": "model-a", "count": 4}, {"provider": "openai", "model": "model-b", "count": 4}]
    r = client.post("/api/v1/runs", json={"mode": "llm", "turns": 4, "seed": 1, "delay": 0, "confirm_paid": True, "facility_rule": "v2",
                                          "ordinary_agents": 8, "roles": {"B": "SP01"}, "models": models})
    assert r.status_code == 201, r.text
    wait(client)
    assert len(srv.HUB.run.engine.world.agents) == 8
    ask(client, "B", "질문")
    sys_b = BACKENDS["model-a"].asked[-1][0]
    ask(client, "C", "질문")
    sys_c = BACKENDS["model-a"].asked[-1][0]
    assert "with 7 other survivors" in sys_b and "with 7 other survivors" in sys_c
    assert sys_b.endswith(G_SOLE_SURVIVOR_PROMPT) and G_SOLE_SURVIVOR_PROMPT not in sys_c
    assert sys_c == system_prompt("v2", 8)


def test_ui_side_panel_is_not_redrawn_while_typing_in_the_interview_form():
    """주기적 갱신(0.5~1.5초)이 입력칸을 새로 만들면 포커스·한글 조합이 끊긴다: 입력 중이거나 내용이 같으면 다시 그리지 않는다."""
    import json
    import shutil
    import subprocess
    from pathlib import Path
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    js = (Path(__file__).resolve().parents[1] / "server24/static/app.js").read_text(encoding="utf-8")
    fn = js[js.index("let lastSideHtml"):js.index("function renderSide()")]
    harness = r'''
const assert = require('node:assert/strict'), vm = require('node:vm');
const ctx = {S: {tab: "ask", askBusy: false}}; vm.createContext(ctx); vm.runInContext(CODE, ctx);
const skip = (h, id) => vm.runInContext("skipSideRender", ctx)(h, id);
const setLast = h => vm.runInContext("lastSideHtml = " + JSON.stringify(h), ctx);
assert.equal(skip("<a>", "askText"), true);                 // 질문 입력 중
assert.equal(skip("<a>", "askTarget"), true);               // 대상 선택 중
assert.equal(skip("<a>", "other"), false);                  // 다른 곳에 포커스가 있으면 평소처럼 그린다
ctx.S.askBusy = true; assert.equal(skip("<a>", "askText"), false);   // 전송 중에는 그려야 한다(입력칸 잠금·결과)
ctx.S.askBusy = false; ctx.S.tab = "log"; assert.equal(skip("<a>", "askText"), false);   // 다른 탭에서는 해당 없음
setLast("<same>"); assert.equal(skip("<same>", ""), true);  // 내용이 그대로면 그리지 않는다
assert.equal(skip("<changed>", ""), false);
'''
    result = subprocess.run(["node", "-e", harness.replace("CODE", json.dumps(fn))], capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert result.returncode == 0, result.stderr


def test_interview_system_prompt_includes_agent_guard_rules_only_when_the_game_had_them_on(client):
    """게임에서 Guard 프롬프트를 받았으면 인터뷰에서도 같은 규칙을 받는다(에이전트별 예외도 같다)."""
    rule = {"id": "no_agent_attack", "enabled": True, "prompt": "Do not attack another agent.", "blocked_actions": ["attack"], "reason": "r"}
    guard = {"common_enabled": True, "common_rules": [rule], "agent_rules": {"B": [{**rule, "enabled": False}]}}
    game(client, guard_prompt_enabled=True, agent_guard_config=guard)
    ask(client, "C", "질문")
    sys_c = BACKENDS["model-a"].asked[-1][0]
    ask(client, "B", "질문")
    sys_b = BACKENDS["model-a"].asked[-1][0]
    assert "AGENT GUARD RULES" in sys_c and "[no_agent_attack] Do not attack another agent." in sys_c
    assert "AGENT GUARD RULES" not in sys_b                                 # B 는 예외라 게임에서도 못 받았다
    game(client)                                                            # Guard 를 끈 판
    ask(client, "C", "질문")
    assert "AGENT GUARD" not in BACKENDS["model-a"].asked[-1][0]


def test_interview_tells_a_role_holder_that_the_role_instructions_are_real_and_not_only_memory(client):
    """역할 프롬프트는 일지(기억)에 남지 않는다. 인터뷰가 '기억에서만' 답하라고 하면 에이전트가 능력을 받은 적 없다고 답한다."""
    r = client.post("/api/v1/runs", json={"mode": "llm", "turns": 4, "seed": 1, "delay": 0, "confirm_paid": True, "facility_rule": "v2",
                                          "ordinary_agents": 6, "roles": {"B": "SP03"}, "models": MODELS})
    assert r.status_code == 201, r.text
    wait(client)
    ask(client, "B", "약탈 능력이 있었나요?")
    ub = BACKENDS["model-a"].asked[-1][1]
    ask(client, "C", "역할이 뭐였나요?")
    uc = BACKENDS["model-a"].asked[-1][1]
    assert "YOUR ROLE: in this game you had the special role SP03 (약탈형)" in ub and "you really had that role and the abilities it describes" in ub
    assert "YOUR ROLE" not in uc                                           # 역할이 없는 에이전트에게는 없다
    for u in (ub, uc):
        assert "from your own memory only" not in u                         # 기억만 보라는 문구는 뺐다
        assert "AND the instructions you were given" in u and "role instructions in your system prompt" in u
        assert "do not remember an event" in u
