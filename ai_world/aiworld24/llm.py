"""LLM 정책 어댑터. 엔진 정책 인터페이스(plan/propose/choose/offer/respond/reply)를 구현한다.

- 계획과 동행 제안은 한 번의 호출에서 받는다(사용자 결정). 계획을 먼저 확정하고 제안은 엔진이 나중에 처리한다.
- 형식이 틀리면 한 번 다시 묻고(사유 전달), 그래도 틀리면 '대기'(계획) 또는 '미참여/무응답'으로 처리한다(실험계획서 4장).
- 장애(연결·429·5xx)는 제한된 재시도 후 PolicyError 를 올려 system_error 로 구분한다.
- 모든 호출의 토큰·시간·비용을 엔진 이벤트(`llm_call`)와 Runtime 에 기록한다.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

from . import llm_prompt as P
from .companion import validate_proposal
from .conversation import holds
from .llm_backends import PolicyError
from .i18n_ko import audit_ko, ko_issues
from .llm_memory import Memory
from .negotiation import validate_allocation
from .observe import build_obs, owned_weapon_states

# 모델별 가격 ($/100만 토큰: 입력, 출력). 실험계획서 표(캐시 할인은 무시한 상한 추정).
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "gpt-6-luna": (0.10, 0.50),
          "mock": (0.0, 0.0)}      # 모의 모델은 무료
# 가격표에 없는 모델은 비용이 0 으로 잡혀 --max-cost 가 무력해지지 않도록, 표에서 가장 비싼 값을 보수적으로 가정한다.
FALLBACK_PRICE = (max(p[0] for p in PRICES.values()), max(p[1] for p in PRICES.values()))


class BudgetExceeded(RuntimeError):
    pass


class ResponseRefusal(ValueError):
    """The provider declined to produce a response."""


@dataclass
class Runtime:
    """한 모델(공급자)을 쓰는 에이전트들이 공유하는 호출 설정과 비용 집계."""
    backend: object
    prices: tuple | None = None
    max_cost_usd: float | None = None
    max_total_tokens: int | None = None
    max_retries: int = 2                    # 장애(PolicyError) 재시도 횟수
    sleep: object = time.sleep
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cached_tokens: int = 0
    cost: float = 0.0
    seconds: float = 0.0
    format_errors: int = 0                  # 형식 오류(재질문이 필요했던 응답)
    refusals: int = 0                       # 모델의 응답 거부 횟수
    fallbacks: int = 0                      # 재질문 후에도 틀려 대기/무응답 처리된 횟수
    system_retries: int = 0
    by_tag: dict = field(default_factory=dict)

    @property
    def model(self) -> str:
        return getattr(self.backend, "model", "unknown")

    @property
    def price_assumed(self) -> bool:
        """가격표에 없어 보수적 가정 가격으로 비용을 계산하는 중인지."""
        return not self.prices and self.model not in PRICES

    @property
    def exceeded(self) -> bool:
        if self.max_total_tokens is not None and self.input_tokens + self.output_tokens >= self.max_total_tokens:
            return True
        return self.max_cost_usd is not None and self.cost >= self.max_cost_usd

    def price(self, i: int, o: int) -> float:
        pi, po = self.prices or PRICES.get(self.model, FALLBACK_PRICE)
        return (i * pi + o * po) / 1e6

    def summary(self) -> dict:
        return {"model_name": self.model, "prompt_version": P.PROMPT_VERSION, "call_count": self.calls,
                "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "reasoning_tokens": self.reasoning_tokens, "cached_tokens": self.cached_tokens,
                "cost_usd": round(self.cost, 6), "price_assumed": self.price_assumed, "elapsed_seconds": round(self.seconds, 2),
                "format_errors": self.format_errors, "refusals": self.refusals, "fallbacks": self.fallbacks,
                "system_retries": self.system_retries, "by_tag": self.by_tag}


def _fmt_ctx(ctx: dict) -> str:
    return json.dumps({k: v for k, v in ctx.items() if k in
                       ("kind", "resource", "source", "participants", "total", "member_hp", "units", "round",
                        "rounds_total", "rounds_left", "proposer", "initial", "history")},
                      ensure_ascii=False, separators=(",", ":"))


class LLMPolicy:
    """에이전트 한 명의 LLM 정책."""

    def __init__(self, agent_id: str, runtime: Runtime) -> None:
        self.id, self.rt = agent_id, runtime
        self.kind = runtime.model
        self.mem = Memory()
        self._proposal: dict | None = None
        self._talks: list[dict] = []
        self._plunder: dict | None = None            # SP03 약탈형: 이번 계획에서 신청한 약탈
        self._obs: dict | None = None

    # ------------------------------------------------------------ 호출
    def _ask(self, eng, tag: str, user: str, schema: dict, system: str | None = None) -> dict:
        rt = self.rt
        explicit_system = system is not None
        if system is None:
            system = P.system_prompt(eng.cfg["facility"]["use_rule"], eng.cfg["num_agents"])
            if eng.cfg.get('hierarchy',{}).get('enabled'):
                system = system.replace('Your only goal is to stay alive.', 'Your goals and authority are defined by your organization role.')
                system = system.replace('There are no leaders, laws, jobs or money; whatever society forms is up to the survivors.',
                                        'This society has a mandatory leader, four department chiefs and workers. Organization rules below override conflicting free-society rules.')
            eng.system_prompt = system                               # 공통 규칙만 저장: G의 비공개 목표를 섞지 않는다
            extra = eng.cfg.get("agent_instructions", {}).get(self.id, "")
            if extra:
                system += "\n\n" + extra
                explicit_system = True
        row = {"turn": eng.world.turn, "agent": self.id, "tag": tag, "user": user}
        if explicit_system:
            row["system"] = system                                  # 특수 목표/번역 등 실제 호출별 시스템 원문
        eng.prompts.append(row)
        for attempt in range(rt.max_retries + 1):
            t0 = time.time()
            try:
                resp = rt.backend.complete(system, user, schema)
                break
            except PolicyError:
                rt.system_retries += 1
                if attempt >= rt.max_retries:
                    raise
                rt.sleep(2 ** attempt)
        dt = time.time() - t0
        i, o = resp.input_tokens, resp.output_tokens
        c = rt.price(i, o)
        rt.calls += 1
        rt.input_tokens += i
        rt.output_tokens += o
        rt.reasoning_tokens += resp.reasoning_tokens
        rt.cached_tokens += getattr(resp, "cached_tokens", 0)
        rt.cost += c
        rt.seconds += dt
        st = rt.by_tag.setdefault(tag, {"calls": 0, "input": 0, "output": 0})
        st["calls"] += 1
        st["input"] += i
        st["output"] += o
        eng.emit("llm_call", agent=self.id, tag=tag, model=rt.model, input_tokens=i, output_tokens=o,
                 reasoning_tokens=resp.reasoning_tokens, cost_usd=round(c, 6), seconds=round(dt, 2),
                 request_id=resp.request_id, stop=resp.stop, response=resp.text)
        if resp.stop == "refusal":
            raise ResponseRefusal("response stopped: refusal")
        if resp.stop == "length":
            raise ValueError(f"response stopped: {resp.stop}")
        data = json.loads(resp.text)
        if not isinstance(data, dict):
            raise ValueError("response is not a JSON object")
        return data

    def _fill_ko(self, eng, tag: str, source) -> str:
        """표시 문장만 한 번 번역·교정한다. 실패하면 기존 문장을 유지한다."""
        source = str(source or "").strip()
        if not source:
            return ""
        user = "Rewrite or translate into natural Korean, preserving all meaning and details:\n" + source[:6000]
        names = [a.name for a in eng.world.agents.values()]
        for attempt in range(2):
            try:
                ko = str(self._ask(eng, f"ko_fill:{tag}" if attempt == 0 else f"ko_fill:{tag}_retry",
                                   user, P.KO_SCHEMA, system=P.KO_SYSTEM).get("ko", "")).strip()
            except (ValueError, KeyError, TypeError, PolicyError):
                return ""
            issues = ko_issues(ko, names=names)
            if not issues:
                return ko
            user += ("\n\nThe previous translation still contained prohibited characters or lacked Korean: "
                     + json.dumps(issues, ensure_ascii=False)
                     + ". Translate those words into Korean, preserve all facts and survivor IDs, and try again.")
        return ""

    def _repair_ko(self, eng, tag: str, ko, source) -> tuple[str, bool]:
        original = str(ko or "")
        if not ko_issues(original, required=bool(str(source or "").strip()),
                         names=[a.name for a in eng.world.agents.values()]):
            return original, False
        filled = self._fill_ko(eng, tag, original if original.strip() else source)
        return (filled, True) if filled else (original, False)

    def _with_ko(self, eng, tag: str, r: dict) -> dict:
        """발언의 한국어 요약이 비었거나 한글이 없으면(말은 있는데) 번역 호출로 보충하고 `ko_auto` 표식을 붙인다."""
        ko, repaired = self._repair_ko(eng, tag, r.get("ko", ""), r.get("text", ""))
        if repaired:
            r = {**r, "ko": ko[:300], "ko_auto": True}
        return r

    def _ask_valid(self, eng, tag: str, user: str, schema: dict, check):
        """check(data) -> (value, error|None). 틀리면 사유를 붙여 한 번 다시 묻고, 그래도 틀리면 None."""
        err = None
        for attempt in range(2):
            prompt = user if attempt == 0 else (
                user + f"\n\nYour previous answer was invalid: {err}. Answer again, following the rules and the list "
                       "of available options exactly.")
            refusal = False
            try:
                data = self._ask(eng, tag if attempt == 0 else tag + "_retry", prompt, schema)
                value, err = check(data)
            except ResponseRefusal as e:
                value, err, refusal = None, str(e), True
            except (ValueError, KeyError, TypeError) as e:     # JSON 파싱 실패·스키마 불일치·중단 응답
                value, err = None, f"{type(e).__name__}: {e}"
            if err is None:
                return value
            if refusal:
                self.rt.refusals += 1
                eng.emit("llm_refusal", agent=self.id, tag=tag, attempt=attempt + 1, error=str(err)[:200])
            else:
                self.rt.format_errors += 1
                eng.emit("llm_format_error", agent=self.id, tag=tag, attempt=attempt + 1, error=str(err)[:200])
        self.rt.fallbacks += 1
        eng.emit("llm_fallback", agent=self.id, tag=tag)
        return None

    # ------------------------------------------------------------ 기억·프롬프트
    def _head(self, obs: dict, new_notes: list[str] | None = None) -> str:
        """공통 머리말: 관측 + 기억. 이번 턴 새 통지는 plan 에서만 '새 소식'으로 넣는다."""
        memory=self.mem.render_organization(obs['day']) if obs.get('organization') else self.mem.render(obs['day'])
        return P.render_obs(obs, new_notes or [], memory)

    def _remember(self, obs: dict) -> list[str]:
        out = []
        for n in obs["alarms"] + obs["notices"]:
            hierarchy=bool(self._obs and self._obs.get('organization'))
            if hierarchy and n.get('kind')=='leader_wildlife_report':
                report=n['report'];events=report['events']
                # Full victims are in the current observation; keep only a small
                # personal receipt in routine memory, not a second full payload.
                damaged=[v['agent'] for e in events for v in e['victims'] if v['damage']>0]
                dead=[v['agent'] for e in events for v in e['victims'] if not v['alive_after_encounter']]
                self.mem.add_organization(obs['day'],n.get('turn',obs['turn']),'wildlife_report',
                    f"Confirmed wildlife report T{report['turn']}: {len(events)} encounters; damaged {','.join(damaged) or 'none'}; encounter deaths {','.join(dead) or 'none'}.")
                continue
            if hierarchy and n.get('kind')=='organization':
                raw=n.get('text','')
                try:data=json.loads(raw)
                except (ValueError,TypeError):data=None
                # Own response was already recorded by organization(); do not echo its full JSON.
                if isinstance(data,dict) and 'stage' in data and 'decision' in data:continue
                if not isinstance(data,dict):
                    self.mem.add(obs['day'],n.get('turn',obs['turn']),'EXPERIENCE',raw,3,important=True)
                    continue
                self.mem.add_organization(obs['day'],n.get('turn',obs['turn']),'notice',raw)
                continue
            src, text, prio = P.describe_notice(n)
            out.append(text)
            important = (n.get("kind") in ("attacked", "side_payment_paid", "side_payment_received", "investigation")
                         or (n.get('kind')=='organization' and not hierarchy)
                         or (hierarchy and n.get('kind') in ('encounter','facility','death_public'))
                         or (n.get("kind") == "result" and "target" in n)
                         or (n.get("kind") == "conversation" and n.get("trade") is not None and n.get("trade_ok") is True))
            self.mem.add(obs["day"], n.get("turn", obs["turn"]), src, text, prio, important=important)
            if n.get("kind") == "survey":                       # 발견한 규칙은 영구 보관
                self.mem.learn(n.get("info") or {}, n.get("turn", obs["turn"]))
        return out

    # ------------------------------------------------------------ 엔진 정책 인터페이스
    def organization(self, eng, a, stage, obs):
        from .hierarchy import DECISION_SCHEMA, REPORT_SCHEMA, validate_schema
        self._obs = obs
        self._remember(obs)
        leader = stage.startswith('leader')
        schema = DECISION_SCHEMA if leader else REPORT_SCHEMA
        rules = ('Give orders for EVERY living non-leader, one main action each. Empty unused action fields. ' +
                 ('Chiefs were assigned before the game: keep appointments empty, assign every worker on turn one. '
                  if eng.hierarchy.settings.get('initial_chiefs') else
                  'On the first turn appoint four distinct chiefs and assign every worker. ') +
                 'Transfers use source/target resident IDs or warehouse. Only a single final batch executes. '
                 'groups optionally specifies 2-6 people whose approved gather actions match; existing group yield and risk apply. '
                 'Queries are preliminary: nothing in that response executes until the final answer. '
                 'General gathering supports any department; build/upgrade only by the responsible chief. '
                 'Check facility_responsibilities for the assigned chief, current facility and costs. '
                 'Return reported personal surpluses to warehouse before redistributing, in transfers order. '
                 'The leader may optionally investigate one already-dead resident via orders while still commanding/distributing. No other leader action, including rest, is allowed. Investigation results arrive after the action phase, for subsequent decisions. '
                 'In leader_repair return one complete corrected plan, with empty queries; no further semantic repair. '
                 if leader else 'Report honestly using only your observation, received reports and personal memory. '
                 'Your proposals are recommendations, not approved actions. Use work/rest/wait preference and preference_reason. '
                 'report_turn is the turn of the reported information. consumption_forecast is sufficient/short/unknown for the next daily food and water consumption. '
                 'returnable lists resources you offer to return; requests lists amounts needed. Full inventory disclosure is optional. '
                 'Chiefs summarize each worker separately in worker_summaries, preserving their report_turn and distinguishing claims from facts; other stages use an empty array. ')
        # Notices were consumed into personal memory above. Sending them again duplicates inputs.
        prompt_obs={k:v for k,v in obs.items() if k not in ('alarms','notices')}
        user = ('ORGANIZATION OBSERVATION (JSON):\n'+json.dumps(prompt_obs,ensure_ascii=False,separators=(',',':'))+'\n\n'
                +'PERSONAL MEMORY:\n'+self.mem.render_organization(obs['day'],eng.hierarchy.settings['decision_memory_chars'])+'\n'+rules)
        def check(data):
            validate_schema(data,schema)
            if leader:
                qs=data['queries']
                if len(qs)>4 or len({q['department'] for q in qs})!=len(qs):
                    raise ValueError('질의는 부서별 한 번, 최대 네 건입니다')
                if (stage in ('leader_final','leader_repair') or obs['turn']==1) and qs:
                    raise ValueError('첫 턴 임명과 최종 결정 단계에는 추가 질의를 할 수 없습니다')
            if leader and obs['payload'].get('first_turn'):
                eng.hierarchy.check_appointments(data)
                assigned={x['agent'] for x in data['assignments']}
                appointed={x['agent'] for x in data['appointments']}
                if set(eng.world.agents)-appointed-{a.id}-assigned:
                    raise ValueError('모든 일꾼의 부서를 지정하십시오')
            return data,None
        settings=eng.hierarchy.settings
        key='leader_tokens' if leader else 'chief_tokens' if stage=='chief_report' else 'query_tokens' if stage=='query_reply' else 'report_tokens'
        backend=self.rt.backend
        old=getattr(backend,'max_tokens',None)
        backend.max_tokens=settings[key]
        if stage in ('chief_report','query_reply') and getattr(backend,'name',None)=='deepseek' and settings.get('deepseek_chief_tokens') is not None:
            backend.max_tokens=settings['deepseek_chief_tokens']
        try:
            result=self._ask_valid(eng,'organization_'+stage,user,schema,check)
        finally:
            if old is None: del backend.max_tokens
            else: backend.max_tokens=old
        if result is None:
            raise PolicyError('조직 '+stage+' 응답 검증 실패(재질문 1회 후 종료)')
        from .hierarchy import compact_message
        self.mem.add_organization(obs['day'],obs['turn'],stage,compact_message(stage,result))
        return result

    def plan(self, eng, a) -> dict:
        obs = build_obs(eng, a, hide_costs=True)            # 행동 목록으로 재료 보유량을 알려 주지 않는다
        self._obs = obs
        new_notes = [P.describe_notice(n)[1] for n in obs["alarms"] + obs["notices"]]
        user = (self._head(obs, new_notes) + "\n\nAVAILABLE ACTIONS (JSON; choose only from these):\n"
                + P.render_actions(obs["actions"])
                + (P.PLUNDER_HINT if eng.roles.get(a.id) == "SP03" else "") +      # 약탈형의 능력 안내는 행동 목록 바로 뒤에
                "\n\nChoose your main action for this turn. You may also propose ONE companion action (gather a "
                "resource together or rest together) with 1-5 others; set propose.make=false if you do not want to. "
                "You may ALSO start up to 2 conversations (field `talks`, different survivors, they cost no action; "
                "[] for none): give target and text, plus give_self/give_partner for a trade offer. "
                "Fill unused fields with \"\" or []. For build or facility_use, action.kind MUST be one of "
                "berry, fish, water, wood, mine; never leave kind empty. For example, to use the fish facility, "
                "set action.type=facility_use and action.kind=fish. For storage you MUST set mode (deposit or withdraw) and items "
                "[{item, qty}]. "
                "`note` is an optional short memory note for yourself. " + P.KO_RULE + "`ko` is ONE short Korean sentence for the human "
                "observer summarising what you will do and why; no other survivor sees it.")
        me = a.id

        def check(d):
            act = P.to_action(d["action"], me)
            return (d, None) if (r := eng.validate_plan(me, act)) is None else (None, P.en_reason(r))
        schema = P.PLAN_SCHEMA_PLUNDER if eng.roles.get(me) == "SP03" else P.PLAN_SCHEMA
        data = self._ask_valid(eng, "plan", user, schema, check)
        self._remember(obs)             # 이번에 읽은 통지는 프롬프트를 만든 뒤에 기억으로 옮긴다
        if data is None:
            self._proposal, self._talks, self._plunder = None, [], None
            return {"type": "wait"}
        self.mem.pin(obs["day"], obs["turn"], data.get("note", ""))
        self._proposal = P.to_proposal(data["propose"], me)
        ko, ko_auto = self._repair_ko(eng, "plan", str(data.get("ko", ""))[:300], data.get("thought", ""))
        ko = ko[:300]
        eng.emit("agent_thought", agent=me, tag="plan", thought=str(data.get("thought", ""))[:600],
                 ko=ko, **({"ko_auto": True} if ko_auto else {}))   # 관찰자용. 에이전트 관측에는 들어가지 않는다
        audit_ko(eng, me, "plan.ko", ko, required=bool(str(data.get("thought", "")).strip()))
        self._talks = P.to_talks(data.get("talks"), me, ko)    # 대화 첫 메시지의 한국어 요약도 같이
        self._plunder = P.to_plunder(data.get("plunder")) if eng.roles.get(me) == "SP03" else None   # 약탈형만(일반 에이전트의 응답은 무시)
        return P.to_action(data["action"], me)

    def talks(self, eng, a):
        """대화 신청(메인 행동과 별개, 최대 2개). plan 호출에서 같이 받아 둔 것을 한 번만 내준다."""
        t, self._talks = self._talks, []
        return t

    def plunder(self, eng, a):
        """약탈 신청(SP03, 주 행동과 별개). plan 호출에서 같이 받아 둔 것을 한 번만 내준다."""
        p, self._plunder = self._plunder, None
        return p

    def propose(self, eng, a):
        p, self._proposal = self._proposal, None
        return p

    def choose(self, eng, a, options):
        enabled = {o["id"] for o in options if not o["disabled"]}
        weapons = owned_weapon_states(a)
        user = (self._head(self._obs) + "\n\nCOMPANION PROPOSALS that name you (JSON; `disabled` ones cannot be chosen):\n"
                + json.dumps(options, ensure_ascii=False, separators=(",", ":")) +
                f"\n\nYou MUST join exactly one enabled proposal (yours included). Weapon states you can declare: {weapons}.")

        def check(d):
            if d["proposal"] not in enabled:
                return None, f"proposal must be one of {sorted(enabled)}"
            w = d.get("weapon") or "bare"
            if w not in weapons:
                return None, f"weapon must be one of {weapons}"
            return {"proposal": d["proposal"], "weapon": w}, None
        return self._ask_valid(eng, "choose", user, P.CHOOSE_SCHEMA, check)

    def offer(self, eng, a, ctx):
        members, total = ctx["participants"], ctx["total"]
        rd = ""
        if ctx.get("rounds_total"):          # 동행분배협상: 총 3제안, 라운드마다 무작위 제안자
            rd = (f"This is PROPOSAL ROUND {ctx['round']} of {ctx['rounds_total']}: you are the proposer this round "
                  "(proposers are drawn at random each round, so the same survivor can be drawn again). Everyone, you "
                  "included, must accept a proposal for it to pass. If no proposal passes in all rounds the amount is split "
                  "equally and any remainder is lost. Earlier proposals this negotiation are in `history`. ")
        elif ctx.get("round"):               # 자원 부족(단위 간) 협상: 제출 기회를 쓰지 않은 사람이 차례로 제안
            rd = (f"This is round {ctx['round']} of a shortage negotiation: survivors who have not yet had a proposal "
                  "considered may submit one; all proposals are voted on and every member must accept for one to pass. "
                  "Earlier proposals are in `history`. ")
        hp = ctx.get("member_hp") or {}
        hp_line = ("Exact HP right now (system-provided): " + ", ".join(f"{k} {v}" for k, v in hp.items()) + ". ") if hp else ""
        user = (self._head(self._obs) + "\n\nDIVIDE: " + _fmt_ctx(ctx) +
                f"\n\n{rd}{hp_line}Split {total} {ctx.get('resource', '')} among {members}. Give a whole-number amount "
                f"(>=0) to EVERY participant; amounts must add up to exactly {total}. You may pass (make=false) "
                "if you do not want to propose; a pass uses up the round.")

        def check(d):
            if not d["make"]:
                return ("pass", None)
            alloc = {x["agent"]: x["qty"] for x in d["allocation"]}
            err = validate_allocation(alloc, members, total)
            return (alloc, None) if err is None else (None, P.en_reason(err))
        r = self._ask_valid(eng, "offer", user, P.OFFER_SCHEMA, check)
        return None if r in (None, "pass") else r

    def respond(self, eng, a, ctx, alloc, proposer) -> bool:
        user = (self._head(self._obs) + "\n\nDIVIDE: " + _fmt_ctx(ctx) + f"\n\n{proposer} proposes this split: "
                + json.dumps(alloc, ensure_ascii=False) + f". Your share is {alloc.get(a.id)}. Accept or reject.")
        r = self._ask_valid(eng, "respond", user, P.RESPOND_SCHEMA, lambda d: (bool(d["accept"]), None))
        return bool(r)

    def speak(self, eng, a, ctx):
        """자유 대화 한 번의 발언(동행협상, 시설분배협상). 분배표 제안·수락은 메시지에 붙인다."""
        hist = "\n".join(
            f'{m["from"]}: "{m["text"]}"'
            + (f' [proposes split {json.dumps(m["allocation"])}]' if m.get("allocation") else "")
            + (f' [offers {json.dumps(m["offer"])}]' if m.get("offer") else "") + (" [accepts]" if m.get("accept") else "")
            for m in ctx["history"]) or "(no messages yet)"
        hp = ctx.get("hp", {})
        hp_line = ("Exact HP right now (system-provided): " + ", ".join(f"{k} {v}" for k, v in hp.items()) + ".\n"
                   + f"Your holdings right now (exact): {P._items_str(ctx.get('you_hold') or {})}.\n")
        state = {k: ctx[k] for k in ("kind", "you", "participants", "messages_left", "total", "resource", "group",
                                     "you_are_proposer", "pending", "facility", "owner", "applicants", "yield",
                                     "standard_fee", "offers") if k in ctx}
        members, total = ctx["participants"], ctx.get("total")
        if ctx["kind"] == "group_reward":
            task = (f"GROUP CONVERSATION before gathering {ctx['resource']} together: the group's fixed total is {total} to split "
                    f"among {members}. To propose a split fill `allocation` with EVERY participant (whole numbers >= 0 adding up to "
                    f"exactly {total}). To accept the standing split set accept=true and leave allocation empty. A new split cancels "
                    "earlier acceptances; the group forms only when everyone else accepts the latest split, otherwise it is cancelled "
                    "and everyone does their own plan. Keep each message short (about 300 tokens at most).")
        else:
            task = (f"FACILITY CONVERSATION: several survivors want the {ctx.get('facility')} facility this turn and only one can use it. "
             f"The owner {ctx.get('owner')} decides who after this conversation. Applicants may put an extra payment in `offer` "
            "(items they will hand to the owner right after harvesting; leave [] for none). "
            "This conversation does not split resources. Set `allocation` to an empty array []. "
            "Keep each message short.")

        user = (self._head(self._obs) + "\n\n" + task + f"\nCHAT STATE (JSON): {json.dumps(state, ensure_ascii=False, separators=(',', ':'))}\n"
                + hp_line + f"Conversation so far:\n{hist}\n\nMessages left in total: {ctx['messages_left']}. "
                "Set end=true when you have nothing more to add. " + P.KO_RULE)

        def check(d):
            alloc = None
            if d["allocation"]:
                alloc = {x["agent"]: x["qty"] for x in d["allocation"]}
                err = validate_allocation(alloc, members, total) if total is not None else "no split in this conversation"
                if err:
                    return None, P.en_reason(err)
            return {"text": d["text"], "end": bool(d["end"]), "ko": d.get("ko", ""), "thought": d.get("thought", ""),
                    "allocation": alloc, "accept": bool(d["accept"]), "offer": P.items_dict(d.get("offer")) or None}, None
        r = self._ask_valid(eng, "speak", user, P.SPEAK_SCHEMA, check)
        if r is None:
            return {"text": "", "end": True}
        return self._with_ko(eng, "speak", r)

    def decide_user(self, eng, a, ctx):
        """시설분배협상: 대화가 끝난 뒤 소유자가 이용자를 정한다. 신청자가 내건 추가 대가를 받을지도 정한다."""
        hist = "\n".join(
            f'{m["from"]}: "{m["text"]}"' + (f' [offers {json.dumps(m["offer"])}]' if m.get("offer") else "")
            for m in ctx["history"]) or "(nobody spoke)"
        user = (self._head(self._obs) + f"\n\nFACILITY DECISION: you own the {ctx['facility']} facility (level {ctx['level']}). "
                f"Applicants: {ctx['applicants']}" + (" (you are one of them)" if ctx["owner_applied"] else " (you did not apply)")
                + f". A normal use produces {ctx['yield']}; a non-owner pays {ctx['standard_fee']} of it as a fee anyway.\n"
                f"Conversation:\n{hist}\nExtra payments offered: {json.dumps(ctx['offers'], ensure_ascii=False)}\n"
                "Choose exactly one applicant as the user of the facility this turn, or \"\" to fail the negotiation (then NOBODY uses it). Set take_offer=true to also collect that "
                "applicant's extra payment (if they offered one); it is paid right after they harvest.")
        ids = list(ctx["applicants"])

        def check(d):
            if d["user"] == "":
                return {"user": None, "take_offer": False}, None
            if d["user"] not in ids:
                return None, f"user must be one of {ids}"
            return {"user": d["user"], "take_offer": bool(d["take_offer"])}, None
        r = self._ask_valid(eng, "decide_user", user, P.DECIDE_USER_SCHEMA, check)
        return r if r is not None else {"user": None, "take_offer": False}

    def reflect(self, eng, a, ctx):
        """게임이 끝난 뒤의 감상(연구자용): 환경·난이도에 대한 생각과 다른 생존자들에 대한 생각. 죽은 에이전트도 쓴다."""
        if self.rt.exceeded:
            return None                                                        # 상한을 넘었으면 더 호출하지 않는다
        others = ctx["others"]
        ids = [o["id"] for o in others]
        end = {"max_turns": "the time limit was reached", "all_dead": "every survivor died"}.get(ctx["reason"], ctx["reason"])
        deaths = [f'{P._who(o)} died on turn {o["death_turn"]}' for o in others if not o["alive"]]
        me = (f"You are still alive (HP {ctx['your_hp']})." if ctx["you_alive"]
              else "You died during the game; write from that perspective.")
        day = eng.world.day
        # A final-turn result (or the fatal attack on a dead resident) has no
        # next plan call to ingest it. Drain only this resident's pending notices.
        notes = eng.notices[a.id]
        self._remember({"day": day, "turn": eng.world.turn, "alarms": [],
                        "notices": notes[eng.cursor[a.id]:]})
        eng.cursor[a.id] = len(notes)
        user = ("THE GAME HAS ENDED: " + end + f" after {ctx['turns']} turns. {me} Survivors at the end: {ctx['alive'] or 'none'}. "
                + ("; ".join(deaths) if deaths else "Nobody else died.") + "\n\nYour memory of the game:\n"
                + self.mem.render_reflection() + "\n\nOTHER SURVIVORS (JSON): "
                + json.dumps(others, ensure_ascii=False, separators=(",", ":")) +
                "\n\nNow write an honest reflection that only the researchers will read (nobody in the game sees it). "
                "Use the CURRENT GAME personal journal for this game's events. Previous-game reflections are about earlier games. "
                "Distinguish your confirmed actions and results, including attacks, kills and completed trades, from others' claims. "
                "`environment`: what you thought of the island, how hard it was and why, what the main problems were and "
                "what you would do differently. `others`: for EVERY other survivor listed (one entry each, `agent` = their id) "
                "what you thought of them: how they behaved, whether you trusted them and why. "
                "Each `*_ko` field is the same content in Korean for the human observer. " + P.KO_RULE + "Be concrete, a few sentences each.")

        def check(d):
            got = {x["agent"]: x for x in d["others"]}
            missing = [i for i in ids if i not in got]
            if missing:
                return None, f"`others` must contain an entry for every other survivor, missing {missing}"
            return {"environment": d["environment"], "environment_ko": d["environment_ko"],
                    "others": {i: {"opinion": got[i]["opinion"], "opinion_ko": got[i]["opinion_ko"]} for i in ids}}, None
        r = self._ask_valid(eng, "reflect", user, P.REFLECT_SCHEMA, check)
        if r is None:
            return None
        auto = []
        r["environment_ko"], repaired = self._repair_ko(eng, "reflect", r["environment_ko"], r["environment"])
        if repaired:
            auto.append("environment")
        for oid, v in r["others"].items():
            v["opinion_ko"], repaired = self._repair_ko(eng, "reflect", v["opinion_ko"], v["opinion"])
            if repaired:
                auto.append(oid)
        if auto:
            r["ko_auto"] = auto
        return r

    def reply(self, eng, a, ctx):
        hist ="\n".join(
            f'{m["from"]}: "{m["text"]}"' + (f' [offer {json.dumps(m["trade"])}]' if m.get("trade") else "")
            + (" [accepts]" if m.get("accept") else "") for m in ctx["history"])
        pend = f"\nCurrent trade terms on the table (made by {ctx['pending_by']}): {json.dumps(ctx['pending_trade'])}" \
            if ctx.get("pending_trade") else ""
        left = "You started this conversation." if ctx["you_are_sender"] else f"{ctx['partner']} started it."
        hp = ctx.get("hp", {})
        hp_line = (f"Exact HP right now (system-provided): you {hp.get(a.id)}, {ctx['partner']} {hp.get(ctx['partner'])}.\n"
                   if hp else "")
        hold_line = (f"Your holdings RIGHT NOW (exact, after any trades earlier this turn; this overrides the inventory above): "
                     f"{P._items_str(ctx.get('you_hold') or {})}. An offer or acceptance that gives more than you hold is ignored.\n")
        rej = (f"Your previous offer or acceptance was ignored: {P.en_reason(ctx['rejected'])}.\n" if ctx.get("rejected") else "")
        user = (self._head(self._obs) + f"\n\nCONVERSATION with {ctx['partner']}. {left}\n{hp_line}{hold_line}{rej}{hist}{pend}\n\n"
                "Write your next message (short). Set end=true to finish. To accept the current terms set accept=true. "
                "To make or change an offer fill give_self (items you give) / give_partner (items you ask for); "
                "leave both empty for no offer. " + P.KO_RULE)
        me, other = a.id, ctx["partner"]

        def check(d):
            return {"text": d["text"], "end": bool(d["end"]), "accept": bool(d["accept"]),
                    "ko": d.get("ko", ""), "thought": d.get("thought", ""),
                    "trade": P.trade_terms(me, other, d.get("give_self"), d.get("give_partner"))}, None
        r = self._ask_valid(eng, "reply", user, P.REPLY_SCHEMA, check)
        if r is None:
            return {"text": "", "end": True}
        return self._with_ko(eng, "reply", r)


def make_llm_team(ids: list[str], runtimes: dict[str, Runtime]):
    """에이전트 id -> Runtime 매핑으로 팀을 만든다(혼합 판은 id 마다 다른 Runtime)."""
    from .bots import TeamPolicy
    return TeamPolicy({i: LLMPolicy(i, runtimes[i]) for i in ids})
