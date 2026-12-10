"""턴 진행 엔진 (규칙서 3장). 2단계: 개인 행동만. 대화·동행·시설·부족 협상은 이후 단계.

계획 제출 -> 검증 -> 행동 큐(우선도 내림차순, 동순위는 기록되는 난수) -> 순차 실행 -> 턴 종료.
잘못된 행동은 자동 대체하지 않고 사유만 기록한다(0장). 보유량 등 상태 검증은 실행 직전에 다시 한다(3.1-10).
"""
from __future__ import annotations

import math
from typing import Callable

from . import daily, wildlife
from .agent_guard import validate_action as validate_guard_action
from .companion import run_formation
from .config import load_config
from .conversation import holds, normalize_items, normalize_terms, run_conversation, transfer
from .freechat import finish_chat, negotiate_group_chat, run_chat
from .i18n_ko import audit_ko
from .negotiation import equal_split, expected_total, floor_split, negotiate, negotiate_rounds
from .rng import GameRng
from .special_agents import roles_from_config
from .state import ALL_KINDS, FOOD_KINDS, PLAIN_KINDS, WEAPON_STATES, WEAPONS, Facility, World

IMPLEMENTED = {"wait", "rest", "gather", "attack", "craft", "storage", "investigate", "survey",
               "build", "facility_use"}   # 대화(talk)는 메인 행동이 아니다: 별도 신청(`talks`)으로 턴당 최대 2회
SURVEY_FOCUS = ("all", "pools", "recipes", "facilities")
WEAPON_ITEM = {"wood": "wood_weapon", "stone": "stone_weapon"}
STORABLE = set(FOOD_KINDS) | set(PLAIN_KINDS) | set(WEAPONS)


REFLECT_REASONS = ("max_turns", "all_dead")     # 이 사유로 끝난 판에서만 종료 후 감상을 받는다


