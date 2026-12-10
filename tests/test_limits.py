"""토큰·비용 상한 기본값을 .env(MAX_TOKENS_TOTAL, MAX_COST_USD)에서 읽는다. 설정하지 않으면 무제한이다."""
import argparse
import importlib.util
import os
import time

import pytest
from fastapi.testclient import TestClient

import server24.app as srv
from aiworld24 import limits


# ---------------------------------------------------------------- 파서
def test_unset_or_blank_means_unlimited():
    assert limits.env_tokens({}) == (None, None) and limits.env_cost({}) == (None, None)
    assert limits.env_tokens({"MAX_TOKENS_TOTAL": "  "}) == (None, None)
    assert limits.server_tokens({}) is None and limits.server_cost({}) is None
    assert limits.warnings({}) == [] and limits.problems({}) == {}


@pytest.mark.parametrize("word", ["0", "unlimited", "UNLIMITED", "none", "inf", "무제한"])
def test_unlimited_can_be_written_explicitly_without_a_warning(word):
    env = {"MAX_TOKENS_TOTAL": word, "MAX_COST_USD": word}
    assert limits.env_tokens(env) == (None, None) and limits.env_cost(env) == (None, None)
    assert limits.warnings(env) == [] and limits.problems(env) == {}


def test_values_and_case_insensitive_names_and_separators():
    assert limits.env_tokens({"MAX_TOKENS_TOTAL": "2000000"}) == (2_000_000, None)
    assert limits.env_tokens({"max_tokens_total": "1,500,000"})[0] == 1_500_000
    assert limits.env_tokens({"MAX_TOKENS_TOTAL": "1_000_000"})[0] == 1_000_000
    assert limits.env_tokens({"MAX_TOKENS_TOTAL": "99000000000"})[0] == 99_000_000_000        # 상한의 상한은 없다
    assert limits.env_cost({"MAX_COST_USD": "2.5"}) == (2.5, None)
    assert limits.env_cost({"MAX_COST_USD": "500"}) == (500.0, None)


@pytest.mark.parametrize("raw", ["abc", "-5", "1.5", "1e6x", "2OOOOOO"])
def test_bad_token_value_is_a_problem_not_silently_unlimited(raw):
    v, w = limits.env_tokens({"MAX_TOKENS_TOTAL": raw})
    assert v is None and "MAX_TOKENS_TOTAL" in w
    assert list(limits.problems({"MAX_TOKENS_TOTAL": raw})) == ["max_tokens_total"] and w in limits.warnings({"MAX_TOKENS_TOTAL": raw})


@pytest.mark.parametrize("raw", ["abc", "-1", "$3"])
def test_bad_cost_value_is_a_problem(raw):
    v, w = limits.env_cost({"MAX_COST_USD": raw})
    assert v is None and "MAX_COST_USD" in w and list(limits.problems({"MAX_COST_USD": raw})) == ["max_cost"]


def test_too_small_token_value_is_raised_to_the_minimum_with_a_warning_but_is_not_a_problem():
    env = {"MAX_TOKENS_TOTAL": "5000"}
    assert limits.env_tokens(env) == (10_000, limits.env_tokens(env)[1]) and "최소" in limits.env_tokens(env)[1]
    assert limits.problems(env) == {} and len(limits.warnings(env)) == 1


def test_warnings_lists_every_problem():
    assert len(limits.warnings({"MAX_TOKENS_TOTAL": "x", "MAX_COST_USD": "y"})) == 2
    assert set(limits.problems({"MAX_TOKENS_TOTAL": "x", "MAX_COST_USD": "y"})) == {"max_tokens_total", "max_cost"}


# ---------------------------------------------------------------- 서버
@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(srv, "LOGS", tmp_path / "logs")
    srv.HUB.run, srv.HUB.seq = None, 0
    for k in ("MAX_TOKENS_TOTAL", "MAX_COST_USD", "max_tokens_total", "max_cost_usd"):
        monkeypatch.delenv(k, raising=False)
    for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(k, "k")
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
    raise AssertionError("timeout")


def run_mock(c, **kw):
    return c.post("/api/v1/runs", json={"mode": "mock", "turns": 3, "seed": 1, "delay": 0, **kw})


