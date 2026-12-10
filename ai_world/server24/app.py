"""관찰자 UI 서버(v2.4). 실험을 백그라운드 스레드에서 돌리고 화면용 레코드를 REST 로 내준다.

  python -m uvicorn --app-dir C:\\Hyeonkyu\\AI_World server24.app:app --port 8024     ->  http://127.0.0.1:8024

화면(프론트)은 언제든 바뀔 수 있으므로 이 서버는 `/api/v1/*` 계약과 정적 파일 제공만 책임진다.
- 프론트 폴더는 환경변수 AIWORLD_FRONTEND_DIR 로 바꿔 끼울 수 있다(기본: server24/static).
- 다른 출처의 개발 서버(localhost)에서 호출해도 되도록 CORS 를 localhost 에만 연다.
- 관찰자는 전체 진실을 본다. 에이전트 관측은 엔진이 따로 만들며 여기와 섞이지 않는다.
- 비용이 드는 모드(openai/anthropic)는 요청에 `confirm_paid: true` 가 없으면 시작하지 않는다.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from aiworld24 import composition as comp  # noqa: E402
from aiworld24 import interview  # noqa: E402
from aiworld24 import limits  # noqa: E402
from aiworld24 import regression  # noqa: E402
from aiworld24.bots import make_team  # noqa: E402
from aiworld24.config import configured_agents, agent_ids, load_config  # noqa: E402
from aiworld24.engine import Engine  # noqa: E402
from aiworld24.llm import Runtime, make_llm_team  # noqa: E402
from aiworld24.llm_backends import AnthropicBackend, OpenAIBackend, PolicyError, load_env, make_backend  # noqa: E402
from aiworld24.llm_mock import MockBackend  # noqa: E402
from aiworld24.hierarchy_models import LEADER_MODELS, FIXED_CHIEFS, CHIEF_MODELS, WORKER_MODEL, fixed_assignment
from aiworld24.runlog import export_run  # noqa: E402
from aiworld24.state import ALL_KINDS  # noqa: E402
from aiworld24.special_agents import MAX_RESIDENTS, SPECIAL_AGENT_CATALOG, roles_from_config, web_population  # noqa: E402
from aiworld24.view import API_VERSION, RecordBuilder, build_records  # noqa: E402

LOGS = Path(os.environ.get("AIWORLD_LOGS_DIR", ROOT / "logs"))
FRONTEND = Path(os.environ.get("AIWORLD_FRONTEND_DIR", ROOT / "server24" / "static"))
MAX_TURNS = 60
PAGE = 200                      # 한 번에 내주는 레코드 수
for _p in (ROOT / ".env", ROOT.parent / ".env"):
    load_env(_p)

BACKEND_FACTORY = make_backend          # 테스트에서 모의 백엔드로 바꿔 끼운다

MODES = [
    {"id": "bots", "label": "규칙 기반 봇 (무료)", "paid": False},
    {"id": "mock", "label": "모의 LLM (키 없이 시연, 무료)", "paid": False},
    {"id": "openai", "label": "GPT (.env, 비용 발생)", "paid": True},
    {"id": "anthropic", "label": "Claude (ANTHROPIC_API_KEY, 비용 발생)", "paid": True},
    {"id": "llm", "label": "LLM · .env 모델 구성 (에이전트별 모델, 비용 발생)", "paid": True},
]
TEAMS = [{"id": "mixed", "label": "섞음"}, {"id": "coop", "label": "협력적"}, {"id": "selfish", "label": "이기적"},
         {"id": "random", "label": "무작위"}]
RULES = [{"id": "v1", "label": "v1 · 한 턴 1명 + 신청 겹치면 자유 대화 후 소유자 결정"}, {"id": "v2", "label": "v2 · 원하는 사람 전부"}]


def _configured_agents() -> dict:
    try:
        return configured_agents()
    except ValueError as e:
        raise HTTPException(400, str(e)) from e

app = FastAPI(title="AI World Observer", version=f"v{API_VERSION}")
app.add_middleware(CORSMiddleware, allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
                   allow_methods=["*"], allow_headers=["*"])


class Run:
    """화면 하나가 보는 '한 번의 실행'(실시간 또는 저장된 로그 재생)."""

    def __init__(self, run_id: int, mode: str, meta: dict) -> None:
        self.id, self.mode, self.meta = run_id, mode, meta
        self.records: list[dict] = []
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None
        self.engine: Engine | None = None
        self.rt: Runtime | None = None
        self.rts: list[Runtime] = []                 # llm 모드: 모델별 Runtime(같은 모델의 에이전트는 하나를 공유)
        self.by_model: dict[str, list[str]] = {}
        self.assignment: dict = {}                   # llm 모드: 에이전트 id -> {slot, provider, model}
        self.limits: tuple = (None, None)            # (토큰 상한, 비용 상한): 판 전체 합계에 대한 값
        self.running = False
        self.error: str | None = None
        self.max_turns = 0
        self.end_reason: str | None = None
        self.saved: str | None = None
        self.checkpoint_path: Path | None = None
        self.generation = meta.get("generation")          # 회귀 회차(1 = 처음 판). 규칙 봇은 None
        self.parent_run: str | None = meta.get("parent_run")
        self.regression_config: dict | None = None
        self.population_config: dict | None = None
        self.past: dict | None = None                    # 회귀로 시작했다면 불러온 이전 판 기억
        self.interview: interview.Interviewer | None = None   # 판이 끝난 뒤 에이전트에게 질문(LLM 판만, 방금 끝난 판만)
        self.started = time.time()

    def add(self, recs: list[dict]) -> None:
        with self.lock:
            self.records.extend(recs)

    def _llm_status(self) -> dict | None:
        if self.rts:
            rts, (mt, mc) = self.rts, self.limits
            by_tag: dict = {}
            for r in rts:
                for t, v in r.by_tag.items():
                    b = by_tag.setdefault(t, {"calls": 0, "input": 0, "output": 0})
                    for k in b:
                        b[k] += v[k]
            return {"model": " + ".join(f"{r.model}×{len(self.by_model.get(r.model, []))}" for r in rts),
                    "calls": sum(r.calls for r in rts), "input": sum(r.input_tokens for r in rts),
                    "output": sum(r.output_tokens for r in rts), "reasoning": sum(r.reasoning_tokens for r in rts),
                    "seconds": round(sum(r.seconds for r in rts), 1), "cost": round(sum(r.cost for r in rts), 5),
                    "limit": mt, "max_cost": mc, "exceeded": comp.total_exceeded(rts, mt, mc),
                    "format_errors": sum(r.format_errors for r in rts), "fallbacks": sum(r.fallbacks for r in rts),
                    "by_tag": by_tag,
                    "per_model": [{"model": r.model, "agents": self.by_model.get(r.model, []), "calls": r.calls,
                                   "input": r.input_tokens, "output": r.output_tokens, "cost": round(r.cost, 5),
                                   "format_errors": r.format_errors, "fallbacks": r.fallbacks,
                                   "price_assumed": r.price_assumed} for r in rts]}
        rt = self.rt
        return None if rt is None else {
            "model": rt.model, "calls": rt.calls, "input": rt.input_tokens, "output": rt.output_tokens,
            "reasoning": rt.reasoning_tokens, "seconds": round(rt.seconds, 1), "cost": round(rt.cost, 5),
            "limit": rt.max_total_tokens, "max_cost": rt.max_cost_usd, "exceeded": rt.exceeded,
            "format_errors": rt.format_errors, "fallbacks": rt.fallbacks, "by_tag": rt.by_tag}

    def status(self) -> dict:
        e = self.engine
        return {
            "api_version": API_VERSION, "run_id": self.id, "mode": self.mode, "running": self.running,
            "error": self.error, "turn": e.world.turn if e else 0, "day": e.world.day if e else 0,
            "max_turns": self.max_turns, "alive": len(e.world.alive_agents()) if e else 0,
            "end_reason": self.end_reason, "saved": self.saved, "meta": self.meta,
            "generation": self.generation, "parent_run": self.parent_run,
            "regressable": bool(self.saved) and not self.running and _regressable(LOGS / self.saved),
            "llm": self._llm_status(),
            "interview": self.interview is not None and not self.running,
        }


class Hub:
    def __init__(self) -> None:
        self.run: Run | None = None
        self.seq = 0
        self.lock = threading.Lock()


HUB = Hub()


class ModelEntry(BaseModel):
    """llm 모드의 구성 한 줄: 공급자를 고르고 모델 이름을 직접 입력, 그 모델을 쓸 에이전트 수."""
    provider: Literal["anthropic", "openai", "google", "xai", "deepseek"]
    model: str = Field("", max_length=80)
    count: int = Field(0, ge=0, le=26)


class InitialResources(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    berry: int = Field(ge=0, le=20)
    fish: int = Field(ge=0, le=20)
    water: int = Field(ge=0, le=20)
    wood: int = Field(ge=0, le=20)
    stone: int = Field(ge=0, le=20)


class HierarchySettings(BaseModel):
    query_rounds: int = Field(1, ge=0, le=1, strict=True)
    report_tokens: int = Field(2048, ge=256, le=8192, strict=True)
    chief_tokens: int = Field(2048, ge=256, le=8192, strict=True)
    deepseek_chief_tokens: int | None = Field(None, ge=256, le=8192, strict=True)
    leader_tokens: int = Field(8192, ge=256, le=32768, strict=True)
    query_tokens: int = Field(512, ge=256, le=8192, strict=True)
    risk_hp: int = Field(50, ge=0, le=100, strict=True)


class StartReq(BaseModel):
    society_mode: Literal['free','hierarchy'] = 'free'
    leader_id: str = 'A'
    initial_chiefs: dict[Literal['berry','fish','water','materials'], str] | None = None
    organization_condition: Literal['fixed_roles','custom','gpt_all','claude_all','gpt_leader','claude_leader','half_gpt','half_claude'] = 'fixed_roles'
    leader_model: Literal['gpt-6-luna','claude-haiku-5-5','gemini-3.1-flash-lite','deepseek-flash'] = 'gpt-6-luna'
    chief_models: dict[Literal['B','C','D','E'], Literal['gpt-6-luna','claude-haiku-5-5','gemini-3.1-flash-lite','deepseek-flash']] | None = None   # 반장 B~E 각각의 모델(생략하면 기본)
    worker_model: Literal['gpt-6-luna','claude-haiku-5-5','gemini-3.1-flash-lite','deepseek-flash'] | None = None                                    # 반장이 아닌 일꾼 전원의 모델(생략하면 gpt-6-luna)
    hierarchy_settings: HierarchySettings = Field(default_factory=HierarchySettings)
    gpt_model: str | None = Field(None,max_length=80,pattern=r'^[A-Za-z0-9._:/\-]+$')
    claude_model: str | None = Field(None,max_length=80,pattern=r'^[A-Za-z0-9._:/\-]+$')
    mode: Literal["bots", "mock", "openai", "anthropic", "llm"] = "bots"
    team: Literal["random", "selfish", "coop", "mixed"] = "mixed"      # bots 모드에서만 쓴다
    turns: int = Field(60, ge=1, le=MAX_TURNS)
    seed: int = Field(1, ge=0, le=10 ** 9)
    facility_rule: Literal["v1", "v2"] = "v1"
    delay: float = Field(0.3, ge=0, le=5)                              # 턴 사이 대기(초): 관찰용
    # LLM 모드 토큰·비용 상한(판 전체 합계). null 이면 무제한. 기본값은 .env 의 MAX_TOKENS_TOTAL / MAX_COST_USD(없으면 무제한)
    max_tokens_total: int | None = Field(default_factory=limits.server_tokens, ge=10_000)
    max_cost: float | None = Field(default_factory=limits.server_cost, ge=0)
    model: str | None = Field(None, max_length=64, pattern=r"^[A-Za-z0-9._:\-]+$")
    confirm_paid: bool = False                                          # 비용이 드는 모드는 반드시 true
    models: list[ModelEntry] | None = Field(None, max_length=26)       # llm 모드: 화면에서 만든 구성(공급자·모델·개수)
    composition: dict[str, int] | None = None                          # llm 모드: .env 슬롯(A~F) -> 개수. models 가 없을 때만
    # 회귀(v2.4.1): 저장된 로그 폴더 이름. 주면 그 판의 설정(모드·턴 수·시설 규칙·모델 배정)을 그대로 쓰고
    # 기억·모델·주민별 목표는 원본에서 유지한다. 시설 정책은 명시하면 v1/v2 변경 가능.
    regress_from: str | None = Field(None, max_length=200)
    initial_resources: dict[str, InitialResources] | None = None
    additional_agents: int | None = Field(None, ge=0, le=20, strict=True)       # 구형 호환: 일반 6명 + 추가 인원
    ordinary_agents: int | None = Field(None, ge=0, le=MAX_RESIDENTS, strict=True)   # 일반 에이전트 총인원(0~26). 이름은 A~로 고정
    special_agents: list[str] | None = None        # 폐지: 조용히 무시하지 않고 400 으로 알린다(roles 를 쓴다)
    special_counts: dict[str, int] | None = None   # 폐지: 위와 같음
    roles: dict[str, str] | None = None            # 특수 역할: {주민 이름: SP01/SP02/SP03}. 역할은 그 이름에 붙는다(인원은 늘지 않는다)


class LoadReq(BaseModel):
    name: str


class ResumeOutputLimits(BaseModel):
    report_tokens: int = Field(2048,ge=256,le=8192,strict=True)
    chief_tokens: int = Field(2048,ge=256,le=8192,strict=True)
    deepseek_chief_tokens: int | None = Field(None,ge=256,le=8192,strict=True)
    leader_tokens: int = Field(8192,ge=256,le=32768,strict=True)
    query_tokens: int = Field(512,ge=256,le=8192,strict=True)


class ResumeReq(BaseModel):
    name: str
    confirm_paid: bool = False
    max_tokens_total: int | None = Field(default_factory=limits.server_tokens, ge=10_000)
    max_cost: float | None = Field(default_factory=limits.server_cost, ge=0)
    delay: float = Field(0.3, ge=0, le=5)
    output_limits: ResumeOutputLimits | None = None


def _flush(run: Run, cursor: list[int], builder: RecordBuilder) -> None:
    ev = run.engine.events
    out: list[dict] = []
    for e in ev[cursor[0]:]:
        out += builder.feed(e)
    cursor[0] = len(ev)
    if out:
        run.add(out)


def _make_policy(req: StartReq, run: Run, ids: list[str]):
    if req.mode == "bots":
        return make_team(req.team, req.seed, ids)
    if req.mode == 'mock' and run.assignment:
        policy, run.rts, run.by_model = comp.build_team(run.assignment,req.max_tokens_total,req.max_cost,
            backend_factory=lambda provider,model:MockBackend(req.seed,model=model))
        for rt in run.rts:rt.prices=(0.0,0.0)
        run.limits=(req.max_tokens_total,req.max_cost)
        return policy
    if req.mode == "llm":
        policy, run.rts, run.by_model = comp.build_team(run.assignment, req.max_tokens_total, req.max_cost,
                                                        backend_factory=BACKEND_FACTORY)
        run.limits = (req.max_tokens_total, req.max_cost)
        return policy
    prices = None
    if req.mode == "mock":
        backend = MockBackend(req.seed)
    elif req.mode == "openai":
        backend = OpenAIBackend(model=req.model)
        prices = (0.10, 0.50)        # 실험계획서 표 가정(상한 추정). 실제 가격은 모델에 따라 다를 수 있음
    else:
        backend = AnthropicBackend(model=req.model)
    run.rt = Runtime(backend, prices=prices, max_total_tokens=req.max_tokens_total, max_cost_usd=req.max_cost)
    return make_llm_team(ids, {i: run.rt for i in ids})


def _save_log(run: Run, req: StartReq, policy) -> None:
    """연구자 로그를 폴더로 저장한다(정상 종료와 오류 종료가 같이 쓴다)."""
    eng = run.engine
    stamp = time.strftime("%Y%m%d_%H%M%S")
    who = req.team if req.mode == "bots" else ("mixed" if run.rts else (run.rt.model if run.rt else req.mode))
    name = f"{req.mode}_{who}_{req.facility_rule}_s{req.seed}_{stamp}".replace(":", "-")
    extra = {"facility_rule": req.facility_rule, "mode": req.mode}
    extra.update({k:run.meta[k] for k in ('resumed_from','resume_turn','source_rule_version') if k in run.meta})
    if run.error:extra['system_error']=run.error
    if eng.hierarchy:
        name='hierarchy_'+name
        extra.update(experiment_mode='hierarchy',organization=eng.hierarchy.state(),hierarchy_settings=eng.hierarchy.settings,
                     organization_prompt_version=eng.hierarchy.settings['version'])
    extra["special_agent_ids"] = list(eng.cfg.get("agent_instructions", {}))
    extra["special_agent_types"] = roles_from_config(eng.cfg)
    extra["initial_resources"] = run.meta["initial_resources"]
    if req.mode != "bots":
        extra.update(generation=run.generation or 1, parent_run=run.parent_run)
    if run.rts:
        extra.update(comp.aggregate_summary(run.rts, run.by_model))
        extra["agent_models"] = run.meta.get("agent_models")
    elif run.rt:
        extra.update(run.rt.summary())
    if req.mode == "bots":
        extra["team"] = getattr(policy, "kinds", {})
    if (LOGS / name).exists():
        name += f"_{time.time_ns()}"
    export_run(eng, str(LOGS / name), name, extra)
    if run.checkpoint_path and run.checkpoint_path.exists():
        from aiworld24.checkpoint import save,COUNTERS
        data=json.loads(run.checkpoint_path.read_text(encoding='utf8'))
        # Keep boundary world/RNG/memory, but account for billed calls in the partial turn.
        runtimes=run.rts or ([run.rt] if run.rt else [])
        for record,rt in zip(data['team'],runtimes):
            record['runtime']={**rt.summary(),'cost_usd':rt.cost,'elapsed_seconds':rt.seconds,'prices':rt.prices}
        data['source_meta']=dict(extra);data['end_reason']=eng.end_reason
        save(LOGS/name/'checkpoint.json',data)
    elif eng.hierarchy and any(e['type']=='turn_state' and e['turn']==eng.world.turn for e in eng.events):
        from aiworld24.checkpoint import capture_team,save
        assignment=run.assignment or {aid:{'slot':'A','provider':req.mode,'model':run.rt.model} for aid in eng.world.agents}
        data=capture_team(eng,assignment,req.mode);data['source_meta']=dict(extra)
        save(LOGS/name/'checkpoint.json',data)
    run.saved = name


def _open_interview(run: Run, req: StartReq, policy) -> None:
    """끝난 LLM 판이면 에이전트에게 질문할 수 있게 한다. 질문은 기억·회귀에 들어가지 않는다(interview.py)."""
    if req.mode == "mock" or run.engine is None or not interview.supported(policy):
        return
    run.interview = interview.Interviewer(run.engine, policy, LOGS / run.saved if run.saved else None)


def _runner(run: Run, req: StartReq) -> None:
    builder, cursor = RecordBuilder(run.meta), [0]
    policy = None
    try:
        run.running = True
        cfg = load_config(run.regression_config or run.population_config or _configured_agents())
        cfg["max_turns"] = req.turns
        cfg["facility"]["use_rule"] = req.facility_rule
        cfg["start_by_agent"] = run.meta["initial_resources"]
        ids = agent_ids(cfg)
        policy = _make_policy(req, run, ids)
        if run.past:
            regression.apply(policy, run.past)                         # 이전 판 기억 구역(모든 에이전트, 이전 판에서 죽은 에이전트 포함)
        run.engine = eng = Engine(cfg, policy, req.seed)
        run.max_turns = req.turns
        _persist_checkpoint(run,req)
        _flush(run, cursor, builder)                                   # start 레코드
        reason = None
        try:
            while eng.world.turn < req.turns and eng.end_reason is None:
                if run.stop.is_set():
                    reason = "researcher_abort"
                    break
                if (run.rt is not None and run.rt.exceeded) or (
                        run.rts and comp.total_exceeded(run.rts, *run.limits)):
                    reason = "budget_exceeded"
                    break
                eng.run_turn()
                _persist_checkpoint(run,req)
                _flush(run, cursor, builder)
                if req.delay and run.stop.wait(req.delay):
                    reason = "researcher_abort"
                    break
        except PolicyError as e:                                         # API 장애: 생존 실패와 구분해 기록
            run.error = f"시스템 오류: {e}"
            reason = "system_error"
        eng.finish(reason)
        run.end_reason = eng.end_reason
        _flush(run, cursor, builder)
        _save_log(run, req, policy)
        _open_interview(run, req, policy)
    except Exception as e:  # noqa: BLE001  화면에 오류를 보여준다(스택은 서버 로그에만)
        run.error = f"{type(e).__name__}: {e}"
        if run.engine is not None:
            try:
                run.engine.finish("system_error")
                run.end_reason = run.engine.end_reason
                _flush(run, cursor, builder)
            except Exception as e2:  # noqa: BLE001
                run.error += f" (종료 처리 실패: {type(e2).__name__})"
            if run.saved is None:                                      # 오류로 끝나도 시드·난수·관측 로그는 남긴다
                try:
                    _save_log(run, req, policy)
                except Exception as e3:  # noqa: BLE001
                    run.error += f" (로그 저장 실패: {type(e3).__name__}: {e3})"
    finally:
        run.running = False


def _persist_checkpoint(run: Run, req: StartReq):
    """Upstream turn-boundary autosave, using our mixed-model checkpoint schema."""
    if not (run.rt or run.rts):return
    from aiworld24.checkpoint import capture_team,save
    if run.checkpoint_path is None:
        run.checkpoint_path=LOGS/f'.checkpoint_{run.id}_{time.time_ns()}.json'
    assignment=run.assignment or {i:{'slot':'A','provider':req.mode,'model':run.rt.model} for i in run.engine.world.agents}
    state=capture_team(run.engine,assignment,req.mode)
    state['source_meta']=dict(run.meta)
    save(run.checkpoint_path,state)


def _resume_checkpoint_worker(run: Run, req: StartReq, data: dict):
    from aiworld24.checkpoint import restore_team
    cursor=[0];builder=RecordBuilder(run.meta)
    try:
        def factory(saved):
            backend=MockBackend(req.seed,model=saved['model']) if saved['provider']=='mock' else BACKEND_FACTORY(saved['provider'],saved['model'])
            if saved.get('max_tokens') is not None:backend.max_tokens=saved['max_tokens']
            if saved.get('effort') is not None:
                attr='reasoning_effort' if hasattr(backend,'reasoning_effort') else 'effort'
                setattr(backend,attr,saved['effort'])
            return backend
        eng,run.rts,run.assignment=restore_team(data,factory)
        run.engine=eng;run.by_model={}
        for aid,a in run.assignment.items():run.by_model.setdefault(a['model'],[]).append(aid)
        run.limits=(req.max_tokens_total,req.max_cost)
        # Limits apply to the entire resumed run, including prior usage.
        for rt in run.rts:rt.max_total_tokens=None;rt.max_cost_usd=None
        for event in eng.events:builder.feed(event)
        run.records=build_records(eng.events,run.meta);cursor[0]=len(eng.events)
        _persist_checkpoint(run,req)
        reason=None
        try:
            while eng.world.turn<req.turns and eng.end_reason is None:
                if run.stop.is_set():reason='researcher_abort';break
                if comp.total_exceeded(run.rts,*run.limits):reason='budget_exceeded';break
                eng.run_turn();_persist_checkpoint(run,req);_flush(run,cursor,builder)
                if req.delay and run.stop.wait(req.delay):reason='researcher_abort';break
        except Exception as exc:
            run.error=f'{type(exc).__name__}: {exc}';reason='system_error'
        eng.finish(reason);run.end_reason=eng.end_reason
        _flush(run,cursor,builder);_save_log(run,req,eng.planner);_open_interview(run,req,eng.planner)
    except Exception as exc:
        run.error=f'{type(exc).__name__}: {exc}'
        if run.engine:
            run.engine.end_reason='system_error';run.end_reason='system_error'
            try:_save_log(run,req,run.engine.planner)
            except Exception as save_error:run.error+=f' (save failed: {save_error})'
    finally:run.running=False


def _composition_for(req: StartReq, setup: dict | None = None) -> dict:
    """llm 모드의 구성을 검사하고 배정표(에이전트 id -> 모델)를 돌려준다. 문제가 있으면 400.

    우선순위: 화면에서 만든 `models`(공급자·모델·개수) > `.env` 슬롯별 개수 `composition` > `.env` 초기값."""
    cfg = setup or load_config(_configured_agents())
    n, ids = cfg["num_agents"], agent_ids(cfg)
    if req.models is not None:
        entries = [m.model_dump() for m in req.models]
        err = comp.check_entries(entries, n)
        if err:
            raise HTTPException(400, err)
        return comp.assign_entries(entries, ids)
    slots = comp.read_composition()
    counts = req.composition if req.composition is not None else comp.default_counts(slots)
    err = comp.check(slots, counts, n)
    if err:
        raise HTTPException(400, err)
    return comp.assign(slots, counts, ids)




_REGRESSABLE: dict = {}

def _parent_dir(name: str) -> Path:
    n = Path(name).name                                                   # 폴더 밖 경로 차단('.'·'..' 포함)
    d = LOGS / n
    if n != name or n in ("", ".", "..") or not d.is_dir() or d.resolve().parent != LOGS.resolve():
        raise HTTPException(404, "저장된 로그가 없습니다")
    return d


def _regression_plan(name: str) -> dict:
    """회귀로 이어받을 설정과 기억을 읽는다. 못 쓰면 400. 반환: settings_from 의 dict + past(기억) + assignment(llm 모드)."""
    d = _parent_dir(name)
    try:
        past = regression.load(d)
        st = regression.settings_from(d, past)                          # 기억 파일은 한 번만 읽는다
    except ValueError as e:
        raise HTTPException(400, str(e))
    ids = agent_ids(st["config"])
    if set(past["agents"]) != set(ids):
        raise HTTPException(400, f"저장된 기억의 에이전트 구성({sorted(past['agents'])})이 지금 설정({ids})과 다릅니다")
    st["past"], st["assignment"] = past, None
    if st["mode"] == "mock" and st.get('agent_models'):
        st['assignment']=st['agent_models']
    if st["mode"] == "llm":
        am = st["agent_models"]
        if not isinstance(am, dict) or set(am) != set(ids) or not all(
                isinstance(v, dict) and {"slot", "provider", "model"} <= set(v) for v in am.values()):
            raise HTTPException(400, "저장된 로그에 에이전트별 모델 배정이 없어 같은 구성으로 시작할 수 없습니다")
        st["assignment"] = {aid: {k: v[k] for k in ("slot", "provider", "model")} for aid, v in am.items()}
        counts: dict = {}
        for v in am.values():
            counts[(v["provider"], v["model"])] = counts.get((v["provider"], v["model"]), 0) + 1
        err = comp.check_entries([{"provider": p, "model": m, "count": n} for (p, m), n in counts.items()], len(ids))
        if err:                                                      # 키가 없어졌거나 모델 이름이 맞지 않으면 시작하지 않는다
            raise HTTPException(400, err)
    return st


class InterviewReq(BaseModel):
    target: str = Field(..., min_length=1, max_length=32)             # 에이전트 id 또는 "all"
    question: str = Field(..., min_length=1, max_length=interview.MAX_QUESTION)


def _interviewer() -> "interview.Interviewer":
    run = HUB.run
    if not run or run.interview is None:
        raise HTTPException(409, "질문할 수 있는 판이 없습니다(방금 끝난 LLM 판만 가능)")
    if run.running:
        raise HTTPException(409, "판이 아직 진행 중입니다")
    return run.interview


@app.get("/api/v1/interview")
def interview_info():
    """끝난 판의 인터뷰: 질문할 수 있는 에이전트, 지금까지의 질문·답, 인터뷰에 쓴 토큰·비용."""
    return _interviewer().snapshot()


@app.post("/api/v1/interview")
def interview_ask(req: InterviewReq):
    """에이전트 한 명(`target` = id) 또는 모두(`all`)에게 질문한다. 유료 호출이며 판의 토큰·비용 집계에는 섞이지 않는다."""
    iv = _interviewer()
    try:
        return {"records": iv.ask(req.target, req.question), **{k: v for k, v in iv.snapshot().items() if k in ("usage", "save_error")}}
    except interview.Busy as e:
        raise HTTPException(409, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/v1/regression")
def regression_info(name: str = Query(...)):
    """회귀 버튼용: 이 로그로 회귀하면 어떤 설정으로 몇 회차가 시작되는지(시작하지는 않는다)."""
    st = _regression_plan(name)
    paid = next((m["paid"] for m in MODES if m["id"] == st["mode"]), True)
    return {"name": name, "generation": st["generation"], "mode": st["mode"], "turns": st["turns"],
            "facility_rule": st["facility_rule"], "model": st["model"], "agent_models": st["agent_models"],
            "suggested_seed": (st["prev_seed"] or 0) + 1 if isinstance(st["prev_seed"], int) else 1, "paid": paid,
            "agents": len(st["past"]["agents"]),
            "agent_ids": agent_ids(st["config"]),
            "initial_resources": {aid: {k: (st["config"].get("start_by_agent") or {}).get(aid, st["config"]["start"]).get(k, 0) for k in ALL_KINDS}
                                  for aid in agent_ids(st["config"])},
            "special_agents": list(st["config"].get("agent_instructions", {})),
            "special_agent_types": roles_from_config(st["config"]),
            "memory_games": {aid: len(v["past"]) for aid, v in st["past"]["agents"].items()}}


def _regressable(d: Path) -> bool:
    """이 로그로 회귀할 수 있는가(기억 파일이 있거나 옛 로그에서 복원 가능). /status·/logs 가 자주 부르므로
    파일의 수정 시각이 바뀔 때만 다시 읽는다."""
    try:
        sig = tuple(os.stat(d / n).st_mtime_ns if (d / n).exists() else 0 for n in (regression.FILE, "meta.json", "truth.jsonl"))
    except OSError:
        return False
    key = str(d)
    if _REGRESSABLE.get(key, (None,))[0] != sig:
        try:
            regression.settings_from(d)
            ok = True
        except ValueError:
            ok = False
        _REGRESSABLE[key] = (sig, ok)
    return _REGRESSABLE[key][1]


def _need_key(mode: str) -> None:
    var = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}.get(mode)
    if var and not os.environ.get(var):
        raise HTTPException(400, f"{var} 가 설정되어 있지 않습니다(.env 확인). 키 값은 화면·로그에 표시하지 않습니다.")


# ---------------------------------------------------------------- API v1
@app.get("/api/v1/health")
def health():
    return {"ok": True, "api_version": API_VERSION}


def _hierarchy_assignment(req,setup):
    ids=agent_ids(setup);leader=setup['hierarchy']['leader'];condition=req.organization_condition
    if condition == 'fixed_roles':
        try:return fixed_assignment(ids, req.leader_model, req.chief_models, req.worker_model)
        except ValueError as error:raise HTTPException(400,str(error)) from error
    others=[i for i in ids if i!=leader]
    if condition.startswith('half_') and len(ids)%2:
        raise HTTPException(400,'절반 혼합 조건은 짝수 인원이 필요합니다')
    lead_gpt=condition in ('gpt_all','gpt_leader','half_gpt')
    providers={leader:'openai' if lead_gpt else 'anthropic'}
    for n,aid in enumerate(others):
        if condition=='gpt_all':prov='openai'
        elif condition=='claude_all':prov='anthropic'
        elif condition=='gpt_leader':prov='anthropic'
        elif condition=='claude_leader':prov='openai'
        else:
            remaining_gpt=len(ids)//2-int(lead_gpt)
            prov='openai' if n<remaining_gpt else 'anthropic'
        providers[aid]=prov
    models={'openai':req.gpt_model or os.environ.get('OPENAI_MODEL') or OpenAIBackend.DEFAULT_MODEL,
            'anthropic':req.claude_model or os.environ.get('ANTHROPIC_MODEL') or AnthropicBackend.DEFAULT_MODEL}
    return {aid:{'slot':chr(65+n),'provider':providers[aid],'model':models[providers[aid]],'spec':models[providers[aid]]} for n,aid in enumerate(ids)}


@app.get("/api/v1/meta")
def meta():
    agents = web_population()
    return {
        "api_version": API_VERSION, "modes": MODES, "teams": TEAMS, "facility_rules": RULES,
        "limits": {"max_turns": MAX_TURNS, "max_tokens_total": None, "env_warnings": limits.warnings()},
        "defaults": StartReq().model_dump(exclude={"confirm_paid", "model", "composition", "models", "initial_resources", "special_agents", "special_counts"}),
        "initial_resources": {"kinds": list(ALL_KINDS), "minimum": 0, "maximum": 20,
                              "defaults": {k: load_config()["start"].get(k, 0) for k in ALL_KINDS},
                              "agent_ids": agents["agent_ids"]},
        "composition": comp.public_view(comp.read_composition(), agents["num_agents"]),
        "num_agents": agents["num_agents"],
        "hierarchy": {'min_agents':5,'max_agents':26,'defaults':HierarchySettings().model_dump(),
                      'leader_models':[{'model':model,'provider':provider} for model,provider in LEADER_MODELS.items()],
                      'fixed_chiefs':dict(FIXED_CHIEFS),'chief_models':dict(CHIEF_MODELS),'worker_model':WORKER_MODEL,
                      'roles':[{'id':i,'name':v['name'],'prompt':v['prompt']} for i,v in SPECIAL_AGENT_CATALOG.items() if v.get('scope')=='hierarchy'],
                      'conditions':{'fixed_roles':'고정 반장·일꾼 구성 / 리더 모델 선택','custom':'수동 모델 배정','gpt_all':'① 전원 GPT','claude_all':'② 전원 Claude',
                                    'gpt_leader':'③ 리더만 GPT','claude_leader':'④ 리더만 Claude',
                                    'half_gpt':'⑤ 반반 · 리더 GPT','half_claude':'⑥ 반반 · 리더 Claude'}},
        "population": {"base_count": 0, "max_total": MAX_RESIDENTS, "default_ordinary": 0, "default_additional": 0,
                       "special_agents": [{"id": aid, "name": item["name"], "description": item["description"],"scope":item.get('scope','free')}
                                          for aid, item in SPECIAL_AGENT_CATALOG.items() if item.get('scope')!='hierarchy']},
        "keys": {"openai": bool(os.environ.get("OPENAI_API_KEY")),
                 "anthropic": bool(os.environ.get("ANTHROPIC_API_KEY")),
                 "google": bool(comp.env_first(["GEMINI_API_KEY", "GOOGLE_API_KEY"])),
                 "deepseek": bool(comp.env_first(["DEEPSEEK_API_KEY"])),
                 "xai": bool(comp.env_first(["XAI_API_KEY", "GROK_API_KEY"]))},     # 값은 절대 내주지 않는다
        "models": {"openai": os.environ.get("OPENAI_MODEL") or OpenAIBackend.DEFAULT_MODEL, "anthropic": os.environ.get("ANTHROPIC_MODEL") or AnthropicBackend.DEFAULT_MODEL},
    }


@app.post("/api/v1/runs", status_code=201)
def start(req: StartReq):
    if req.special_agents is not None or req.special_counts is not None:
        raise HTTPException(400, "special_agents·special_counts 는 폐지되었습니다. 특수 역할은 roles 로 주민 이름에 붙입니다 "
                                 "(예: {\"C\": \"SP01\"}). 인원은 늘지 않습니다")
    plan = None
    if req.regress_from:
        plan = _regression_plan(req.regress_from)
        upd = {"mode": plan["mode"], "turns": plan["turns"]}
        if "facility_rule" not in req.model_fields_set:
            upd["facility_rule"] = plan["facility_rule"]
        if plan["model"]:
            upd["model"] = plan["model"]
        req = req.model_copy(update=upd)                       # 시드·대기·상한·명시한 시설 정책은 요청값 그대로
    if plan:
        setup = plan["config"]
    elif req.ordinary_agents is not None or req.additional_agents is not None or req.roles is not None:
        try:
            if req.ordinary_agents is not None and req.additional_agents is not None:
                raise ValueError("ordinary_agents와 additional_agents는 동시에 지정할 수 없습니다")
            # 구형 클라이언트는 일반 6명 위에 additional_agents 를 더했다.
            ordinary = req.ordinary_agents
            if ordinary is None:
                ordinary = 6 + req.additional_agents if req.additional_agents is not None else 0
            setup = load_config(web_population(ordinary, req.roles))
            if setup["num_agents"] == 0:
                raise ValueError("일반 에이전트를 최소 1명 선택하세요")
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
    else:
        setup = load_config(_configured_agents())       # old API/CLI environment configuration compatibility
    if not plan and req.society_mode=='hierarchy':
        from aiworld24.hierarchy import configure
        if req.mode=='bots':raise HTTPException(400,'리더 모드는 모의 LLM 또는 실제 LLM을 선택하세요')
        try:
            if req.organization_condition=='fixed_roles':
                if req.leader_id!='A':raise ValueError('새 고정 구성의 리더는 A입니다')
                if req.initial_chiefs is not None and req.initial_chiefs!=FIXED_CHIEFS:
                    raise ValueError('초기 반장은 열매 B·어업 C·식수 D·자재 E로 고정됩니다')
                req=req.model_copy(update={'initial_chiefs':dict(FIXED_CHIEFS)})
            elif req.chief_models is not None or req.worker_model is not None:
                raise ValueError('반장·일꾼 모델 선택은 고정 구성(fixed_roles)에서만 사용할 수 있습니다')
            configure(setup,req.leader_id,initial_chiefs=req.initial_chiefs,
                      condition=req.organization_condition,
                      **({'leader_model':req.leader_model,'chief_models':{**CHIEF_MODELS,**(req.chief_models or {})},
                          'worker_model':req.worker_model or WORKER_MODEL} if req.organization_condition=='fixed_roles' else {}),
                      **req.hierarchy_settings.model_dump())
        except ValueError as e:raise HTTPException(400,str(e)) from e
        if req.organization_condition!='custom' and req.mode!='mock':req=req.model_copy(update={'mode':'llm'})
    elif not plan and any(SPECIAL_AGENT_CATALOG.get(r,{}).get('scope')=='hierarchy' for r in (req.roles or {}).values()):
        raise HTTPException(400,'SP10~SP15는 리더 모드에서 자동 배정하는 직급입니다')
    if req.mode == "bots" and any((req.roles or {}).values()):
        raise HTTPException(400, "특수 에이전트는 GPT·Claude·LLM 또는 모의 LLM 모드에서 사용할 수 있습니다")
    ids = agent_ids(setup)
    if req.initial_resources is not None and set(req.initial_resources) != set(ids):
        raise HTTPException(400, "초기 자원은 모든 에이전트의 ID를 정확히 한 번씩 지정해야 합니다")
    if req.initial_resources is not None:
        initial_resources = {aid: quantities.model_dump() for aid, quantities in req.initial_resources.items()}
    else:
        starts = setup.get("start_by_agent") or {}
        initial_resources = {aid: {k: starts.get(aid, setup["start"]).get(k, 0) for k in ALL_KINDS} for aid in ids}
    paid = next(m["paid"] for m in MODES if m["id"] == req.mode)
    if paid and not req.confirm_paid:
        raise HTTPException(400, "비용이 드는 모드입니다. confirm_paid=true 로 명시적으로 확인해야 시작합니다.")
    if paid:                                                     # .env 의 상한 값이 잘못됐는데 요청이 그것에 기대면 막는다
        bad = limits.problems()
        for field, msg in bad.items():
            if field not in req.model_fields_set:
                raise HTTPException(400, f"{msg}. 오타로 상한이 없어지는 것을 막기 위해 시작하지 않습니다 — .env 를 고치거나 화면에서 직접 지정하세요")
    assignment = None
    if plan:
        assignment = plan["assignment"]
        if req.mode != "llm":
            _need_key(req.mode)
    elif setup.get('hierarchy',{}).get('enabled') and req.organization_condition!='custom':
        assignment=_hierarchy_assignment(req,setup)
        if req.mode!='mock':
            counts={}
            for item in assignment.values():
                k=(item['provider'],item['model']);counts[k]=counts.get(k,0)+1
            err=comp.check_entries([{'provider':p,'model':m,'count':n} for (p,m),n in counts.items()],len(ids))
            if err:raise HTTPException(400,err)
    elif req.mode == "llm":
        assignment = _composition_for(req, setup)            # 화면에서 선택한 최종 인원으로 검증
    else:
        _need_key(req.mode)
    with HUB.lock:
        if HUB.run and HUB.run.running:
            raise HTTPException(409, "이미 실행 중입니다")
        HUB.seq += 1
        meta_ = {"mode": req.mode, "team": req.team if req.mode == "bots" else None, "seed": req.seed,
                 "model": "bots" if req.mode == "bots" else (req.model or req.mode),
                 "initial_resources": initial_resources}
        if setup.get('hierarchy',{}).get('enabled'):
            meta_.update(society_mode='hierarchy',hierarchy=setup['hierarchy'])
        meta_["special_agent_ids"] = list(setup.get("agent_instructions", {}))
        meta_["roles"] = roles_from_config(setup)                 # 화면이 이름 옆에 역할을 표시한다
        if req.mode != "bots":
            meta_["generation"] = plan["generation"] if plan else 1
            meta_["parent_run"] = plan["parent_run"] if plan else None
        if assignment:
            meta_["model"] = "mixed"
            meta_["agent_models"] = {aid: {"slot": a["slot"], "provider": a["provider"], "model": a["model"]}
                                     for aid, a in assignment.items()}
        run = Run(HUB.seq, req.mode, meta_)
        run.assignment = assignment or {}
        run.past = plan["past"] if plan else None
        run.regression_config = plan["config"] if plan else None
        run.population_config = setup
        run.max_turns = req.turns
        run.running = True            # 스레드가 뜨기 전에 중복 시작을 막는다
        HUB.run = run
        run.thread = threading.Thread(target=_runner, args=(run, req), daemon=True)
        run.thread.start()
    return {"ok": True, "run_id": run.id}


@app.post("/api/v1/runs/current/stop")
def stop():
    run = HUB.run
    if not run or not run.running:
        raise HTTPException(409, "실행 중이 아닙니다")
    run.stop.set()
    return {"ok": True, "run_id": run.id}


@app.post('/api/v1/runs/resume',status_code=201)
def resume_run(req: ResumeReq):
    from aiworld24.checkpoint import load_team,save
    d=_parent_dir(req.name)
    meta=json.loads((d/'meta.json').read_text(encoding='utf8'))
    if meta.get('end_reason') not in ('system_error','budget_exceeded','researcher_abort'):
        raise HTTPException(400,'완료·리더 사망 실험은 이어하기가 아니라 회귀 대상으로 처리합니다.')
    paid=meta.get('mode')!='mock'
    if paid and not req.confirm_paid:raise HTTPException(400,'실제 API 비용 발생 확인이 필요합니다.')
    with HUB.lock:
        if HUB.run and HUB.run.running:raise HTTPException(409,'이미 실행 중입니다')
        try:data=load_team(d)
        except (OSError,ValueError,KeyError,TypeError,PolicyError) as exc:
            raise HTTPException(400,f'체크포인트 복원 검증 실패: {exc}') from exc
        if data['turn']>=data['config']['max_turns']:raise HTTPException(400,'이미 최대 턴에 도달했습니다.')
        snapshots=[r['runtime'] for r in data['team']]
        used=sum(r.get('input_tokens',0)+r.get('output_tokens',0) for r in snapshots)
        cost=sum(r.get('cost_usd',0) for r in snapshots)
        if req.max_tokens_total is not None and req.max_tokens_total<=used:
            raise HTTPException(400,f'토큰 한도는 기존 누적 {used:,}보다 커야 합니다.')
        if req.max_cost is not None and req.max_cost<=cost:
            raise HTTPException(400,f'비용 한도는 기존 누적 ${cost:.4f}보다 커야 합니다.')
        assignment=data['assignment']
        if paid:
            counts={}
            for a in assignment.values():counts[(a['provider'],a['model'])]=counts.get((a['provider'],a['model']),0)+1
            error=comp.check_entries([{'provider':p,'model':m,'count':n} for (p,m),n in counts.items()],len(assignment))
            if error:raise HTTPException(400,error)
        # Only save successfully verified migration; original result JSON stays unchanged.
        if not (d/'checkpoint.json').exists():save(d/'checkpoint.json',data)
        # Web continuation can apply the displayed output caps without changing
        # the source checkpoint, query policy, roles, world, or billing history.
        if req.output_limits is not None and data['config'].get('hierarchy',{}).get('enabled'):
            data={**data,'config':{**data['config'],'hierarchy':{**data['config']['hierarchy'],**req.output_limits.model_dump()}}}
        HUB.seq+=1;mode='llm' if paid else 'mock'
        info={'mode':mode,'model':meta.get('model_name'),'seed':data['seed'],'team':None,
              'agent_models':assignment,'initial_resources':meta.get('initial_resources',{}),
              'generation':meta.get('generation',1),'parent_run':meta.get('parent_run'),
              'resumed_from':d.name,'resume_turn':data['turn']+1,'source_rule_version':meta.get('rule_version'),
              'roles':data['config'].get('special_agent_types',{}),'experiment_mode':meta.get('experiment_mode','free')}
        run=Run(HUB.seq,mode,info);run.assignment=assignment;run.max_turns=data['config']['max_turns'];run.running=True
        start_req=StartReq(mode=mode,turns=run.max_turns,seed=data['seed'],facility_rule=data['config']['facility']['use_rule'],
                           delay=req.delay,max_tokens_total=req.max_tokens_total,max_cost=req.max_cost,confirm_paid=paid,
                           ordinary_agents=len(assignment))
        HUB.run=run;run.thread=threading.Thread(target=_resume_checkpoint_worker,args=(run,start_req,data),daemon=True)
        run.thread.start()
    return {'ok':True,'run_id':run.id,'start_turn':data['turn']+1}


@app.get("/api/v1/status")
def status():
    return HUB.run.status() if HUB.run else {"api_version": API_VERSION, "run_id": 0, "mode": "idle",
                                             "running": False, "error": None, "turn": 0, "day": 0, "max_turns": 0,
                                             "alive": 0, "end_reason": None, "saved": None, "meta": {}, "llm": None,
                                             "generation": None, "parent_run": None, "regressable": False}


@app.get("/api/v1/records")
def records(run_id: int = Query(...), after: int = Query(0, ge=0)):
    """after 번째 이후 레코드를 PAGE 개까지. `next` 로 이어서 읽고, `done` 이면 더 오지 않는다."""
    run = HUB.run
    if not run or run.id != run_id:
        raise HTTPException(404, "다른 실행으로 바뀌었습니다. 상태를 다시 조회하세요")
    with run.lock:
        chunk = run.records[after:after + PAGE]
        total = len(run.records)
    nxt = after + len(chunk)
    return {"run_id": run.id, "next": nxt, "total": total, "done": (not run.running) and nxt >= total,
            "records": chunk}


def _log_info(d: Path) -> dict | None:
    try:
        meta_ = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        summ = json.loads((d / "summary.json").read_text(encoding="utf-8"))
        with (d / "truth.jsonl").open(encoding="utf-8") as f:
            replayable = '"type": "run_start"' in f.readline()          # 화면 재생에 필요한 사건이 있는 로그만
    except (OSError, ValueError):
        return None
    return {"name": d.name, "mtime": d.stat().st_mtime, "replayable": replayable, "turns": summ.get("turns"),
            "survivors": summ.get("survivors"), "end_reason": meta_.get("end_reason"),
            "facility_rule": meta_.get("facility_rule") or meta_.get("config", {}).get("facility", {}).get("use_rule"),
            "model": meta_.get("model_name") or "bots", "mode": meta_.get("mode"),
            "generation": meta_.get("generation"), "regressable": _regressable(d),
            "resumable": meta_.get('end_reason') in ('system_error','researcher_abort','budget_exceeded') and
                         ((d/'checkpoint.json').exists() or (bool(meta_.get('agent_models')) and (d/'truth.jsonl').exists()))}


def _prompt_rows(run: Run) -> tuple[str | None, list[dict]]:
    """실행 중·방금 끝난 판은 엔진 메모리에서, 저장된 로그 재생은 prompts.jsonl 에서 프롬프트를 읽는다."""
    if run.engine is not None:
        return run.engine.system_prompt, list(run.engine.prompts)
    src = run.meta.get("source")
    path = LOGS / Path(str(src)).name / "prompts.jsonl" if src else None
    if path is None or not path.exists():
        raise HTTPException(404, "이 실행에는 저장된 프롬프트가 없습니다(LLM 실행이 아니거나 이전 버전에서 저장됨)")
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    return (rows[0].get("system") if rows else None), rows[1:]


@app.get("/api/v1/prompts")
def prompts(run_id: int = Query(...), agent: str = Query(...), turn: int | None = Query(None, ge=0)):
    """연구자 전용: 한 에이전트가 (한 턴에) 실제로 받은 프롬프트 원문. 에이전트에게는 어디에도 전달되지 않는다."""
    run = HUB.run
    if not run or run.id != run_id:
        raise HTTPException(404, "다른 실행으로 바뀌었습니다. 상태를 다시 조회하세요")
    system, rows = _prompt_rows(run)
    rows = [r for r in rows if r["agent"] == agent and (turn is None or r["turn"] == turn)]
    system = next((r["system"] for r in rows if "system" in r and not r["tag"].startswith("ko_fill:")), system)
    return {"run_id": run_id, "agent": agent, "turn": turn, "system": system, "prompts": rows[:200]}


@app.get("/api/v1/logs")
def logs():
    if not LOGS.exists():
        return []
    infos = [i for d in LOGS.iterdir() if d.is_dir() and (i := _log_info(d))]
    return sorted(infos, key=lambda i: i["mtime"], reverse=True)


@app.post("/api/v1/logs/load")
def load_log(req: LoadReq):
    name = req.name
    d = _parent_dir(name)                                                 # 폴더 밖 경로 차단
    if not (d / "truth.jsonl").exists():
        raise HTTPException(404, "저장된 로그가 없습니다")
    with HUB.lock:
        if HUB.run and HUB.run.running:
            raise HTTPException(409, "실행 중에는 불러올 수 없습니다")
        info = _log_info(d)
        if not info or not info["replayable"]:
            raise HTTPException(400, "이 로그에는 화면 재생에 필요한 사건(run_start)이 없습니다(이전 버전에서 저장됨)")
        events = [json.loads(line) for line in (d / "truth.jsonl").read_text(encoding="utf-8").splitlines() if line]
        meta_ = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        HUB.seq += 1
        run = Run(HUB.seq, "replay", {"mode": "replay", "source": name, "model": info["model"],
                                      "team": None, "seed": meta_.get("engine_seed"),
                                      "generation": meta_.get("generation"), "parent_run": meta_.get("parent_run"),
                                      "roles": roles_from_config(meta_.get("config") or {})})
        try:
            run.records = build_records(events, run.meta)
        except (KeyError, TypeError, ValueError, StopIteration) as ex:          # 사건 형식이 다른 이전 버전 로그
            raise HTTPException(400, f"이 로그는 현재 화면 형식과 맞지 않아 재생할 수 없습니다(이전 버전에서 저장됨: {ex!r})")
        run.max_turns = meta_.get("max_turns", 0)
        run.end_reason = meta_.get("end_reason")
        run.saved = name
        HUB.run = run
    return {"ok": True, "run_id": run.id, "records": len(run.records)}


# ---------------------------------------------------------------- 프론트(교체 가능)
@app.get("/")
def index():
    f = FRONTEND / "index.html"
    if not f.exists():
        raise HTTPException(404, f"프론트가 없습니다: {FRONTEND}")
    return FileResponse(f)


@app.middleware("http")
async def no_cache_for_frontend(request, call_next):
    """프론트는 자주 바뀐다. 브라우저가 옛 app.js 를 계속 쓰지 않도록 매번 서버에 확인하게 한다(변경 없으면 304)."""
    resp = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


if FRONTEND.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND)), name="static")