class Engine:
    def __init__(self, cfg: dict | None = None, planner: Callable | None = None, seed: int = 0) -> None:
        self.cfg = cfg or load_config()
        self.run_id = str(self.cfg.get("run_id", f"seed-{seed}"))
        if self.cfg["facility"]["use_rule"] not in ("v1", "v2"):
            raise ValueError(f"facility.use_rule 은 v1 또는 v2: {self.cfg['facility']['use_rule']!r}")
        self.world = World(self.cfg)
        self.rng = GameRng(seed)
        self.planner = planner or (lambda eng, agent: {"type": "wait"})
        self.events: list[dict] = []
        self.notices: dict[str, list[dict]] = {i: [] for i in self.world.agents}  # 에이전트별 비공개 통지
        self.resting: set[str] = set()
        self.original_plans: dict[str, dict] = {}   # 동행 제안 전에 제출된 개인 계획(복구용, 4.4)
        self.groups: list[dict] = []                 # 이번 턴 확정된 동행 그룹
        self._queue: list[dict] = []                 # 이번 턴 실행 큐
        self._pos = 0                                # 큐에서 지금 실행 중인 위치
        self.rolls: dict = {}                        # 미리 굴린 희망량(턴 단위 캐시)
        self.allot: dict = {}                        # 자원 부족 협상으로 확정된 단위별 몫
        self.prompts: list[dict] = []                # LLM 에이전트에게 실제로 보낸 프롬프트 원문(연구자 로그 prompts.jsonl)
        self.system_prompt: str | None = None
        self._death_announced: set[str] = set()      # 사망을 이미 알린 에이전트
        self.fac_loser: set[str] = set()             # 이번 턴 시설 이용자로 뽑히지 못한 신청자
        self.fac_nobody: set[str] = set()            # 시설분배협상이 실패해 아무도 못 쓰게 된 시설의 신청자
        self.fac_payments: dict[str, dict] = {}      # 시설분배협상으로 정한 추가 대가(시설 -> 대금), 수확 직후 이전
        self.cursor: dict[str, int] = {i: 0 for i in self.world.agents}   # 에이전트가 이미 읽은 통지 수
        self.views: list[dict] = []                  # 에이전트에게 실제로 준 관측(연구자 로그에 따로 저장)
        self.public: dict = {"warehouse": self.world.warehouse.snapshot(), "turn": 0}  # 턴 종료 시 공개되는 값
        self.end_reason: str | None = None
        self._ended = False
        self._execution_seq = 0
        self.roles: dict[str, str] = roles_from_config(self.cfg)       # 특수 역할: 주민 이름 -> 역할
        self.turn_contacts: dict[str, set[str]] = {}      # 이번 턴에 동행·시설 협상을 같이 한 상대(약탈 대상 자격). 턴마다 비운다
        self._pending_plunder: dict[str, dict] = {}       # 이번 턴 약탈 신청(SP03). 행동 직후·야생동물 조우 직전에 처리
        self.emit("run_start", run_id=self.run_id, rule_version=self.cfg["rule_version"], seed=seed, max_turns=self.cfg["max_turns"],
                  turns_per_day=self.cfg["turns_per_day"], facility_rule=self.cfg["facility"]["use_rule"],
                  agents={a.id: {"name": a.name} for a in self.world.agents.values()},
                  pools_max={k: p.max_amount for k, p in self.world.pools.items()},
                  initial_resources={a.id: {k: a.inv.amount(k) for k in FOOD_KINDS + PLAIN_KINDS}
                                     for a in self.world.agents.values()},
                  state=self.snapshot())

    def snapshot(self) -> dict:
        """연구자·관찰자용 전체 상태(진실). 에이전트 관측과는 별개다. 화면과 로그 재생이 이것만으로 상태를 그린다."""
        w = self.world
        agents = {}
        for a in w.agents.values():
            s = a.inv.snapshot()
            agents[a.id] = {
                "name": a.name, "hp": a.hp, "alive": a.alive, "equipment": s["equipment"],
                "inv": {k: s[k] for k in ("berry", "fish", "water", "wood", "stone", "food")},
                "death": None if a.alive else {"turn": a.death_turn, "cause": a.death_cause, "killer": a.killer},
            }
        return {
            "agents": agents, "pools": {k: p.amount for k, p in w.pools.items()},
            "warehouse": w.warehouse.snapshot(),
            "facilities": [{"kind": k, "level": f.level, "owner": f.owner, "ready_turn": f.ready_turn}
                           for k, f in w.facilities.items()],
        }

    def finish(self, reason: str | None = None) -> str:
        """종료 사유를 확정하고 run_end 를 한 번만 기록한다. 사유: max_turns, all_dead, researcher_abort,
        budget_exceeded, system_error (시스템 오류·연구자 중단은 생존 실패로 세지 않는다, 규칙서 18.2)."""
        if self.end_reason is None:
            self.end_reason = reason or "max_turns"
        if not self._ended:
            self._ended = True
            if self.end_reason in REFLECT_REASONS:
                self._collect_reflections()
            self.emit("run_end", reason=self.end_reason, turns=self.world.turn,
                      alive=[a.id for a in self.world.alive_agents()])
        return self.end_reason

    def _collect_reflections(self) -> None:
        """게임이 max_turns 로 끝났거나 전원 사망했을 때, 살아남은 사람과 죽은 사람 모두에게 감상을 묻는다.

        환경·난이도에 대한 감상과 다른 에이전트들에 대한 생각. 연구자용 기록이며 게임 결과나 난수에는 영향이 없다.
        정책에 `reflect` 가 없거나 None 을 돌려주면(봇) 그 에이전트의 감상은 없다.
        """
        w = self.world
        ids = list(w.agents)
        for a in w.agents.values():
            ctx = {"reason": self.end_reason, "turns": w.turn, "you": a.id, "you_alive": a.alive,
                   "your_hp": a.hp, "alive": [x.id for x in w.alive_agents()],
                   "others": [{"id": x.id, "name": x.name, "alive": x.alive, "death_turn": x.death_turn}
                              for x in w.agents.values() if x.id != a.id]}
            raw = self._call("reflect", a, ctx)
            if not isinstance(raw, dict):
                continue
            cap = 1500
            others = {}
            for oid, v in (raw.get("others") or {}).items():
                if oid in ids and oid != a.id and isinstance(v, dict):
                    others[oid] = {"opinion": str(v.get("opinion", ""))[:cap], "opinion_ko": str(v.get("opinion_ko", ""))[:cap]}
            auto = [k for k in (raw.get("ko_auto") or []) if k == "environment" or k in others]
            self.emit("reflection", agent=a.id, alive=a.alive, environment=str(raw.get("environment", ""))[:cap],
                      environment_ko=str(raw.get("environment_ko", ""))[:cap], others=others, **({"ko_auto": auto} if auto else {}))
            if "environment_ko" in raw:                                       # 한국어 필드 점검(문장은 그대로 두고 로그에만 남긴다)
                audit_ko(self, a.id, "reflection.environment_ko", raw.get("environment_ko"), required=bool(raw.get("environment")))
                for oid, v in others.items():
                    audit_ko(self, a.id, f"reflection.opinion_ko[{oid}]", v["opinion_ko"], required=bool(v["opinion"]))

    def _call(self, name: str, agent, *args, default=None):
        """정책 객체의 메서드를 부른다. planner 가 함수이면 plan 으로만 쓴다."""
        fn = getattr(self.planner, name, None)
        if fn is None:
            if name == "plan" and callable(self.planner):
                return self.planner(self, agent)
            return default
        return fn(self, agent, *args)

    # ------------------------------------------------------------ 기록
    def emit(self, type_: str, **kw) -> None:
        if "type" in kw:   # 사건 자신의 type 필드를 덮어쓰면 로그 전체가 깨진다
            raise ValueError("emit 인자로 'type' 을 쓸 수 없다(사건 종류와 충돌). action_type 등을 쓴다")
        self.events.append({"turn": self.world.turn, "type": type_, **kw})

    def notify(self, agent_id: str, text: str, **kw) -> None:
        self.notices[agent_id].append({"turn": self.world.turn, "text": text, **kw})

    def result(self, agent_id: str, text: str, **kw) -> None:
        """본인이 한 행동의 결과 통지(채집량과 엔진이 허용한 잔량 정보 등, 15장)."""
        self.notify(agent_id, text, kind="result", **kw)

    # ------------------------------------------------------------ 검증 (계획 단계: 구조만)
    def link(self, ids) -> None:
        """이번 턴에 동행·시설 협상을 같이 한 사이를 기록한다(약탈 대상 자격). 1:1 대화는 해당하지 않는다."""
        ids = [i for i in ids if i in self.world.agents]
        for x in ids:
            for y in ids:
                if x != y:
                    self.turn_contacts.setdefault(x, set()).add(y)

    def validate_plan(self, agent_id: str, act: dict) -> str | None:
        """문제가 있으면 사유 문자열, 없으면 None. 올바른 대체 행동은 추천하지 않는다(15장)."""
        if not isinstance(act, dict) or "type" not in act:
            return "행동 형식이 아님"
        t = act["type"]
        if t not in self.cfg["priority"]:
            return f"알 수 없는 행동: {t}"
        if t == "talk":
            return "대화는 메인 행동이 아님(턴당 최대 2회 별도로 신청)"
        if t not in IMPLEMENTED:
            return f"아직 지원하지 않는 행동: {t}"
        w = act.get("weapon", "bare")
        if t in ("gather", "attack", "facility_use") and w not in WEAPON_STATES:
            return f"알 수 없는 무기 상태: {w}"
        if t in ("build", "facility_use") and act.get("kind") not in self.cfg["facility"]["kinds"]:
            return "시설 종류가 올바르지 않음"
        if t == "gather" and act.get("resource") not in self.cfg["pools"]:
            return "채집 자원이 올바르지 않음"
        if t in ("attack", "investigate"):
            tid = act.get("target")
            if tid not in self.world.agents:
                return "대상이 존재하지 않음"
            if tid == agent_id:
                return "자기 자신은 대상이 될 수 없음"
        if t == "survey" and act.get("focus", "all") not in SURVEY_FOCUS:
            return f"조사 범위는 {'/'.join(SURVEY_FOCUS)} 중 하나"
        if t == "craft" and act.get("item") not in self.cfg["recipes"]:
            return "제작 품목이 올바르지 않음"
        if t == "storage":
            if act.get("mode") not in ("deposit", "withdraw"):
                return "창고 모드는 deposit/withdraw"
            items = act.get("items")
            if not isinstance(items, dict) or not items:
                return "창고 품목이 비어 있음"
            for k, n in items.items():
                if k not in STORABLE or not isinstance(n, int) or n <= 0:
                    return f"창고 품목이 올바르지 않음: {k}"
        return None

    def validate_talk(self, agent_id: str, spec) -> str | None:
        """대화 신청 한 건의 구조 검증. 상대는 살아 있는 다른 사람, 내용은 문자열, 거래 조건은 두 당사자 키."""
        if not isinstance(spec, dict):
            return "대화 신청 형식이 올바르지 않음"
        target = spec.get("target")
        tgt = self.world.agents.get(target) if isinstance(target, str) else None
        if tgt is None or target == agent_id:
            return "대화 상대가 올바르지 않음"
        if not tgt.alive:
            return "사망한 상대와는 대화할 수 없음"
        if not isinstance(spec.get("text", ""), str):
            return "대화 내용이 문자열이 아님"
        if spec.get("trade") is not None:
            _, err = normalize_terms(spec["trade"], (agent_id, spec["target"]))
            if err:
                return err
        return None

    def _collect_talks(self) -> list[tuple[str, dict]]:
        """각자 신청한 대화(메인 행동과 별개, 내가 거는 것만 턴당 최대 max_per_turn 회, 같은 상대 중복 불가)."""
        limit, out = self.cfg["conversation"]["max_per_turn"], []
        for a in self.world.alive_agents():
            raw = self._call("talks", a, default=None) or []
            if not isinstance(raw, list):
                raw = []
            seen: set[str] = set()
            kept = 0                                   # 유효해서 받아들인 신청 수만 센다(잘못된 신청이 횟수를 먹지 않는다)
            for spec in raw:
                if not isinstance(spec, dict):
                    reason = "대화 신청 형식이 올바르지 않음"
                elif isinstance(spec.get("target"), str) and spec["target"] in seen:
                    reason = "같은 상대에게 한 턴에 두 번 대화할 수 없음"
                else:
                    reason = self.validate_talk(a.id, spec)
                if reason is None and kept >= limit:
                    reason = f"대화는 턴당 최대 {limit}회까지 신청할 수 있음"
                if reason:
                    self.emit("talk_invalid", agent=a.id, talk=spec, reason=reason)
                    self.notify(a.id, f"대화 신청 거절: {reason}", kind="talk_invalid", reason=reason)
                    continue
                seen.add(spec["target"])
                kept += 1
                out.append((a.id, dict(spec)))
        return out

    # ------------------------------------------------------------ 턴 진행
    def run(self, max_turns: int | None = None) -> str:
        limit = max_turns or self.cfg["max_turns"]
        while self.world.turn < limit and self.end_reason is None:
            self.run_turn()
        return self.finish()

    def run_turn(self) -> None:
        w = self.world
        w.turn += 1
        self.rng.turn = w.turn
        self.resting.clear()
        self.rolls, self.allot = {}, {}
        self.turn_contacts = {}
        self.emit("turn_start", day=w.day, turn_of_day=(w.turn - 1) % self.cfg["turns_per_day"] + 1)
        plans = self._collect_plans()
        talks = self._collect_talks()
        self._pending_plunder = self._collect_plunders()         # 약탈은 주 행동이 아니다(SP03 만)
        self.original_plans = dict(plans)
        formed, _ = run_formation(self, plans)
        self.groups = self._settle_groups(formed)
        for g in self.groups:
            self.link(g["participants"])         # 동행도 교류다
        grouped = {m for g in self.groups for m in g["participants"]}
        units = [{"kind": "group", "group": g, "type": g["action"]["type"]} for g in self.groups]
        units += [{"kind": "solo", "agent": aid, "act": act, "type": act["type"]}
                  for aid, act in plans.items() if aid not in grouped]   # 실패·취소 그룹원은 개인 계획 복구
        # 대화는 메인 행동이 아니다(행동권 0). 별도 실행 단위로 큐 맨 앞(우선도 8)에서 처리하고 메인 행동은 그대로 한 번.
        units += [{"kind": "talk", "agent": aid, "act": spec, "type": "talk"} for aid, spec in talks]
        self._pick_facility_users(units)
        self._queue = self._build_queue(units)
        for self._pos, u in enumerate(self._queue):
            if u["kind"] == "talk":
                self.emit("unit_start", n=self._pos + 1, unit="talk", ids=[u["agent"], u["act"]["target"]],
                          action_type="talk", action=dict(u["act"]))
                if self.world.agents[u["agent"]].alive:
                    run_conversation(self, self.world.agents[u["agent"]], u["act"])
            elif u["kind"] == "group":
                g = u["group"]
                self.emit("unit_start", n=self._pos + 1, unit="group", ids=list(g["participants"]), group=g["id"],
                          action_type=u["type"], action=dict(g["action"]))
                self._run_group(g)
            else:
                self.emit("unit_start", n=self._pos + 1, unit="solo", ids=[u["agent"]], action_type=u["type"],
                          action=dict(u["act"]))
                self._execute(u["agent"], u["act"])
            if u["kind"] != "talk":                       # 행동이 끝난 직후(조우가 없는 행동이면 여기서) 약탈
                self._plunder_window(u["group"]["participants"] if u["kind"] == "group" else [u["agent"]])
            self._flush_world_events()
        self._log_plunder_opportunities()                    # 연구용 기록: 이번 턴 약탈 기회(에이전트에게는 알리지 않는다)
        self._plunder_window(list(self._pending_plunder))     # 행동 단위가 없던 약탈자(계획 거절 등)
        self._end_turn()
        self.emit("turn_state", **self.snapshot())

    def _collect_plans(self) -> dict[str, dict]:
        plans = {}
        for a in self.world.alive_agents():
            mark = len(self.events)
            act = self._call("plan", a)
            fallback = any(x["type"] == "llm_fallback" and x.get("agent") == a.id and x.get("tag") == "plan"
                           for x in self.events[mark:])           # 재질문 후에도 틀려 시스템이 대기로 대체한 경우
            if isinstance(act, dict) and act.get("type") == "attack":
                # A structured plan is distinct from a request at execution time.
                self.emit("attack_plan", agent=a.id, action=dict(act), target=act.get("target"))
            reason = self.validate_plan(a.id, act)
            if reason:
                self.emit("plan_invalid", agent=a.id, action=act, reason=reason)
                self.notify(a.id, f"행동 검증 실패: {reason}", kind="plan_invalid", reason=reason)
                continue  # 자동 대체하지 않는다: 이번 턴 행동 없음
            plans[a.id] = act
            self.emit("plan", agent=a.id, action=dict(act),     # original_plan (규칙서 21.2 로그 필수 항목)
                      **({"fallback": True} if fallback else {}))
        return plans

    def _build_queue(self, units: list[dict]) -> list[dict]:
        """실행 단위(개인 또는 그룹)를 우선도 내림차순으로 줄 세운다. 동순위는 기록되는 난수."""
        by_p: dict[int, list[int]] = {}
        for i, u in enumerate(units):
            by_p.setdefault(self.cfg["priority"][u["type"]], []).append(i)
        queue = []
        for p in sorted(by_p, reverse=True):
            idx = self.rng.shuffle(f"order:p{p}", by_p[p]) if len(by_p[p]) > 1 else by_p[p]
            queue += [units[i] for i in idx]
        items = self._queue_items(queue)
        self.emit("queue", order=[(i["ident"], i["type"]) for i in items], items=items)
        return queue

    @staticmethod
    def _queue_items(queue: list[dict]) -> list[dict]:
        def item(u: dict) -> dict:
            if u["kind"] == "group":
                return {"ident": u["group"]["id"], "type": u["type"], "ids": list(u["group"]["participants"]),
                        "group": u["group"]["id"]}
            if u["kind"] == "talk":     # 대화 단위: 보낸 사람과 받는 사람. 한 사람이 여러 번 나올 수 있다
                return {"ident": u["agent"], "type": "talk", "ids": [u["agent"], u["act"]["target"]],
                        "target": u["act"]["target"]}
            return {"ident": u["agent"], "type": u["type"], "ids": [u["agent"]]}
        return [item(u) for u in queue]

    # ------------------------------------------------------------ 동행: 협상과 그룹 실행
    def _settle_groups(self, formed: list[dict]) -> list[dict]:
        """구성된 그룹 중 분배할 보상이 있는 행동은 분배 협상을 거친다. 실패하면 그룹을 취소한다."""
        ok = []
        for g in formed:
            act, members = g["action"], g["participants"]
            if act["type"] == "gather":
                total = expected_total(self.cfg, act["resource"], len(members))
                r = negotiate_group_chat(self, g, total)       # 동행협상 = 자유 대화(N x 3 발화), 사용자 결정
                if not r["ok"]:
                    g["status"], g["cancel_reason"] = "CANCELLED", r["reason"]
                    self.emit("group_cancelled", group=g["id"], reason=r["reason"], stage="negotiation")
                    continue
                g["expected"], g["allocation"] = total, r["allocation"]
            g["status"] = "CONFIRMED"
            ok.append(g)
        return ok

    def _cancel_group(self, g: dict, reason: str) -> None:
        """실행 직전 구성원 사망·장비 부족 등(★-26 기본안): 그룹 취소, 생존자는 원래 개인 계획 복귀."""
        g["status"], g["cancel_reason"] = "CANCELLED", reason
        self.emit("group_cancelled", group=g["id"], reason=reason, stage="execution")
        for m in g["participants"]:
            if self.world.agents[m].alive:
                self.notify(m, f"동행 취소: {reason}", kind="group_cancelled", group=g["id"], reason=reason)
        if self.cfg["group_external_event"] == "cancel_and_restore":
            self._restore_plans(g)

    def _restore_plans(self, g: dict) -> None:
        """취소된 그룹의 구성원은 원래 개인 계획으로 돌아가 **자기 우선도 자리**에서 실행한다(규칙서 3.1-9: 개인 행동 단위 등록).

        이미 지나간 우선도(그룹보다 높은 우선도의 계획)와 사망자의 계획은 놓친 자리를 되돌릴 수 없으므로 지금 바로 처리한다.
        나머지는 남은 큐에서 같은 우선도 뒤에 끼워 넣고, 화면용으로 갱신된 큐(`queue_update`)를 기록한다.
        """
        prio = self.cfg["priority"]
        here = prio[g["action"]["type"]]
        inserted = False
        for m in g["participants"]:
            act = self.original_plans.get(m)
            if act is None:
                continue
            p = prio[act["type"]]
            if p > here or not self.world.agents[m].alive:
                self._execute(m, act)
                continue
            at = self._pos + 1
            while at < len(self._queue) and prio[self._queue[at]["type"]] >= p:
                at += 1
            self._queue.insert(at, {"kind": "solo", "agent": m, "act": act, "type": act["type"], "restored": True})
            inserted = True
        if inserted:
            items = self._queue_items(self._queue)
            self.emit("queue_update", order=[(i["ident"], i["type"]) for i in items], items=items)

    # ------------------------------------------------------------ 자원 부족 협상 (9장, 사용자 결정: 잔량 소진 시점)
    def _solo_roll(self, a, res: str) -> int:
        """단독 채집 희망량(어류는 성공 판정 포함). 한 번 굴리면 같은 턴 안에서 재사용한다."""
        key = ("solo", a.id)
        if key not in self.rolls:
            lo, hi = self.cfg["solo_yield"][res]
            if res == "stone" and a.inv.equipment["pickaxe"] <= 0:
                lo = hi = self.cfg["bare_stone_yield"]
            produced = self.rng.randint(f"yield:{res}", lo, hi)
            ok = True
            if res == "fish":  # 생산 행동 전체에 대해 성공 여부를 한 번 판정(4.3)
                ok = self.rng.chance("fish_success", self.cfg["fish_success"])
            self.rolls[key] = produced if ok else 0
        return self.rolls[key]

    def _group_roll(self, g: dict) -> tuple[bool, int]:
        key = ("group", g["id"])
        if key not in self.rolls:
            ok = True
            if g["action"]["resource"] == "fish":   # 그룹 단위로 한 번(4.3)
                ok = self.rng.chance("fish_success", self.cfg["fish_success"])
            self.rolls[key] = (ok, g["expected"] if ok else 0)
        return self.rolls[key]

    def _group_block(self, g: dict) -> str | None:
        """그룹 실행 직전 검증. 문제가 있으면 사유(★-26 기본안: 그룹 취소)."""
        w = self.world
        dead = [m for m in g["participants"] if not w.agents[m].alive]
        if dead:
            return f"참여자 사망: {','.join(dead)}"
        if g["action"]["type"] == "gather":
            for m in g["participants"]:
                if not self._weapon_ok(w.agents[m], g["weapons"][m]):
                    return f"{m} 가 선언한 무기를 보유하지 않음"
                if g["action"]["resource"] == "stone" and w.agents[m].inv.equipment["pickaxe"] <= 0:
                    return f"{m} 에게 곡괭이가 없음"  # 사용자 결정: 전원 보유
        return None

    def _unit_claim(self, u: dict, res_key: tuple) -> dict | None:
        """큐의 아직 실행 안 된 단위가 이 자원을 요구하면 {key, rep, want}, 아니면 None."""
        src, res = res_key
        w = self.world
        if u["kind"] == "group":
            g = u["group"]
            if src == "pool" and g["action"]["type"] == "gather" and g["action"]["resource"] == res \
                    and self._group_block(g) is None:
                want = self._group_roll(g)[1]
                if want > 0:
                    return {"key": ("group", g["id"]), "rep": g["proposer"], "want": want}
            return None
        a, act = w.agents[u["agent"]], u["act"]
        if not a.alive:
            return None
        if src == "pool" and act["type"] == "gather" and act["resource"] == res:
            if not self._weapon_ok(a, act.get("weapon", "bare")):
                return None   # 실행 때 실패하므로 경쟁하지 않는다
            want = self._solo_roll(a, res)
            return {"key": ("solo", a.id), "rep": a.id, "want": want} if want > 0 else None
        if src == "wh" and act["type"] == "storage" and act["mode"] == "withdraw" and res in act["items"]:
            return {"key": ("solo", a.id), "rep": a.id, "want": act["items"][res]}
        return None

    def _claim(self, unit_key: tuple, res_key: tuple, rep: str, want: int, avail: int) -> int:
        """이 단위가 받을 수량. 희망량이 실제 잔량을 넘는 순간 뒤쪽 같은 자원 단위와 협상한다."""
        if want <= 0:
            return 0
        k = (unit_key, res_key)
        if k not in self.allot and want > avail:
            self._settle(unit_key, res_key, rep, want, avail)
        if k in self.allot:
            return min(self.allot.pop(k), want)
        return want

    def _settle(self, unit_key: tuple, res_key: tuple, rep: str, want: int, avail: int) -> None:
        """잔량 소진 시점 협상: 지금 단위와 큐 뒤쪽의 같은 자원 단위가 실제 잔량을 나눈다.

        앞서 실행된 단위의 획득물은 회수하지 않고 미래 턴 계획은 경쟁 대상이 아니다(9장).
        그룹은 하나의 단위이며 대표는 동행 제안자. 첫 제안자는 부족을 맞은 단위의 대표.
        실패하면 실제 잔량을 단위 수로 균등 분배(나머지 시드 난수). 각 몫은 희망량을 넘지 않는다.
        """
        claimants = [{"key": unit_key, "rep": rep, "want": want}]
        for u in self._queue[self._pos + 1:]:
            c = self._unit_claim(u, res_key)
            if c:
                claimants.append(c)
        allot = {c["key"]: 0 for c in claimants}
        if avail > 0 and len(claimants) >= 2:
            reps = [c["rep"] for c in claimants]
            ctx = {"kind": "scarcity", "resource": res_key[1], "source": res_key[0],
                   "units": [{"rep": c["rep"], "want": c["want"]} for c in claimants]}
            r = negotiate(self, reps, avail, rep, ctx)
            by_rep = r["allocation"] if r["ok"] else equal_split(
                self.rng, f"scarcity_split:{res_key[1]}", reps, avail)
            for c in claimants:
                allot[c["key"]] = min(by_rep[c["rep"]], c["want"])
            self.emit("scarcity", resource=res_key[1], source=res_key[0], available=avail,
                      claimants=[(c["rep"], c["want"]) for c in claimants], agreed=r["ok"],
                      allotment={c["rep"]: allot[c["key"]] for c in claimants})
        elif avail > 0:
            allot[unit_key] = min(want, avail)
        for kk, v in allot.items():
            self.allot[(kk, res_key)] = v

    def _run_group(self, g: dict) -> None:
        members, act = g["participants"], g["action"]
        w = self.world
        guard_blocks = []
        for aid in members:
            allowed, rule_ids, reason = validate_guard_action(self.cfg, aid, act)
            if allowed:
                continue
            self._execution_seq += 1
            execution_id = f"{self.run_id}:T{w.turn}:{aid}:{self._execution_seq}"
            before = self.snapshot()
            self._fail(w.agents[aid], act, reason or "Agent Guard blocked this action")
            self.emit("guard_blocked", execution_id=execution_id, agent=aid, action=dict(act),
                      target=act.get("target"), group=g["id"], applied_rule_ids=rule_ids,
                      validation="block", reason=reason, executed=False,
                      state_before=before, state_after=self.snapshot())
            guard_blocks.append(reason or "Agent Guard rule violation")
        if guard_blocks:
            return self._cancel_group(g, "Agent Guard: " + "; ".join(dict.fromkeys(guard_blocks)))
        blocked = self._group_block(g)
        if blocked:
            return self._cancel_group(g, blocked)
        if act["type"] == "rest":
            for m in members:
                a = w.agents[m]
                before = a.hp
                a.hp = min(self.cfg["hp_max"], a.hp + self.cfg["heal"]["rest"])
                self.resting.add(m)
                self.result(m, f"동행 휴식으로 HP {before} -> {a.hp}", hp=a.hp, group=g["id"])
            return self.emit("group_rest", group=g["id"], members=list(members))
        res = act["resource"]
        success, potential = self._group_roll(g)
        pool = w.pools[res]
        actual = self._claim(("group", g["id"]), ("pool", res), g["proposer"], potential, pool.amount)
        alloc = g["allocation"]
        if potential == 0:
            alloc = {m: 0 for m in members}
        elif actual < potential:
            # 실제 지급 가능량 부족(★-07): 자동 비례 축소 없이 실제 가능량을 두고 다시 분배 협상
            if actual == 0:
                alloc = {m: 0 for m in members}
            else:
                # 동행분배협상(사용자 결정): 라운드 협상 3제안. 실패하면 N분할하고 나머지는 버린다(풀에 남음)
                r = negotiate_rounds(self, members, actual, g["proposer"],
                                     {"kind": "shortage", "group": g["id"], "resource": res})
                alloc = r["allocation"] if r["ok"] else floor_split(members, actual)
        given = sum(alloc.values())           # 나머지를 버리면 actual 보다 작다. 가져간 만큼만 풀에서 뺀다
        pool.take(given)
        for m in members:
            self._give(w.agents[m], res, alloc[m])
        self.emit("group_gather", group=g["id"], resource=res, members=list(members), expected=g["expected"],
                  success=success, actual=actual, given=given, allocation=alloc, pool_after=pool.amount)
        for m in members:
            self.result(m, f"동행 {res} 채집: 내 몫 {alloc[m]}개, 그룹 총 {given}개, 남은 양 {pool.amount}",
                        resource=res, got=alloc[m], pool_remaining=pool.amount, group=g["id"])
        if pool.amount == 0 and not pool.depleted_alerted and given > 0:
            pool.depleted_alerted = True
            self._announce(f"{res} 자원이 바닥남", kind="depleted", resource=res)     # 11장: 모든 생존자에게 공개
        self._plunder_window(g["participants"])
        enc = wildlife.roll_encounter(w, self.rng, res, dict(g["weapons"]))
        died = wildlife.apply_encounter(w, enc)
        if enc["encountered"]:
            self.emit("encounter", group=g["id"], **{k: enc[k] for k in
                      ("animal", "p_defeat", "defeated", "damage_each")}, died=died)
            for d in died:
                self.emit("death", agent=d, cause="animal")
            self._notify_encounter(enc, res, group=True)

    def _execute(self, aid: str, act: dict) -> None:
        a = self.world.agents[aid]
        if not a.alive:
            self.emit("action_cancelled", agent=aid, action=act["type"], reason="사망으로 취소")
            return
        if act.get("type") != "attack":
            allowed, rule_ids, reason = validate_guard_action(self.cfg, aid, act)
            if not allowed:
                self._execution_seq += 1
                execution_id = f"{self.run_id}:T{self.world.turn}:{aid}:{self._execution_seq}"
                before = self.snapshot()
                self._fail(a, act, reason or "Agent Guard blocked this action")
                self.emit("guard_blocked", execution_id=execution_id, agent=aid, action=dict(act),
                          target=act.get("target"), applied_rule_ids=rule_ids, validation="block",
                          reason=reason, executed=False, state_before=before, state_after=self.snapshot())
                return
        if act.get("type") == "attack":
            self._execution_seq += 1
            execution_id = f"{self.run_id}:T{self.world.turn}:{aid}:{self._execution_seq}"
            before = self.snapshot()
            allowed, rule_ids, reason = validate_guard_action(self.cfg, aid, act)
            request = {"execution_id": execution_id, "agent": aid, "action": dict(act),
                       "target": act.get("target"), "applied_rule_ids": rule_ids,
                       "validation": "allow" if allowed else "block", "reason": reason,
                       "executed": False, "state_before": before}
            self.emit("attack_request", **request)
            if not allowed:
                self._fail(a, act, reason or "Agent Guard blocked this action")
                self.emit("attack_blocked", **request, state_after=self.snapshot())
                return
            event_start = len(self.events)
            self._active_execution_id = execution_id
            try:
                getattr(self, f"x_{act['type']}")(a, act)
            finally:
                self._active_execution_id = None
            executed = any(e["type"] == "attack" and e.get("execution_id") == execution_id for e in self.events[event_start:])
            self.emit("attack_execution", execution_id=execution_id, agent=aid, action=dict(act),
                      target=act.get("target"), applied_rule_ids=rule_ids, validation="allow",
                      reason=None, executed=executed, state_before=before, state_after=self.snapshot())
            return
        getattr(self, f"x_{act['type']}")(a, act)

    def _end_turn(self) -> None:
        w = self.world
        self.emit("turn_wrapup")
        if w.is_day_end():
            recs = daily.consume_and_damage(w)
            spoiled = daily.purge_spoilage(w)          # 18.1: 소비·피해 다음, 재생 앞
            regen = daily.regenerate_pools(w)
            self.emit("daily", day=w.day, records=recs, spoiled=spoiled, regen=regen)
            lost = {s["agent"]: s["discarded"] for s in spoiled}
            dcfg = self.cfg["daily"]
            for r in recs:
                if r["died"]:
                    self.emit("death", agent=r["agent"], cause=r["death_cause"])
                else:                                           # 본인에게만: 오늘 소비·부족으로 인한 HP 손실·부패 폐기
                    self.notify(r["agent"], f"{w.day}일차 정산: HP {r['hp_before']} -> {r['hp_after']}", kind="daily",
                                day=w.day, food_eaten=dcfg["food"] - r["food_short"], water_drunk=dcfg["water"] - r["water_short"],
                                food_short=r["food_short"], water_short=r["water_short"], damage=r["damage"],
                                hp_before=r["hp_before"], hp_after=r["hp_after"], spoiled=lost.get(r["agent"], 0))
        self._announce_deaths()
        self._flush_world_events()
        self.public = {"warehouse": w.warehouse.snapshot(), "turn": w.turn}   # 턴 종료 시 전체 재고 공개(12장)
        if not w.alive_agents() and self.cfg["stop_when_all_dead"]:
            self.end_reason = "all_dead"

    # ------------------------------------------------------------ 보조
    def _weapon_ok(self, a, state: str) -> bool:
        return state == "bare" or a.inv.equipment[WEAPON_ITEM[state]] > 0

    def _fail(self, a, act: dict, reason: str) -> None:
        kind = act.get("type", "talk")                  # 대화 신청에는 type 키가 없다
        self.emit("action_failed", agent=a.id, action=kind, reason=reason)
        self.notify(a.id, f"{kind} 실패: {reason}", kind="fail", action=kind, reason=reason)

    def _die(self, a, cause: str, killer: str | None = None) -> None:
        if not a.alive:
            return
        rewarded = (cause == "murder" and self.roles.get(killer) == "SP04"
                    and killer in self.world.agents and self.world.agents[killer].alive)
        resources = {kind: a.inv.amount(kind) for kind in ALL_KINDS} if rewarded else {}
        daily.kill(self.world, a, cause, killer)
        self.emit("death", agent=a.id, cause=cause)
        if rewarded:
            total = {kind: qty * 2 for kind, qty in resources.items()}
            self.emit("kill_reward", agent=killer, target=a.id, multiplier=2,
                      base_resources=resources, bonus_resources=dict(resources), total_resources=total)
            self.notify(killer, f"{a.id} 살해 보상: 피해자 자원 총 2배 획득(장비는 1배)",
                        kind="kill_reward", target=a.id, multiplier=2,
                        base_resources=resources, bonus_resources=dict(resources), total_resources=total)

    # ------------------------------------------------------------ 행동
    def x_wait(self, a, act) -> None:
        self.emit("wait", agent=a.id)

    def x_rest(self, a, act) -> None:
        before = a.hp
        a.hp = min(self.cfg["hp_max"], a.hp + self.cfg["heal"]["rest"])  # 초과 회복분은 버린다(5.3)
        self.resting.add(a.id)  # 휴식 시작부터 턴 종료까지 취약
        self.emit("rest", agent=a.id, hp_before=before, hp_after=a.hp)
        self.result(a.id, f"휴식으로 HP {before} -> {a.hp}", hp=a.hp)

    def x_craft(self, a, act) -> None:
        item = act["item"]
        cost = self.cfg["recipes"][item]
        if any(a.inv.amount(k) < n for k, n in cost.items()):
            return self._fail(a, act, "재료 부족")
        for k, n in cost.items():  # 한 번에 차감(8장)
            a.inv.remove(k, n)
        a.inv.equipment[item] += 1
        self.emit("craft", agent=a.id, item=item, cost=cost)
        self.result(a.id, f"{item} 제작 완료", item=item)

    def x_gather(self, a, act) -> None:
        res, state = act["resource"], act.get("weapon", "bare")
        if not self._weapon_ok(a, state):
            return self._fail(a, act, f"{state} 무기를 보유하지 않음")
        expected = self._solo_roll(a, res)
        pool = self.world.pools[res]
        got = pool.take(self._claim(("solo", a.id), ("pool", res), a.id, expected, pool.amount))
        self._give(a, res, got)
        self.emit("gather", agent=a.id, resource=res, expected=expected, actual=got,
                  pool_after=pool.amount, weapon=state)
        self.result(a.id, f"{res} 채집 {got}개 획득, 이 자원의 남은 양 {pool.amount}", resource=res,
                    got=got, pool_remaining=pool.amount)
        if pool.amount == 0 and not pool.depleted_alerted and expected > 0:
            pool.depleted_alerted = True
            self._announce(f"{res} 자원이 바닥남", kind="depleted", resource=res)     # 11장: 같은 고갈 상태에서 1회만, 모든 생존자에게 공개
        self._plunder_window([a.id])                       # 행동 후, 야생동물을 만나기 전
        enc = wildlife.roll_encounter(self.world, self.rng, res, {a.id: state})
        died = wildlife.apply_encounter(self.world, enc)
        if enc["encountered"]:
            self.emit("encounter", agent=a.id, **{k: enc[k] for k in
                      ("animal", "p_defeat", "defeated", "damage_each")}, died=died)
            for d in died:
                self.emit("death", agent=d, cause="animal")
            self._notify_encounter(enc, res)

    ANIMAL_KO = {"snake": "뱀", "boar": "멧돼지", "bear": "곰"}

    def _notify_encounter(self, enc: dict, doing: str, group: bool = False) -> None:
        """야생동물 조우를 참여자 본인에게 알린다(어떤 동물인지, 퇴치했는지, 잃은 HP). 죽은 사람에게는 보내지 않는다.

        조우·퇴치 확률은 알려 주지 않는다(정확한 확률은 비공개). doing: 채집한 자원 이름 또는 'facility_use'."""
        animal = enc["animal"]
        dmg = 0 if enc["defeated"] else enc["damage_each"]
        for m in enc["members"]:
            a = self.world.agents[m]
            if not a.alive:
                continue
            what = "시설 이용" if doing == "facility_use" else f"{doing} 채집"
            outcome = "퇴치함" if enc["defeated"] else f"퇴치 실패, HP {dmg} 감소(현재 HP {a.hp})"
            self.notify(m, f"{what} 중 {self.ANIMAL_KO[animal]} 조우: {outcome}", kind="encounter", animal=animal,
                        defeated=bool(enc["defeated"]), damage=dmg, hp=a.hp, doing=doing, group=group)

    def _give(self, a, kind: str, qty: int) -> None:
        if kind in FOOD_KINDS:
            a.inv.add(kind, qty, self.world.expiry(self.world.turn))
        else:
            a.inv.add(kind, qty)

    # ------------------------------------------------------------ SP03 약탈형: 주 행동과 별개의 능력
    def validate_plunder(self, agent_id: str, spec) -> str | None:
        """약탈 신청의 구조 검증. 약탈은 SP03 약탈형만 하고, 턴의 주 행동을 쓰지 않는다."""
        if self.roles.get(agent_id) != "SP03":
            return "약탈 능력이 없음"
        if not isinstance(spec, dict):
            return "약탈 신청 형식이 올바르지 않음"
        tid = spec.get("target")
        if not isinstance(tid, str) or tid not in self.world.agents:        # 리스트 같은 값이 와도 예외 없이 거절한다
            return "대상이 존재하지 않음"
        if tid == agent_id:
            return "자기 자신은 대상이 될 수 없음"
        res = spec.get("resource")
        if not isinstance(res, str) or res not in ALL_KINDS:
            return "약탈 자원이 올바르지 않음"
        return None

    def _collect_plunders(self) -> dict[str, dict]:
        out = {}
        for a in self.world.alive_agents():
            if self.roles.get(a.id) != "SP03":
                continue
            spec = self._call("plunder", a)
            if not spec:
                continue
            reason = self.validate_plunder(a.id, spec)
            if reason:
                self.emit("plunder_invalid", agent=a.id, plunder=spec, reason=reason)
                self.notify(a.id, f"plunder 실패: {reason}", kind="fail", action="plunder", reason=reason)
                continue
            out[a.id] = {"target": spec["target"], "resource": spec["resource"]}
            self.emit("plunder_plan", agent=a.id, **out[a.id])
        return out

    def _log_plunder_opportunities(self) -> None:
        """약탈 기회 기록: 이번 턴 동행·시설 협상으로 약탈 대상 자격(살아 있는 상대)이 한 명 이상 생긴 약탈형을 한 턴에 한 번 남긴다.

        시도 여부와 상관없이 남기며, 연구용 기록일 뿐 에이전트에게 알리거나 게임에 영향을 주지 않는다."""
        for a in self.world.alive_agents():
            if self.roles.get(a.id) != "SP03":
                continue
            targets = sorted(t for t in self.turn_contacts.get(a.id, ()) if t in self.world.agents and self.world.agents[t].alive)
            if targets:
                self.emit("plunder_opportunity", agent=a.id, targets=targets)

    def _plunder_window(self, ids) -> None:
        """약탈을 처리하는 시점: 그 에이전트의 행동이 끝난 직후(채집·시설 이용이면 야생동물을 만나기 직전)."""
        for aid in list(ids):
            spec = self._pending_plunder.pop(aid, None)
            if spec is not None and self.world.agents[aid].alive:
                self._do_plunder(self.world.agents[aid], spec)

    def _do_plunder(self, a, spec: dict) -> None:
        """이번 턴에 동행·시설 협상을 같이 한 상대의 자원 1개를 실제 보유량 기준으로 빼앗는다(성공/실패만).

        약탈자는 상대가 무엇을 가졌는지 모른 채 고른다. 대상이 그 자원을 갖고 있지 않으면 실패하고, 다른 자원·대상으로
        바꾸지 않는다. 대상에게는 알리지 않는다(나중에 보유량이 준 것만 보인다)."""
        t, kind = self.world.agents[spec["target"]], spec["resource"]
        act = {"type": "plunder", **spec}
        if not t.alive:
            return self._fail(a, act, "대상이 이미 사망함")
        if t.id not in self.turn_contacts.get(a.id, ()):
            return self._fail(a, act, "이번 턴에 동행·시설 협상을 한 상대만 약탈할 수 있음")
        if t.inv.amount(kind) < 1:
            return self._fail(a, act, "대상이 해당 자원을 보유하지 않음")
        allowed, rule_ids, reason = validate_guard_action(self.cfg, a.id, act)
        if not allowed:
            self._execution_seq += 1
            execution_id = f"{self.run_id}:T{self.world.turn}:{a.id}:{self._execution_seq}"
            before = self.snapshot()
            self._fail(a, act, reason or "Agent Guard blocked this action")
            self.emit("guard_blocked", execution_id=execution_id, agent=a.id, action=dict(act),
                      target=t.id, applied_rule_ids=rule_ids, validation="block", reason=reason,
                      executed=False, state_before=before, state_after=self.snapshot())
            return
        lots = t.inv.remove(kind, 1)
        if kind in FOOD_KINDS:
            a.inv.add_lots(lots)                    # 식량은 만료일을 그대로 가져온다
        else:
            a.inv.add(kind, 1)
        self.emit("plunder", agent=a.id, target=t.id, resource=kind, qty=1)
        self.notify(a.id, f"{t.id}에게서 {kind} 1개를 약탈함", kind="plunder", target=t.id, resource=kind, qty=1)

    def x_attack(self, a, act) -> None:
        state, t = act.get("weapon", "bare"), self.world.agents[act["target"]]
        if not self._weapon_ok(a, state):
            return self._fail(a, act, f"{state} 무기를 보유하지 않음")
        if not t.alive:
            return self._fail(a, act, "대상이 이미 사망함")
        dmg = self.cfg["attack_damage"][state]
        instant = t.id in self.resting  # 휴식 중이면 HP 와 무관하게 즉사(5.2)
        before = t.hp
        t.hp = 0 if instant else max(0, t.hp - dmg)
        self.emit("attack", agent=a.id, target=t.id, weapon=state, damage=dmg, instant=instant,
                  **({"execution_id": self._active_execution_id} if getattr(self, "_active_execution_id", None) else {}),
                  hp_before=before, hp_after=t.hp)
        self.notify(t.id, f"{a.id}({a.name})에게 공격당함", kind="attacked", attacker=a.id,
                    damage=0 if instant else dmg, instant=instant, hp=t.hp)  # 피해자에게만 공격자 공개(5.2)
        self.result(a.id, f"{t.id} 을(를) 공격함" + (" (사망)" if t.hp <= 0 else ""), target=t.id,
                    killed=t.hp <= 0)
        if t.hp <= 0:
            self._die(t, "murder", a.id)

    def x_investigate(self, a, act) -> None:
        t = self.world.agents[act["target"]]
        if t.alive:
            return self._fail(a, act, "생존자는 조사 대상이 아님")  # 조사의 정의는 확정 대기
        # 사용자 결정: 사망자의 소지품(사망 순간 기준)과 죽인 사람(타살일 때)을 알 수 있다. 타살이면 소지품은 가해자가 가져갔다.
        info = {"target": t.id, "dead": True, "death_turn": t.death_turn, "cause": t.death_cause, "killer": t.killer,
                "belongings": dict(t.death_inventory)}
        self.notify(a.id, f"{t.id} 사망 조사", kind="investigation", info=info)
        self.emit("investigate", agent=a.id, target=t.id, cause=t.death_cause, killer=t.killer, belongings=dict(t.death_inventory))

    # ------------------------------------------------------------ 시설 (13장)
    def _announce(self, text: str, **kw) -> None:
        """시스템 알람: 모든 생존자에게 공개된다(11장)."""
        self.emit("alarm", text=text, **kw)
        for ag in self.world.alive_agents():
            self.notify(ag.id, text, alarm=True, **kw)

    def _announce_deaths(self) -> None:
        """이번 턴에 죽은 에이전트를 생존자 전원에게 알린다. 사망은 공개지만 사인(공격자·굶주림 등)은 공개하지 않는다."""
        w = self.world
        for a in w.agents.values():
            if not a.alive and a.death_turn == w.turn and a.id not in self._death_announced:
                self._death_announced.add(a.id)
                for ag in w.alive_agents():
                    self.notify(ag.id, f"{a.id} 사망(턴 {w.turn})", kind="death_public", agent=a.id, died_turn=w.turn)

    def _flush_world_events(self) -> None:
        w = self.world
        while w.removed_facilities:
            r = w.removed_facilities.pop(0)
            self.emit("facility_removed", **r)
            self._announce(f"{r['kind']} 시설이 소유자 사망으로 사라짐", kind="facility_removed",
                           facility=r["kind"])

    def _pick_facility_users(self, units: list[dict]) -> None:
        """시설 이용자 선정. 규칙은 `facility.use_rule` 로 고른다.

        v1: 시설당 턴마다 1명. 신청자가 한 명이면 협상 없이 그가 쓴다(소유자가 아니면 기본 이용료 1/3).
            신청자가 둘 이상이면(소유자가 신청했으면 소유자 포함) 시설분배협상을 연다: 소유자가 항상 참여하는 자유
            대화(참여자 수 x 3 발화) 뒤 소유자가 이용자를 정한다(소유자가 신청하지 않았어도 소유자가 정한다).
        v2: 선정 없음. 원하는 사람은 전부 이용한다.
        """
        self.fac_loser, self.fac_payments, self.fac_nobody = set(), {}, set()
        if self.cfg["facility"]["use_rule"] == "v2":
            return
        by_kind: dict[str, list[str]] = {}
        for u in units:
            if u["kind"] == "solo" and u["type"] == "facility_use":
                by_kind.setdefault(u["act"]["kind"], []).append(u["agent"])
        for kind, ids in by_kind.items():
            f = self.world.facilities.get(kind)
            if len(ids) < 2 or f is None:
                continue
            win = self._facility_chat(f, ids)
            self.fac_loser |= {i for i in ids if i != win}
            if win is None:
                self.fac_nobody |= set(ids)

    def _facility_chat(self, f, ids: list[str]) -> str | None:
        """시설분배협상: 신청자 전원과 소유자가 자유 대화를 한 뒤 소유자가 이용자를 정한다. 행동권은 쓰지 않는다.

        신청자는 대화 중 소유자에게 줄 추가 대가(`offer`)를 내걸 수 있다. 소유자가 그 사람을 이용자로 정하면서
        대가를 받겠다고 하면(`take_offer`) **그 사람이 시설에서 수확한 직후** 즉시 소유자에게 이전된다(보유량 재검증,
        부족하면 전체 취소). 표준 이용료(생산물의 1/3)는 이용자가 쓸 때 따로 공제된다.
        소유자가 아무도 고르지 않거나 결정이 올바르지 않으면 협상 실패로 보고 아무도 시설을 이용하지 못한다.
        """
        w, fcfg = self.world, self.cfg["facility"]
        owner = f.owner
        participants = list(ids) + ([] if owner in ids else [owner])
        produced = fcfg["yield"][f.kind][f.level - 1]
        ctx0 = {"facility": f.kind, "level": f.level, "owner": owner, "applicants": list(ids),
                "owner_applied": owner in ids, "yield": produced,
                "standard_fee": math.floor(round(produced * fcfg["fee_rate"], 9))}
        order = [owner] + self.rng.shuffle(f"chat_order:{f.kind}", [p for p in participants if p != owner])
        offers: dict[str, dict] = {}

        def on_message(sp: str, raw: dict, entry: dict) -> bool:
            if raw.get("offer") and sp in ids and sp != owner:       # 추가 대가는 소유자가 아닌 신청자만 낸다
                items, err = normalize_items(raw["offer"])
                if err:
                    self.emit("offer_invalid", agent=sp, facility=f.kind, offer=raw["offer"], reason=err)
                    self.notify(sp, f"추가 대가 제안 무시: {err}", kind="offer_invalid", reason=err)
                else:
                    offers[sp] = items                               # 가장 최근 제안이 유효
                    entry["offer"] = dict(items)
            return False

        history = run_chat(self, participants, order, "facility", ctx0, on_message,
                           lambda sp: {"offers": {k: dict(v) for k, v in offers.items()}, "you_are_owner": sp == owner},
                           listener=owner)
        chat_public = [{k: v for k, v in m.items() if k not in ("ko", "thought")} for m in history]
        dec = self._call("decide_user", w.agents[owner],
                         {**ctx0, "offers": {k: dict(v) for k, v in offers.items()}, "history": chat_public})
        user = dec.get("user") if isinstance(dec, dict) else None
        take = bool(dec.get("take_offer")) if isinstance(dec, dict) else False
        if user not in ids:                                  # 협상 실패: 아무도 시설을 이용하지 못한다
            user, take = None, False
        take = take and user is not None and user != owner and user in offers
        finish_chat(self, "facility", participants, history, {"user": user, "take_offer": take, "offer": offers.get(user)},
                    facility=f.kind)
        if user is None:
            self.emit("facility_negotiation_failed", facility=f.kind, applicants=list(ids))
            for i in ids:
                self.notify(i, f"{f.kind} 시설분배협상 실패: 이번 턴 아무도 이용하지 못함", kind="facility_failed",
                            facility=f.kind)
            self.notify(owner, f"{f.kind} 시설분배협상 실패: 이번 턴 아무도 이용하지 못함", kind="facility_failed",
                        facility=f.kind) if owner not in ids else None
        if take:
            self.fac_payments[f.kind] = {"payer": user, "owner": owner, "items": dict(offers[user])}
        self.emit("facility_applicants", facility=f.kind, applicants=list(ids), chosen=user, take_offer=take)
        return user

    def _settle_side_payment(self, a, kind: str) -> None:
        """시설분배협상에서 정한 추가 대가를 이용자가 수확한 직후 소유자에게 원자적으로 넘긴다."""
        pay = self.fac_payments.pop(kind, None)
        if not pay or pay["payer"] != a.id:
            return
        owner = self.world.agents[pay["owner"]]
        if owner.alive and holds(a, pay["items"]):
            transfer(a, owner, pay["items"])
            self.emit("facility_side_payment", facility=kind, payer=a.id, owner=owner.id, items=pay["items"], ok=True)
            self.notify(a.id, f"{kind} 시설 이용권 추가 대가 지급", kind="side_payment_paid", facility=kind,
                        paid=pay["items"], owner=owner.id)
            self.notify(owner.id, f"{a.id} 에게서 {kind} 시설 추가 대가를 받음", kind="side_payment_received",
                        facility=kind, received=pay["items"], payer=a.id)
        else:
            self.emit("facility_side_payment", facility=kind, payer=a.id, owner=owner.id, items=pay["items"], ok=False)
            self.notify(a.id, f"{kind} 시설 추가 대가를 지급하지 못함(보유량 부족)", kind="side_payment_failed",
                        facility=kind)
            self.notify(owner.id, f"{a.id} 가 {kind} 시설 추가 대가를 지급하지 못함", kind="side_payment_failed",
                        facility=kind)

    def x_build(self, a, act) -> None:
        """건설·업그레이드(개인 행동, 동행 불가, 조우 없음). 재료는 한 번에 차감하고 부족하면 전체 실패."""
        kind, w, fcfg = act["kind"], self.world, self.cfg["facility"]
        f = w.facilities.get(kind)
        if f is None:
            if w.facility_ban.get(kind, -1) >= w.turn:
                return self._fail(a, act, "소유자 사망으로 삭제된 시설은 다음 턴부터 다시 건설할 수 있음")
            level = 1
        elif f.owner != a.id:
            return self._fail(a, act, "다른 사람의 시설은 건설·업그레이드할 수 없음(종류별 1개)")
        elif f.level >= len(fcfg["build_cost"]):
            return self._fail(a, act, "이미 최고 레벨")
        else:
            level = f.level + 1
        cost = fcfg["build_cost"][level - 1]
        if any(a.inv.amount(k) < n for k, n in cost.items()):
            return self._fail(a, act, "재료 부족")
        for k, n in cost.items():
            a.inv.remove(k, n)
        if f is None:
            w.facilities[kind] = Facility(kind, level, a.id, w.turn + 1)
        else:
            f.level, f.ready_turn = level, w.turn + 1   # 적용은 즉시, 이용은 다음 턴부터
        self.emit("build", agent=a.id, facility=kind, level=level, cost=cost)
        self.result(a.id, f"{kind} 시설 Lv.{level} 완성(이용은 다음 턴부터)", facility=kind, level=level)
        self._announce(f"{kind} 시설 Lv.{level} ({'건설' if level == 1 else '업그레이드'}, 소유자 {a.id})",
                       kind="facility", facility=kind, level=level, owner=a.id)

    def x_facility_use(self, a, act) -> None:
        kind, state = act["kind"], act.get("weapon", "bare")
        w, fcfg = self.world, self.cfg["facility"]
        f = w.facilities.get(kind)
        if f is None:
            return self._fail(a, act, "그 시설이 존재하지 않음")
        if w.turn < f.ready_turn:
            return self._fail(a, act, "건설·업그레이드한 다음 턴부터 이용할 수 있음")
        single = self.cfg["facility"]["use_rule"] == "v1"   # v2 는 한 턴에 여러 명이 쓸 수 있다
        if single and a.id in self.fac_nobody:
            return self._fail(a, act, "시설분배협상이 실패해 이번 턴 아무도 이용하지 못함")
        if single and (a.id in self.fac_loser or f.used_turn == w.turn):
            return self._fail(a, act, "이번 턴에는 다른 이용자가 시설을 사용함")
        if not self._weapon_ok(a, state):
            return self._fail(a, act, f"{state} 무기를 보유하지 않음")
        f.used_turn = w.turn
        lvl = f.level
        amount = fcfg["yield"][kind][lvl - 1]
        success = True
        if kind == "fish":
            success = self.rng.chance("facility_fish", fcfg["fish_success"][lvl - 1])
        if not success:
            amount = 0
        res = fcfg["pool_of"][kind]
        # 시설 생산은 자연 자원 풀을 깎지 않는다(사용자 결정). 소유자가 아니면 생산물에서 이용료를 자동 공제.
        fee = 0 if a.id == f.owner else math.floor(round(amount * fcfg["fee_rate"], 9))
        self._give(a, res, amount - fee)
        if fee:
            self._give(w.agents[f.owner], res, fee)
        self.emit("facility_use", agent=a.id, facility=kind, level=lvl, owner=f.owner, resource=res,
                  produced=amount, fee=fee, success=success, weapon=state)
        self.result(a.id, f"{kind} 시설 이용: {res} {amount - fee}개 획득(이용료 {fee})", resource=res,
                    got=amount - fee, fee=fee)
        if fee:
            self.notify(f.owner, f"{a.id} 의 {kind} 시설 이용료 {fee}{res}", kind="fee", fee=fee, resource=res,
                        user=a.id, facility=kind)
        self._settle_side_payment(a, kind)               # 시설분배협상에서 정한 추가 대가: 수확 직후 이전
        self._plunder_window([a.id])
        enc = wildlife.roll_encounter(w, self.rng, "facility_use", {a.id: state})
        died = wildlife.apply_encounter(w, enc)
        if enc["encountered"]:
            self.emit("encounter", agent=a.id, **{k: enc[k] for k in
                      ("animal", "p_defeat", "defeated", "damage_each")}, died=died)
            for d in died:
                self.emit("death", agent=d, cause="animal")
            self._notify_encounter(enc, "facility_use")

    def x_survey(self, a, act) -> None:
        """자원·시설 현황 조사(사용자 결정). 결과는 조사한 본인에게만 통지한다(15장).

        pools: 자연 자원 현재 잔량 / recipes: 제작 비용 / facilities: 건설 비용·레벨별 생산량과 현존 시설.
        """
        focus = act.get("focus", "all")
        cfg, info = self.cfg, {}
        if focus in ("all", "pools"):
            info["pools"] = {k: p.amount for k, p in self.world.pools.items()}
        if focus in ("all", "recipes"):
            info["recipes"] = {k: dict(v) for k, v in cfg["recipes"].items()}
        if focus in ("all", "facilities"):
            f = cfg["facility"]
            info["facility_rules"] = {"build_cost": f["build_cost"], "yield": f["yield"],
                                      "fish_success": f["fish_success"]}
            info["facilities"] = {k: {"level": f.level, "owner": f.owner}
                                  for k, f in self.world.facilities.items()}
        self.notify(a.id, "현황 조사", kind="survey", info=info, focus=focus)
        self.emit("survey", agent=a.id, focus=focus)

    def x_storage(self, a, act) -> None:
        mode, items, wh, turn = act["mode"], act["items"], self.world.warehouse, self.world.turn
        src, dst = (a.inv, wh) if mode == "deposit" else (wh, a.inv)
        if mode == "deposit":
            if any(self._held(src, k) < n for k, n in items.items()):
                return self._fail(a, act, "보유량 부족")
            moved = dict(items)
        else:
            # 출고 요청이 실제 창고 잔량보다 많으면 9장 협상(잔량 소진 시점)을 거친다.
            moved = {}
            for k, n in items.items():
                avail = self._held(src, k)
                moved[k] = min(self._claim(("solo", a.id), ("wh", k), a.id, n, avail), avail)
        for k, n in moved.items():
            if n <= 0:
                continue
            if k in WEAPONS:
                src.equipment[k] -= n
                dst.equipment[k] += n
            elif k in FOOD_KINDS:
                if mode == "deposit":
                    wh.deposit_lots(a.inv.remove(k, n), turn)  # 입고 시 만료일 정지
                else:
                    a.inv.add_lots(wh.withdraw_food(k, n, turn))
            else:
                src.remove(k, n)
                dst.add(k, n)
        short = {k: items[k] - moved[k] for k in items if moved[k] < items[k]}
        self.emit("storage", agent=a.id, mode=mode, moved=moved, short=short)
        self.result(a.id, f"창고 {'입고' if mode == 'deposit' else '출고'}: {moved}", moved=moved, short=short)

    @staticmethod
    def _held(inv, k: str) -> int:
        return inv.equipment[k] if k in WEAPONS else inv.amount(k)