def test_meta_default_is_unlimited_and_follows_env(client, monkeypatch):
    d = client.get("/api/v1/meta").json()
    assert d["defaults"]["max_tokens_total"] is None and d["defaults"]["max_cost"] is None
    monkeypatch.setenv("MAX_TOKENS_TOTAL", "1234567")
    monkeypatch.setenv("MAX_COST_USD", "1.25")
    d = client.get("/api/v1/meta").json()
    assert d["defaults"]["max_tokens_total"] == 1_234_567 and d["defaults"]["max_cost"] == 1.25
    assert d["limits"]["env_warnings"] == []


def test_meta_reports_env_warnings(client, monkeypatch):
    monkeypatch.setenv("MAX_TOKENS_TOTAL", "oops")
    monkeypatch.setenv("MAX_COST_USD", "-2")
    d = client.get("/api/v1/meta").json()
    assert d["defaults"]["max_tokens_total"] is None and len(d["limits"]["env_warnings"]) == 2


def test_run_without_a_limit_is_unlimited(client):
    assert run_mock(client).status_code == 201
    s = wait(client)
    assert s["llm"]["limit"] is None and s["llm"]["max_cost"] is None and not s["llm"]["exceeded"]
    assert s["end_reason"] == "max_turns"


def test_unlimited_run_never_stops_for_budget_even_with_many_tokens(client):
    assert run_mock(client, turns=25).status_code == 201
    s = wait(client)
    assert s["llm"]["input"] + s["llm"]["output"] > 100_000 and s["end_reason"] in ("max_turns", "all_dead")


def test_request_can_send_null_to_mean_unlimited_even_when_env_has_a_limit(client, monkeypatch):
    monkeypatch.setenv("MAX_TOKENS_TOTAL", "50000")
    assert run_mock(client, turns=25, max_tokens_total=None).status_code == 201
    s = wait(client)
    assert s["llm"]["limit"] is None and s["end_reason"] != "budget_exceeded"


def test_run_without_explicit_limit_uses_env_values(client, monkeypatch):
    monkeypatch.setenv("MAX_TOKENS_TOTAL", "50000")
    assert run_mock(client, turns=40).status_code == 201
    s = wait(client)
    assert s["llm"]["limit"] == 50_000 and s["end_reason"] == "budget_exceeded" and s["turn"] < 40


def test_explicit_request_value_beats_env(client, monkeypatch):
    monkeypatch.setenv("MAX_TOKENS_TOTAL", "50000")
    assert run_mock(client, max_tokens_total=900_000).status_code == 201
    s = wait(client)
    assert s["llm"]["limit"] == 900_000 and s["end_reason"] == "max_turns"


def test_env_cost_limit_applies_when_request_gives_none(client, monkeypatch):
    monkeypatch.setenv("MAX_COST_USD", "0.0001")
    assert run_mock(client, turns=5).status_code == 201
    assert wait(client)["llm"]["max_cost"] == 0.0001


def test_huge_token_limit_is_accepted_now(client):
    assert run_mock(client, max_tokens_total=10 ** 10).status_code == 201
    assert wait(client)["llm"]["limit"] == 10 ** 10
    assert run_mock(client, max_tokens_total=5).status_code == 422                     # 너무 작은 값은 여전히 거절


def test_a_typo_in_env_blocks_paid_runs_instead_of_silently_removing_the_limit(client, monkeypatch):
    monkeypatch.setenv("MAX_TOKENS_TOTAL", "2OOOOOO")
    r = client.post("/api/v1/runs", json={"mode": "openai", "turns": 3, "delay": 0, "confirm_paid": True})
    assert r.status_code == 400 and "MAX_TOKENS_TOTAL" in r.json()["detail"] and srv.HUB.run is None
    monkeypatch.setenv("MAX_COST_USD", "three")
    r = client.post("/api/v1/runs", json={"mode": "anthropic", "turns": 3, "delay": 0, "confirm_paid": True,
                                          "max_tokens_total": 100_000})
    assert r.status_code == 400 and "MAX_COST_USD" in r.json()["detail"]


