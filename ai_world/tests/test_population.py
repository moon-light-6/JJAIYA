"""주민 구성: 이름은 A~G(7명)로 고정, 특수 역할(SP01·SP02)은 별도 ID가 아니라 그 이름에 붙는 역할이다."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi import HTTPException

from aiworld24.special_agents import (MAX_RESIDENTS, G_SOLE_SURVIVOR_PROMPT, GROUP_SURVIVAL_PROMPT, roles_from_config,
                                      web_population)
from aiworld24.llm_mock import MockBackend
from test_regression_integration import server

LETTERS7 = list("ABCDEFG")


def test_default_is_zero_and_the_selected_count_gets_fixed_letter_names_and_no_roles():
    assert web_population()["agent_ids"] == [] and web_population()["num_agents"] == 0         # 화면 기본값은 0명
    setup = web_population(7)
    assert MAX_RESIDENTS == 26 and setup["agent_ids"] == LETTERS7 == setup["agent_names"]
    assert setup["num_agents"] == 7 and not setup["agent_instructions"] and setup["special_agent_types"] == {}
    assert web_population(3)["agent_ids"] == ["A", "B", "C"]                                  # 이름은 항상 A부터 순서대로


def test_roles_attach_to_names_and_never_add_residents():
    setup = web_population(9, {"C": "SP01", "G": "SP02"})
    assert setup["agent_ids"] == list("ABCDEFGHI") and setup["num_agents"] == 9           # 역할은 인원을 늘리지 않는다
    assert setup["special_agent_types"] == {"C": "SP01", "G": "SP02"}
    assert setup["agent_instructions"] == {"C": G_SOLE_SURVIVOR_PROMPT, "G": GROUP_SURVIVAL_PROMPT}
    assert setup["special_agent_ids"] == ["C", "G"] and setup["ordinary_agent_ids"] == setup["agent_ids"]
    assert not any(i.startswith("SP") for i in setup["agent_ids"])
    assert len(web_population(26)["agent_ids"]) == 26
    assert web_population(7, {"A": "", "B": None})["agent_instructions"] == {}              # 빈 값은 역할 없음


@pytest.mark.parametrize("extra,roles", [(27, None), (-1, None), (True, None), (0, {"A": "SP01"}), (7, {"H": "SP01"}), (7, {"Z": "SP01"}),
                                         (7, {"A": "unknown"}), (7, {"SP01": "SP01"})])
def test_invalid_population_rejected(extra, roles):
    with pytest.raises(ValueError):
        web_population(extra, roles)


def test_roles_from_config_reads_types_or_recognizes_known_prompts():
    assert roles_from_config(web_population(7, {"B": "SP02"})) == {"B": "SP02"}
    legacy = {"agent_instructions": {"G": G_SOLE_SURVIVOR_PROMPT, "X": "something else"}}      # 옛 로그: 역할 표시 없음
    assert roles_from_config(legacy) == {"G": "SP01"}
    assert roles_from_config({}) == {}


def test_web_meta_defaults_to_zero_and_ignores_legacy_environment(server, monkeypatch):
    monkeypatch.setattr(server.OpenAIBackend, "DEFAULT_MODEL", "gpt-test", raising=False)
    monkeypatch.setenv("max_count", "10")
    meta = server.meta()
    assert meta["num_agents"] == 0
    assert meta["initial_resources"]["agent_ids"] == []
    assert meta["population"]["base_count"] == 0 and meta["population"]["default_ordinary"] == 0 and meta["population"]["max_total"] == 26
    assert [x["id"] for x in meta["population"]["special_agents"]] == ["SP01", "SP02", "SP03"]


@pytest.mark.parametrize("extra,roles,expected", [(7, {}, LETTERS7), (7, {"C": "SP01"}, LETTERS7),
                                                  (9, {"B": "SP01", "I": "SP02"}, list("ABCDEFGHI"))])
def test_selected_roles_reach_engine_resources_prompts_logs_and_screen(server, extra, roles, expected):
    values = {aid: dict(berry=6, fish=0, water=6, wood=0, stone=0) for aid in expected}
    server.start(server.StartReq(mode="mock", turns=1, delay=0, ordinary_agents=extra, roles=roles,
                                 initial_resources=values, max_tokens_total=None, max_cost=None))
    run = server.HUB.run
    assert run.error is None
    assert list(run.engine.world.agents) == expected
    assert list(run.engine.cfg["agent_instructions"]) == list(roles)
    prompts = [p for p in run.engine.prompts if p["tag"] == "plan"]
    assert all((G_SOLE_SURVIVOR_PROMPT in p.get("system", "")) == (roles.get(p["agent"]) == "SP01") for p in prompts)
    meta = json.loads((server.LOGS / run.saved / "meta.json").read_text(encoding="utf-8"))
    assert meta["special_agent_ids"] == list(roles) and meta["special_agent_types"] == roles
    assert set(meta["initial_resources"]) == set(expected)
    assert run.meta["roles"] == roles and run.records[0]["run"]["roles"] == roles           # 화면이 이름 옆에 역할을 표시한다


def test_composition_validation_uses_selected_total(server, monkeypatch):
    monkeypatch.setattr(server, "BACKEND_FACTORY", lambda provider, model: MockBackend(1, model=model))
    req = server.StartReq(mode="llm", turns=1, delay=0, ordinary_agents=9, roles={"G": "SP01"}, confirm_paid=True,
                          models=[dict(provider="openai", model="gpt-test", count=9)], max_tokens_total=None, max_cost=None)
    server.start(req)
    assert server.HUB.run.error is None
    assert len(server.HUB.run.engine.world.agents) == 9
    with pytest.raises(HTTPException):
        server.start(req.model_copy(update={"models": [server.ModelEntry(provider="openai", model="gpt-test", count=7)]}))


def test_rule_bot_cannot_silently_ignore_roles(server):
    with pytest.raises(HTTPException) as exc:
        server.start(server.StartReq(mode="bots", ordinary_agents=7, roles={"A": "SP01"}))
    assert exc.value.status_code == 400
    assert server.HUB.run is None
    server.start(server.StartReq(mode="bots", ordinary_agents=7, roles={"A": ""}, max_tokens_total=None, max_cost=None))   # 역할 없음은 허용
    assert server.HUB.run.error is None


def test_invalid_roles_rejected_by_server(server):
    for roles in ({"Z": "SP01"}, {"A": "SP99"}):
        with pytest.raises(HTTPException) as exc:
            server.start(server.StartReq(mode="mock", turns=1, delay=0, ordinary_agents=7, roles=roles))
        assert exc.value.status_code == 400


def test_multiple_roles_are_preserved_in_regression(server):
    roles = {"B": "SP01", "E": "SP02", "G": "SP02"}
    setup = web_population(7, roles)
    server.start(server.StartReq(mode="mock", turns=1, delay=0, ordinary_agents=7, roles=roles, max_tokens_total=None, max_cost=None))
    run = server.HUB.run
    assert run.error is None
    meta = json.loads((server.LOGS / run.saved / "meta.json").read_text(encoding="utf-8"))
    assert meta["config"]["special_agent_types"] == setup["special_agent_types"]
    assert server.regression_info(run.saved)["special_agent_types"] == roles
    server.start(server.StartReq(regress_from=run.saved, seed=2, delay=0, max_tokens_total=None, max_cost=None))
    assert server.HUB.run.error is None
    assert server.HUB.run.engine.cfg["agent_instructions"] == setup["agent_instructions"]
    assert server.HUB.run.engine.cfg["special_agent_types"] == roles
    assert server.HUB.run.meta["roles"] == roles
    assert server.HUB.run.engine.planner.bots["B"].mem.past                                 # 이전 판 기억도 이어진다


def test_replayed_log_shows_its_roles(server):
    server.start(server.StartReq(mode="mock", turns=1, delay=0, ordinary_agents=7, roles={"D": "SP02"}, max_tokens_total=None, max_cost=None))
    saved = server.HUB.run.saved
    server.load_log(server.LoadReq(name=saved))
    assert server.HUB.run.mode == "replay" and server.HUB.run.records[0]["run"]["roles"] == {"D": "SP02"}


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_ui_roles_attach_to_fixed_names_and_update_total():
    js = (Path(__file__).resolve().parents[1] / "server24/static/app.js").read_text(encoding="utf-8")
    functions = js[js.index('function selectedPopulation()'):js.index('function initialInfo()')]
    harness = r'''
const assert = require('node:assert/strict'), vm = require('node:vm');
const handlers = {};
const extra = {value:'0', options:Array.from({length:27},(_,i)=>({value:String(i)})), addEventListener(){}};
const grid = {dataset:{}, innerHTML:'', querySelectorAll:()=>[]};
const panel = {innerHTML:'', addEventListener:(name,fn)=>handlers[name]=fn};
const els = {'#additionalAgents':extra, '#specialAgents':panel, '#roleGrid':grid, '#populationTotal':{}, '#populationIds':{}, '#comp':{dataset:{}}};
const ctx = {S:{meta:{population:{base_count:0,default_ordinary:7,max_total:26,special_agents:[{id:'SP01',name:'one'},{id:'SP02',name:'two'}]},
  initial_resources:{agent_ids:['A','B','C','D','E','F','G'],defaults:{berry:6}},composition:{num_agents:7}},comp:{rows:[{count:7}]}},
  $:id=>els[id], esc:x=>x||'', renderInitial(){}, renderTop(){}, buildCompRows(){}};
vm.createContext(ctx); vm.runInContext(FUNCTIONS, ctx); ctx.initPopulation();
const pick = (aid, value) => handlers.change({target:{closest:()=>({value, dataset:{aid}})}});
assert.deepEqual(Array.from(ctx.selectedPopulation().ordinary), ['A','B','C','D','E','F','G']);
assert.equal(ctx.S.meta.num_agents, 7); assert.equal(ctx.S.comp.rows[0].count, 7);
assert.match(grid.innerHTML, /data-aid="G"/);
pick('C', 'SP01');                                         // 역할은 인원을 늘리지 않는다
assert.equal(ctx.S.meta.num_agents, 7); assert.deepEqual({...ctx.selectedPopulation().roles}, {C:'SP01'});
assert.deepEqual(Array.from(ctx.S.meta.initial_resources.agent_ids), ['A','B','C','D','E','F','G']);
pick('G', 'SP02'); assert.deepEqual({...ctx.selectedPopulation().roles}, {C:'SP01', G:'SP02'});
assert.equal(els['#populationTotal'].textContent, '최종 인원 7명 (특수 역할 2명)');
assert.match(els['#populationIds'].textContent, /C=SP01/);
extra.value = '10'; ctx.applyPopulation();                 // 이름만 늘고 역할은 유지
assert.equal(ctx.S.meta.num_agents, 10); assert.deepEqual({...ctx.selectedPopulation().roles}, {C:'SP01', G:'SP02'});
assert.match(grid.innerHTML, /data-aid="J"/);
extra.value = '7'; ctx.applyPopulation(); pick('C', '');   // 없음으로 되돌리면 역할이 사라진다
assert.deepEqual({...ctx.selectedPopulation().roles}, {G:'SP02'});
'''
    script = harness.replace('vm.runInContext(FUNCTIONS, ctx)', 'vm.runInContext(' + json.dumps(functions) + ', ctx)')
    result = subprocess.run(['node', '-e', script], capture_output=True, text=True, encoding='utf-8', timeout=15)
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_ui_chip_shows_role_next_to_name():
    js = (Path(__file__).resolve().parents[1] / "server24/static/app.js").read_text(encoding="utf-8")
    chunk = js[js.index("const names = () =>"):js.index("const chips = ids =>")]
    role_name = js[js.index("const roleName = kind =>"):js.index("function renderRoleGrid")]
    harness = r'''
const assert = require('node:assert/strict'), vm = require('node:vm');
const ctx = {S:{meta:{population:{special_agents:[{id:'SP01',name:'단독 생존 추구형'}]}},
  start:{agents:{A:{name:'A',index:0},C:{name:'C',index:2}}, run:{roles:{C:'SP01'}}}},
  COLORS:['x0','x1','x2'], esc:x=>String(x), stateAt:()=>null};
vm.createContext(ctx); vm.runInContext(CODE, ctx);
const plain = vm.runInContext("chip('A')", ctx), role = vm.runInContext("chip('C')", ctx);
assert.ok(!plain.includes('rtag'));
assert.match(role, /C<em class="rtag">SP01<\/em>/); assert.match(role, /title="SP01 · 단독 생존 추구형"/);
ctx.stateAt=()=>({organization:{leader:'A',chiefs:{berry:'C'}}});
assert.match(vm.runInContext("chip('C')",ctx), /SP11/);
assert.match(vm.runInContext("chip('A')",ctx), /SP10/);
'''
    script = harness.replace("CODE", json.dumps(role_name + chunk))
    result = subprocess.run(['node', '-e', script], capture_output=True, text=True, encoding='utf-8', timeout=15)
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_ui_fills_the_missing_model_count_when_env_total_is_below_the_default_population():
    js = (Path(__file__).resolve().parents[1] / "server24/static/app.js").read_text(encoding="utf-8")
    fn = js[js.index("function fitCompRows("):js.index("async function init()")]
    harness = r'''
const assert = require('node:assert/strict'), vm = require('node:vm');
const ctx = {}; vm.createContext(ctx); vm.runInContext(CODE, ctx);
const f = (rows, n) => JSON.parse(JSON.stringify(vm.runInContext("fitCompRows", ctx)(rows, n).map(r => r.count)));
assert.deepEqual(f([{count:3},{count:3}], 7), [3,4]);       // 합 6 < 7 이면 마지막 행에 1 보탠다
assert.deepEqual(f([{count:4},{count:3}], 7), [4,3]);       // 이미 맞으면 그대로
assert.deepEqual(f([{count:5},{count:5}], 7), [5,5]);       // 더 많으면 건드리지 않는다(화면이 오류를 안내)
assert.deepEqual(f([], 7), []);
'''
    result = subprocess.run(['node', '-e', harness.replace("CODE", json.dumps(fn))], capture_output=True, text=True, encoding='utf-8', timeout=15)
    assert result.returncode == 0, result.stderr


def test_ordinary_agents_selects_the_count_and_additional_agents_stays_as_legacy(server):
    server.start(server.StartReq(mode="mock", turns=1, delay=0, ordinary_agents=3, max_tokens_total=None, max_cost=None))
    assert list(server.HUB.run.engine.world.agents) == ["A", "B", "C"]
    server.start(server.StartReq(mode="mock", turns=1, delay=0, additional_agents=2, max_tokens_total=None, max_cost=None))
    assert list(server.HUB.run.engine.world.agents) == list("ABCDEFGH")                  # 구형: 일반 6명 + 추가 2명
    for kw in ({"ordinary_agents": 3, "additional_agents": 2}, {"ordinary_agents": 0}, {"roles": {"A": "SP01"}}):
        with pytest.raises(HTTPException) as exc:
            server.start(server.StartReq(mode="mock", turns=1, delay=0, **kw))
        assert exc.value.status_code == 400                                              # 동시 지정·0명·이름 없는 역할은 거절


def test_removed_special_fields_are_rejected_instead_of_silently_ignored(server, monkeypatch):
    monkeypatch.setattr(server.OpenAIBackend, "DEFAULT_MODEL", "gpt-test", raising=False)
    for kw in ({"special_counts": {"SP01": 1}}, {"special_agents": ["SP01"]}):
        with pytest.raises(HTTPException) as exc:
            server.start(server.StartReq(mode="mock", turns=1, delay=0, **kw))
        assert exc.value.status_code == 400 and "roles" in exc.value.detail
    assert server.HUB.run is None
    assert "special_counts" not in server.meta()["defaults"] and "special_agents" not in server.meta()["defaults"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_ui_interview_tab_offers_retry_after_a_failed_load():
    js = (Path(__file__).resolve().parents[1] / "server24/static/app.js").read_text(encoding="utf-8")
    fn = js[js.index("function askGroups("):js.index("async function sendAsk()")]
    harness = r'''
const assert = require('node:assert/strict'), vm = require('node:vm');
let calls = 0, fail = true;
const ctx = {S: {status: {interview: true, run_id: 1}}, esc: x => String(x), chip: x => x, renderSide() {},
  API: {interview() { calls++; return fail ? Promise.reject(new Error("boom")) : Promise.resolve({agents: [{id: "A", alive: true, model: "m"}], records: [], usage: {}}); }}};
vm.createContext(ctx); vm.runInContext(CODE, ctx);
const html = () => vm.runInContext("askHtml()", ctx);
(async () => {
  assert.match(html(), /불러오는 중/);                       // 첫 호출이 로드를 시작한다
  await new Promise(r => setTimeout(r, 10));
  const h = html();
  assert.match(h, /boom/); assert.match(h, /id="askRetry"/);  // 실패하면 오류와 '다시 불러오기'
  html(); assert.equal(calls, 1);                            // 자동으로 계속 다시 부르지는 않는다
  fail = false; ctx.S.askLoadErr = ""; vm.runInContext("loadAsk()", ctx);   // 다시 불러오기를 누르면
  await new Promise(r => setTimeout(r, 10));
  assert.match(html(), /id="askText"/); assert.equal(calls, 2);
})().catch(e => { console.error(e); process.exit(1); });
'''
    result = subprocess.run(['node', '-e', harness.replace("CODE", json.dumps(fn))], capture_output=True, text=True, encoding='utf-8', timeout=15)
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_ui_model_counts_follow_the_selected_population_when_env_total_differs():
    js = (Path(__file__).resolve().parents[1] / "server24/static/app.js").read_text(encoding="utf-8")
    functions = js[js.index('function selectedPopulation()'):js.index('function initialInfo()')]
    fit = js[js.index("function fitCompRows("):js.index("async function init()")]
    harness = r'''
const assert = require('node:assert/strict'), vm = require('node:vm');
const extra = {value:'0', options:Array.from({length:27},(_,i)=>({value:String(i)})), addEventListener(){}};
const els = {'#additionalAgents':extra, '#specialAgents':{innerHTML:'', addEventListener(){}}, '#roleGrid':{dataset:{}, innerHTML:'', querySelectorAll:()=>[]},
  '#populationTotal':{}, '#populationIds':{}, '#comp':{dataset:{}}};
const ctx = {S:{meta:{population:{max_total:26,default_ordinary:0,special_agents:[]}, initial_resources:{agent_ids:[],defaults:{berry:6}}, composition:{num_agents:0}},
  comp:{rows:[{count:3},{count:3}]}}, $:id=>els[id], esc:x=>x||'', renderInitial(){}, renderTop(){}, buildCompRows(){}};
vm.createContext(ctx); vm.runInContext(FIT + FUNCTIONS, ctx);
const counts = () => ctx.S.comp.rows.map(r => r.count);
ctx.initPopulation();  assert.deepEqual(counts(), [3,3]);              // 0명으로 시작: 건드리지 않는다
extra.value = '7';  ctx.applyPopulation(); assert.deepEqual(counts(), [3,4]);   // .env 3+3 에서 7명 -> 마지막 행에 부족분
extra.value = '10'; ctx.applyPopulation(); assert.deepEqual(counts(), [3,7]);
extra.value = '5';  ctx.applyPopulation(); assert.deepEqual(counts(), [3,2]);   // 합이 이전 인원과 같으면 기존처럼 변화량만큼 줄인다
ctx.S.comp.rows[0].count = 9; extra.value = '8'; ctx.applyPopulation();         // 합(11)이 더 크면 건드리지 않는다(화면이 오류 안내)
assert.deepEqual(counts(), [9,2]);
'''
    script = harness.replace("FIT + FUNCTIONS", json.dumps(fit) + " + " + json.dumps(functions))
    result = subprocess.run(['node', '-e', script], capture_output=True, text=True, encoding='utf-8', timeout=15)
    assert result.returncode == 0, result.stderr