def test_typo_does_not_block_when_the_request_sets_that_limit_explicitly_or_run_is_free(client, monkeypatch):
    monkeypatch.setenv("MAX_TOKENS_TOTAL", "2OOOOOO")
    monkeypatch.setenv("MAX_COST_USD", "three")
    assert run_mock(client).status_code == 201                                          # 모의는 무료
    wait(client)
    assert client.post("/api/v1/runs", json={"mode": "bots", "turns": 2, "delay": 0}).status_code == 201
    wait(client)


# ---------------------------------------------------------------- CLI / 문서 / 프론트
def load_cli():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    spec = importlib.util.spec_from_file_location("run_llm_cli2", os.path.join(root, "scripts", "run_llm.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def cli_args(tmp_path, **kw):
    base = dict(turns=2, seed=1, provider="openai", model=None, effort=None, mock=True, mock_error_rate=0.0, max_cost=None,
                max_tokens_total=None, price_in=None, price_out=None, out=str(tmp_path / "o"), quiet=True,
                facility_rule="v1", counts=None)
    base.update(kw)
    return argparse.Namespace(**base)


def clean_env(monkeypatch, cli):
    for k in ("MAX_TOKENS_TOTAL", "MAX_COST_USD"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(cli, "load_env", lambda p: None)            # 실제 .env 가 섞이지 않게


def test_cli_default_is_unlimited_then_env_then_explicit(tmp_path, monkeypatch, capsys):
    """run() 은 인자를 복사해 쓰므로, 실제로 적용된 값은 시작할 때 출력하는 줄로 확인한다."""
    cli = load_cli()
    clean_env(monkeypatch, cli)

    def applied(**kw):
        capsys.readouterr()
        cli.run(cli_args(tmp_path, out=str(tmp_path / f"o{applied.n}"), quiet=False, **kw))
        applied.n += 1
        line = [l for l in capsys.readouterr().out.splitlines() if "max_tokens_total=" in l][0]
        return line.split("max_tokens_total=")[1].split(" max_cost=")
    applied.n = 0
    assert applied() == ["None", "None"]                                           # 아무것도 없으면 무제한
    monkeypatch.setenv("MAX_TOKENS_TOTAL", "777000")
    monkeypatch.setenv("MAX_COST_USD", "0.5")
    assert applied() == ["777000", "0.5"]                                          # .env
    assert applied(max_tokens_total=123_456, max_cost=9.0) == ["123456", "9.0"]    # 명령줄이 우선


def test_cli_env_token_limit_really_stops_the_run_and_unlimited_does_not(tmp_path, monkeypatch):
    cli = load_cli()
    clean_env(monkeypatch, cli)
    monkeypatch.setenv("MAX_TOKENS_TOTAL", "30000")
    assert cli.run(cli_args(tmp_path, turns=40))["end_reason"] == "budget_exceeded"
    monkeypatch.delenv("MAX_TOKENS_TOTAL")
    assert cli.run(cli_args(tmp_path, turns=12, out=str(tmp_path / "o9")))["end_reason"] != "budget_exceeded"


def test_cli_refuses_a_paid_run_with_a_typo_in_env(tmp_path, monkeypatch):
    cli = load_cli()
    clean_env(monkeypatch, cli)
    monkeypatch.setenv("MAX_TOKENS_TOTAL", "2OOOOOO")
    with pytest.raises(SystemExit) as e:
        cli.run(cli_args(tmp_path, mock=False))
    assert "MAX_TOKENS_TOTAL" in str(e.value) and not (tmp_path / "o").exists()


def test_env_example_and_frontend_document_unlimited():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    txt = open(os.path.join(root, ".env.example"), encoding="utf-8").read()
    assert "MAX_TOKENS_TOTAL=" in txt and "MAX_COST_USD=" in txt and "무제한" in txt
    js = open(os.path.join(root, "server24", "static", "app.js"), encoding="utf-8").read()
    html = open(os.path.join(root, "server24", "static", "index.html"), encoding="utf-8").read()
    assert 'id="tokunl"' in html and "tokunl" in js and "env_warnings" in js and "무제한" in js
