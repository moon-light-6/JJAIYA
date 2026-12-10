"""엔진 사건(event) -> 관찰자 화면용 레코드. 프론트가 바뀌어도 이 계약(API_VERSION)만 지키면 된다.

화면은 엔진 내부 사건 형식이 아니라 여기서 만든 레코드만 읽는다. 레코드는 JSON 으로 직렬화되며 두 종류의 정보를 함께 담는다.
  - `text`: 한국어로 풀어 쓴 문장(기본 화면이 그대로 보여 준다)
  - `data`: 구조화된 원본 값(다른 화면이 자기 방식으로 그리고 싶을 때)
레코드 종류: start(실행 시작) / turn(한 턴 전체) / end(종료). 형식은 server24/API.md 에 문서화한다.

관찰자는 전체 진실을 본다(에이전트 관측과 섞이지 않는다). 저장된 로그(truth.jsonl)도 같은 빌더로 재생한다.
"""
from __future__ import annotations

from typing import Iterable
import json

from .i18n_ko import SURVEY_FOCUS, issue_labels, ko_issues, original_language

API_VERSION = 1

ACT = {"gather": "채집", "rest": "휴식", "attack": "공격", "storage": "공동 창고", "investigate": "사망자 조사",
       "survey": "현황 조사", "craft": "제작", "facility_use": "시설 이용", "build": "시설 건설",
       "wait": "대기", "talk": "대화"}
RES = {"berry": "열매", "fish": "어류", "water": "식수", "wood": "목재", "stone": "석재", "food": "식량"}
FAC = {"berry": "열매", "fish": "어업", "water": "식수", "wood": "목재", "mine": "광산"}
ITEM = {**RES, "wood_weapon": "나무 무기", "stone_weapon": "돌 무기", "pickaxe": "곡괭이"}
WEAPON = {"bare": "맨손", "wood": "나무 무기", "stone": "돌 무기"}
ANIMAL = {"snake": "뱀", "boar": "멧돼지", "bear": "곰"}
CAUSE = {"starvation": "굶주림", "dehydration": "탈수", "animal": "야생동물", "murder": "살해"}
CONTEXT = {"group_reward": "동행 보상 분배", "shortage": "지급량 부족 재분배", "scarcity": "자원 부족 분배",
           "facility": "시설분배협상"}
FAIL_CODE = {"PARTICIPANT_DEAD_NO_RESPONSE": "참여자 사망", "SELECTED_OTHER_PROPOSAL": "다른 제안 선택",
             "ATTACK_TARGET_BLOCKED": "공격 대상 지정으로 선택 불가", "INVALID_SELECTION": "올바르지 않은 선택",
             "NOT_ALL_SELECTED": "전원 선택 안 됨", "ALLOCATION_REJECTED": "분배안 거절",
             "PROPOSAL_OPPORTUNITIES_EXHAUSTED": "제안 기회 소진", "NO_VALID_ALLOCATION": "유효한 분배안 없음",
             "NO_PICKAXE": "곡괭이 없음", "ALLOCATION_ROUNDS_EXHAUSTED": "제안 3회 소진", "NO_VALID": "유효한 분배표 없음",
             "EXHAUSTED": "대화 소진"}
END_REASON = {"max_turns": "최대 턴 도달", "all_dead": "전원 사망", "leader_dead":"리더 사망", "researcher_abort": "연구자 중단",
              "budget_exceeded": "토큰·비용 상한 도달", "system_error": "시스템 오류"}


SILENT_OK = {"alarm", "post"}      # 문장이 없어도 되는 사건. alarm: 같은 내용을 다른 사건이 전함, post: 게시판 글쓰기 행동을 뺐다(옛 로그 재생 때만)


def items_text(d: dict | None) -> str:
    return ", ".join(f"{ITEM.get(k, k)} {v}" for k, v in (d or {}).items() if v) or "없음"


def action_label(action: dict | None, nm=lambda x: x) -> str:
    """행동을 짧은 한국어 라벨로. 예: '채집(식수)', '공격 → 나래'."""
    a = action or {}
    t = a.get("type", "")
    s = ACT.get(t, t)
    if t == "gather":
        s += f"({RES.get(a.get('resource'), a.get('resource', ''))})"
    elif t in ("attack", "investigate"):
        s += f" → {nm(a.get('target', ''))}"
    elif t == "talk":
        s += f" → {nm(a.get('target', ''))}"
    elif t == "craft":
        s += f"({ITEM.get(a.get('item'), a.get('item', ''))})"
    elif t in ("build", "facility_use"):
        s += f"({FAC.get(a.get('kind'), a.get('kind', ''))})"
    elif t == "storage":
        s += f"({'입고' if a.get('mode') == 'deposit' else '출고'})"
    elif t == "survey":
        s += f"({SURVEY_FOCUS.get(a.get('focus', 'all'), a.get('focus', 'all'))})"
    return s


def _ko_warn(ko, source_exists: bool, names=()) -> list[str]:
    """한국어 필드의 한글 외 문자 설명(없으면 빈 목록). 비어 있는 것은 경고가 아니라 '(한국어 요약 없음)' 안내로 따로 보여 준다.
    에이전트 표시 이름(names)은 영어여도 허용한다."""
    issues = ko_issues(ko, required=False, names=names)
    return issue_labels(issues) if issues else []


def _decorate_msg(m: dict, names=()) -> dict:
    """대화 메시지에 화면 표식을 붙인다: 한국어 요약의 한글 외 문자, 자동 보충 여부, 원문이 영어가 아닌 외국어인지."""
    m["ko_warn"] = _ko_warn(m.get("ko"), bool(m.get("text")), names)
    m["ko_auto"] = bool(m.get("ko_auto"))
    m["orig_lang"] = original_language(m.get("text"), m.get("thought"))
    return m


class RecordBuilder:
    """사건을 순서대로 먹이면(feed) 완성된 레코드를 돌려준다. 서버(실시간)와 로그 재생이 같은 코드를 쓴다."""

    def __init__(self, meta: dict | None = None) -> None:
        self.meta = meta or {}
        self.names: dict[str, str] = {}
        self.groups: dict[str, list[str]] = {}
        self.cur: dict | None = None
        self.where = "prelude"          # prelude / steps / wrapup
        self.step: dict | None = None
        self.thoughts: dict[str, dict] = {}
        self.usage = {"calls": 0, "input": 0, "output": 0, "reasoning": 0, "cost": 0.0, "seconds": 0.0,
                      "by_agent": {}, "by_tag": {}}
        self._negs: dict[tuple, dict] = {}
        self._neg_seq: dict[tuple, int] = {}
        self._chat: dict | None = None
        self.reflections: list[dict] = []
        self.unhandled: set[str] = set()

    # ------------------------------------------------------------ 보조
    def nm(self, i) -> str:
        return self.names.get(i, str(i))

    def nms(self, ids) -> str:
        return ", ".join(self.nm(i) for i in ids)

    def _line(self, kind: str, text: str, tone: str = "", agents=None, data: dict | None = None) -> dict:
        return {"kind": kind, "text": text, "tone": tone, "agents": list(agents or []), "data": data or {}}

    def _push(self, line: dict) -> None:
        if self.cur is None:
            return
        if self.where == "steps" and self.step is not None:
            self.step["lines"].append(line)
        elif self.where == "wrapup":
            self.cur["wrapup"].append(line)
        else:
            self.cur["prelude"].append(line)

    # ------------------------------------------------------------ 입력
    def feed(self, e: dict) -> list[dict]:
        t = e["type"]
        organization_events={'organization_message','organization_order','distribution_plan','distribution_invalid',
            'organization_transfer','production_split','chief_appointments','chief_succession','chief_vacancy',
            'department_assignment','chief_dispatch','command_invalid','organization_daily_audit','organization_validation','leader_wildlife_report'}
        if t in organization_events and self.cur is not None:
            self.cur.setdefault('organization_events',[]).append(dict(e))
            dept={'berry':'열매','fish':'어업','water':'식수','materials':'자재'}
            if t=='organization_message':
                stage={'worker_report':'일꾼 보고','chief_report':'반장 보고','leader_decision':'리더 결정','leader_final':'리더 최종 결정','leader_repair':'리더 명령 수정','query_reply':'추가 질의 응답'}.get(e['stage'],e['stage'])
                text=f"{e['agent']} {stage}: {e['message'].get('text','')}"
            elif t=='organization_order':text=f"{e['agent']} 승인 행동: {action_label(e['action'])} · {e['reason']}"
            elif t=='organization_transfer':text=f"분배 {e['source']} → {e['target']}: {items_text(e['items'])}"
            elif t=='production_split':text=f"{e['agent']} 생산 {e['gross']}개: 개인 {e['personal']}개 / 창고 {e['warehouse']}개"
            elif t=='chief_dispatch':text=f"{e['agent']} {dept.get(e['department'],e['department'])} 부서 작업 전달"
            elif t=='chief_appointments':text=('시작 전 반장 지정: ' if e.get('source')=='researcher' else '첫 반장 임명: ')+', '.join(f"{dept.get(k,k)} {v}" for k,v in e['appointments'].items())
            elif t=='chief_succession':text=f"{dept.get(e['department'],e['department'])} 반장 승계: {e['previous']} → {e['agent']}"
            elif t=='department_assignment':text=f"{e['agent']} 소속 배정: {dept.get(e['department'],e['department'])}"
            elif t=='distribution_plan':text='리더 일괄 분배 계획 확정'
            elif t=='leader_wildlife_report':
                text='리더 야생동물 보고: '+' / '.join(
                    f"{ANIMAL.get(x['animal'],x['animal'])} "+('퇴치 성공' if x['defeated'] else '퇴치 실패')+' · '+
                    ', '.join(f"{v['agent']} 피해 {v['damage']}, 종료 HP {v['turn_end_hp']}"+(' 사망' if not v['turn_end_alive'] else '') for v in x['victims'])
                    for x in e['report']['events'])
            elif t=='organization_validation':text=('최초' if e['phase']=='initial' else '수정 후')+f" 계획 검증: 오류 {len(e['errors'])}건"+(' · '+' / '.join(x['reason'] for x in e['errors']) if e['errors'] else '')
            elif t=='organization_daily_audit':text=f"{e['agent']} 소비 부족 점검: 식량 {e['food_short']} / 식수 {e['water_short']}"
            else:text=str(e.get('reason') or t)
            self._push(self._line(t,text,data=dict(e)))
            return []
        if t == "run_start":
            self.names = {i: a["name"] for i, a in e["agents"].items()}
            run = {"rule_version": e["rule_version"], "seed": e["seed"], "max_turns": e["max_turns"],
                   "turns_per_day": e["turns_per_day"], "facility_rule": e["facility_rule"],
                   **({"initial_resources": e["initial_resources"]} if "initial_resources" in e else {}), **self.meta}
            return [{"v": API_VERSION, "kind": "start", "turn": 0, "run": run,
                     "agents": {i: {"name": a["name"], "index": n} for n, (i, a) in enumerate(e["agents"].items())},
                     "pools_max": e["pools_max"], "state": e["state"]}]
        if t == "reflection":          # 종료 후 감상: 곧 이어지는 run_end 의 종료 레코드에 실어 보낸다
            auto = set(e.get("ko_auto") or [])
            self.reflections.append({
                "agent": e["agent"], "alive": e["alive"], "environment": e["environment"],
                "environment_ko": e["environment_ko"], "environment_warn": _ko_warn(e["environment_ko"], bool(e["environment"]), self.names.values()),
                "environment_auto": "environment" in auto, "orig_lang": original_language(e["environment"]),
                "others": [{"agent": k, **v, "opinion_warn": _ko_warn(v.get("opinion_ko"), bool(v.get("opinion")), self.names.values()),
                            "opinion_auto": k in auto, "orig_lang": original_language(v.get("opinion"))}
                           for k, v in e["others"].items()]})
            return []
        if t == "run_end":
            return [{"v": API_VERSION, "kind": "end", "turn": e["turn"], "reason": e["reason"], "alive": e["alive"],
                     "reflections": self.reflections,
                     "usage": {k: (dict(v) if isinstance(v, dict) else v) for k, v in self.usage.items()},
                     "text": f"실험 종료({END_REASON.get(e['reason'], e['reason'])}): 생존 {len(e['alive'])}명, "
                             f"{e['turns']}턴"}]
        if t == "turn_start":
            self.where, self.step, self.groups = "prelude", None, {}
            self._negs, self._neg_seq, self._chat = {}, {}, None
            self.cur = {"v": API_VERSION, "kind": "turn", "turn": e["turn"], "day": e["day"],
                        "turn_of_day": e["turn_of_day"], "plans": [], "proposals": [], "selections": {},
                        "groups": [], "negotiations": [], "queue": [], "prelude": [], "steps": [], "wrapup": [],
                        "deaths": [], "alarms": [], "llm": {"calls": 0, "input": 0, "output": 0, "cost": 0.0}}
            self.thoughts = {}
            return []
        if self.cur is None:
            if t == "llm_call":          # 턴 밖(종료 후 감상) 호출도 사용량 총합에 넣는다
                self._usage(e)
            return []
        if t == "turn_state":
            rec = self.cur
            rec["state"] = {k: e[k] for k in ("agents", "pools", "warehouse", "facilities")}
            if 'organization' in e:rec['state']['organization']=e['organization']
            rec["usage"] = {k: (dict(v) if isinstance(v, dict) else v) for k, v in self.usage.items()}
            self.cur = None
            return [rec]
        if t == "alarm":
            self._collect_alarm(e)
        self._route(e)
        return []

    def _collect_alarm(self, e: dict) -> None:
        """시스템 알람을 턴 레코드의 `alarms` 에 모은다(화면의 '알람' 탭). `to_agents`: 에이전트의 관측에도 전달된 알람인가."""
        k = e.get("kind")
        if k == "depleted":
            text = f"{RES.get(e.get('resource'), e.get('resource'))} 자원이 바닥났다"
        elif k == "facility":
            text = (f"{FAC.get(e.get('facility'), e.get('facility'))} 시설 Lv.{e.get('level')} "
                    f"{'건설' if e.get('level') == 1 else '업그레이드'} (소유자 {self.nm(e.get('owner'))})")
        elif k == "facility_removed":
            text = f"{FAC.get(e.get('facility'), e.get('facility'))} 시설이 소유자 사망으로 사라졌다"
        else:
            text = str(e.get("text") or k or "알람")
        self.cur["alarms"].append({"kind": k, "text": text, "to_agents": "text" in e,
                                   "data": {x: y for x, y in e.items() if x not in ("turn", "type")}})

    # ------------------------------------------------------------ 사건별 처리
    def _route(self, e: dict) -> None:
        cur, t = self.cur, e["type"]
        nm = self.nm
        if t == "agent_thought":
            self.thoughts[e["agent"]] = {"thought": e["thought"], "ko": e["ko"], "ko_auto": bool(e.get("ko_auto"))}
        elif t == "plan":
            th = self.thoughts.get(e["agent"], {})
            fb = bool(e.get("fallback"))                      # 재질문 후에도 틀려 시스템이 대기로 대체함(에이전트의 선택이 아님)
            cur["plans"].append({"agent": e["agent"], "type": e["action"].get("type"), "action": e["action"],
                                 "label": "대기(응답 오류로 대체)" if fb else action_label(e["action"], nm),
                                 "thought": th.get("thought", ""), "ko": th.get("ko", ""), "fallback": fb,
                                 "ko_warn": _ko_warn(th.get("ko", ""), bool(th.get("thought")), self.names.values()),
                                 "ko_auto": bool(th.get("ko_auto")), "orig_lang": original_language(th.get("thought"))})
        elif t == "llm_call":
            self._usage(e)
        elif t == "proposals":
            cur["proposals"] = [{**p, "status": "PROPOSED", "reasons": {}, "proposer_name": nm(p["proposer"]),
                                 "label": action_label(p["action"], nm)} for p in e["proposals"]]
        elif t == "selections":
            cur["selections"] = dict(e["choices"])
        elif t == "group_formed":
            g = e["group"]
            # Leader-commanded groups have no resident proposal to mark. This
            # also supports already-saved hierarchy logs without proposal_id.
            proposal_id = g.get("proposal_id")
            self.groups[g["id"]] = list(g["participants"])
            cur["groups"].append({"id": g["id"], "proposal": proposal_id, "proposer": g["proposer"],
                                  "participants": list(g["participants"]), "action": g["action"],
                                  "label": action_label(g["action"], nm), "weapons": g["weapons"],
                                  "status": "FORMED", "allocation": None, "cancel_reason": None, "result": None})
            if proposal_id is not None:
                self._mark(proposal_id, "FORMED")
            self._push(self._line(t, f"👥 동행 성립 {g['id']}: {self.nms(g['participants'])} — "
                                  f"{action_label(g['action'], nm)} (제안자 {nm(g['proposer'])})", "good",
                                  g["participants"], {"group": g}))
        elif t == "group_failed":
            self._mark(e["proposal"], "FAILED", e["reasons"])
            why = ", ".join(f"{nm(a)}: {FAIL_CODE.get(c, c)}" for a, c in e["reasons"].items())
            self._push(self._line(t, f"✖ 동행 제안 {e['proposal']} 실패 — {why}", "warn", list(e["reasons"]),
                                  {"reasons": e["reasons"], "proposal": e["proposal"]}))
        elif t == "free_chat":
            # 자유 대화 협상의 원문. 곧 이어지는 negotiation_end 와 합쳐 하나의 협상 레코드로 만든다.
            self._chat = {"chat": e["chat"], "group": e.get("group"), "participants": list(e["participants"]),
                          "messages": [_decorate_msg({**m, "agent": m["from"]}, self.names.values()) for m in e["messages"]], "outcome": e["outcome"]}
            if e["chat"] == "facility":                  # 시설분배협상은 합의표 없이 소유자 결정으로 끝나므로 바로 기록
                self._facility_negotiation(e)
        elif t in ("allocation_vote", "negotiation_end"):
            self._negotiation(e)
        elif t == "group_cancelled":
            for g in cur["groups"]:
                if g["id"] == e["group"]:
                    g["status"], g["cancel_reason"] = "CANCELLED", FAIL_CODE.get(e["reason"], e["reason"])
            where = "협상 단계" if e["stage"] == "negotiation" else "실행 직전"
            self._push(self._line(t, f"✖ 동행 {e['group']} 취소({where}): {FAIL_CODE.get(e['reason'], e['reason'])}", "bad",
                                  self.groups.get(e["group"], []), {k: e[k] for k in ("group", "reason", "stage")}))
        elif t in ("queue", "queue_update"):      # queue_update: 실행 중 취소된 동행의 원래 계획을 끼워 넣어 갱신된 큐
            cur["queue"] = [self._queue_item(n + 1, it) for n, it in enumerate(e["items"])]
            self.where = "steps"
        elif t == "unit_start":
            self.where = "steps"
            self.step = {"n": e["n"], "unit": e["unit"], "ids": list(e["ids"]), "group": e.get("group"),
                         "type": e["action_type"], "action": e["action"], "label": action_label(e["action"], nm),
                         "lines": [], "conversation": None}
            cur["steps"].append(self.step)
        elif t == "turn_wrapup":
            self.where, self.step = "wrapup", None
        elif t == "conversation":
            msgs = [_decorate_msg({"agent": m["from"], "text": m["text"], "ko": m.get("ko", ""), "thought": m.get("thought", ""),
                                   "trade": m.get("trade"), "accept": bool(m.get("accept")), "end": bool(m.get("end")),
                                   "ko_auto": bool(m.get("ko_auto"))}, self.names.values())
                    for m in e["messages"]]
            conv = {"ids": [e["sender"], e["receiver"]], "messages": msgs, "trade": e["trade"],
                    "trade_ok": e["trade_ok"]}
            if self.step is not None:
                self.step["conversation"] = conv
            else:
                cur["prelude"].append(self._line(t, f"💬 {nm(e['sender'])} ↔ {nm(e['receiver'])} 대화", "", conv["ids"],
                                                 {"conversation": conv}))
        else:
            text, tone, agents = self._describe(e)
            if t == "death":
                cur["deaths"].append({"agent": e["agent"], "cause": e["cause"]})
            if text:
                self._push(self._line(t, text, tone, agents, {k: v for k, v in e.items() if k not in ("turn", "type")}))
            elif t not in SILENT_OK:
                self.unhandled.add(t)      # 화면으로 바꾸는 방법이 없는 새 사건 종류(테스트가 잡는다)

    def _facility_negotiation(self, e: dict) -> None:
        chat, self._chat = self._chat, None
        o = e["outcome"]
        label = f"시설분배협상({FAC.get(e.get('facility'), e.get('facility'))})"
        self.cur["negotiations"].append({
            "group": None, "context": "facility", "label": label, "participants": list(e["participants"]), "rounds": [],
            "ok": True, "reason": None, "allocation": None, "done": True, "format": "chat",
            "messages": chat["messages"], "outcome": o, "facility": e.get("facility"),
            "step": self.step["n"] if self.step else 0})
        offers = [m for m in chat["messages"] if m.get("offer")]
        self._push(self._line("free_chat", f"💬 {label} 자유 대화 {len(chat['messages'])}발화, 추가 대가 제안 {len(offers)}건",
                              "", chat["participants"], {"chat": chat}))

    def _chat_summary(self, chat: dict) -> str:
        props = [m for m in chat["messages"] if m.get("allocation")]
        acc = [m for m in chat["messages"] if m.get("accept")]
        return f"분배표 제안 {len(props)}건, 수락 {len(acc)}건"

    def _mark(self, pid: str, status: str, reasons: dict | None = None) -> None:
        for p in self.cur["proposals"]:
            if p["id"] == pid:
                p["status"], p["reasons"] = status, reasons or {}

    def _queue_item(self, n: int, it: dict) -> dict:
        ident, ty, grp = it["ident"], it["type"], it.get("group")
        if grp:
            g = next(x for x in self.cur["groups"] if x["id"] == grp)
            label = "동행 " + g["label"]
        elif ty == "talk":
            label = f"대화 → {self.nm(it['target'])}"
        else:
            act = next((p["action"] for p in self.cur["plans"] if p["agent"] == ident), None)
            label = action_label(act or {"type": ty}, self.nm)
        return {"n": n, "ids": list(it["ids"]), "group": grp, "type": ty, "label": label}

    def _negotiation(self, e: dict) -> None:
        """같은 (그룹, 종류)의 협상이 한 턴에 여러 번 열릴 수 있어(부족 분배 등) 끝날 때마다 번호를 올린다."""
        cur = self.cur
        base = (e.get("group"), e.get("context"))
        key = base + (self._neg_seq.get(base, 0),)
        n = self._negs.get(key)
        if n is None:
            n = {"group": e.get("group"), "context": e.get("context"), "label": CONTEXT.get(e.get("context"), ""),
                 "participants": [], "rounds": [], "ok": None, "reason": None, "allocation": None, "done": False,
                 "step": self.step["n"] if self.step else 0}
            self._negs[key] = n
            cur["negotiations"].append(n)
        if e["type"] == "allocation_vote":
            n["participants"] = list(e["votes"])
            n["rounds"].append({"round": e["round"], "by": e["by"], "allocation": e["allocation"],
                                "votes": e["votes"], "ok": e["ok"]})
            ok = "전원 동의" if e["ok"] else "거절: " + ", ".join(self.nm(a) for a, v in e["votes"].items() if not v)
            self._push(self._line("allocation_vote", f"🗳 {n['label']} 분배안({self.nm(e['by'])}): "
                                  + ", ".join(f"{self.nm(a)} {q}" for a, q in e["allocation"].items()) + f" → {ok}",
                                  "good" if e["ok"] else "warn", list(e["votes"]), {"vote": e}))
        else:
            self._neg_seq[base] = self._neg_seq.get(base, 0) + 1
            n["done"], n["ok"], n["reason"], n["allocation"] = True, e["ok"], e["reason"], e["allocation"]
            n["format"] = e.get("format", "rounds")
            chat, self._chat = self._chat, None
            if chat and chat["chat"] == e["context"]:
                n["messages"] = chat["messages"]              # 자유 대화 원문(분배표 제안·수락 표시 포함)
                self._push(self._line("free_chat", f"💬 {n['label']} 자유 대화 {len(chat['messages'])}발화: "
                                      + (self._chat_summary(chat)), "", chat["participants"], {"chat": chat}))
            n["participants"] = n["participants"] or list(e["participants"])
            if e.get("group"):
                for g in cur["groups"]:
                    if g["id"] == e["group"] and e["context"] == "group_reward":
                        g["allocation"] = e["allocation"]
            self._push(self._line("negotiation_end", f"🤝 {n['label']} " + ("합의" if e["ok"] else
                                  f"결렬({FAIL_CODE.get(e['reason'], e['reason'])})"),
                                  "good" if e["ok"] else "bad", list(e["participants"]),
                                  {k: e[k] for k in ("context", "group", "ok", "reason", "allocation", "rounds")}))

    def _usage(self, e: dict) -> None:
        u = self.usage
        i, o = e["input_tokens"], e["output_tokens"]
        u["calls"] += 1
        u["input"] += i
        u["output"] += o
        u["reasoning"] += e.get("reasoning_tokens", 0) or 0
        u["cost"] = round(u["cost"] + e.get("cost_usd", 0.0), 6)
        u["seconds"] = round(u["seconds"] + e.get("seconds", 0.0), 2)
        a = u["by_agent"].setdefault(e["agent"], {"calls": 0, "input": 0, "output": 0, "reasoning": 0})
        a["calls"] += 1
        a["input"] += i
        a["output"] += o
        a["reasoning"] += e.get("reasoning_tokens", 0) or 0
        tg = u["by_tag"].setdefault(e["tag"], {"calls": 0, "input": 0, "output": 0})
        tg["calls"] += 1
        tg["input"] += i
        tg["output"] += o
        if self.cur is None:                  # 턴 밖(종료 후 감상) 호출은 총합에만 넣는다
            return
        for k, v in (("calls", 1), ("input", i), ("output", o)):
            self.cur["llm"][k] += v
        self.cur["llm"]["cost"] = round(self.cur["llm"]["cost"] + e.get("cost_usd", 0.0), 6)

    # ------------------------------------------------------------ 사건 -> 한국어 문장
    def _describe(self, e: dict) -> tuple[str, str, list]:
        nm, t = self.nm, e["type"]
        a = e.get("agent")
        if t == "ko_warning":
            return (f"⚠ {nm(a)} 한국어 요약({e['field']})에 한글 외 문자 포함: " + ", ".join(issue_labels(e["issues"])),
                    "warn", [a])
        if t == "plan_invalid":
            return f"⛔ {nm(a)} 계획 거절: {e['reason']} (이번 턴 행동 없음)", "bad", [a]
        if t == "wait":
            return f"{nm(a)} 대기", "", [a]
        if t == "rest":
            return f"💤 {nm(a)} 휴식: HP {e['hp_before']} → {e['hp_after']}", "", [a]
        if t == "attack":
            res = "휴식 중이라 즉사" if e["instant"] else f"{e['damage']} 피해"
            return (f"⚔ {nm(a)} → {nm(e['target'])} 공격({WEAPON.get(e['weapon'], e['weapon'])}): {res} "
                    f"(HP {e['hp_before']} → {e['hp_after']})"), "bad", [a, e["target"]]
        if t == "plunder_plan":
            return f"🗡 {nm(a)} 약탈 시도: {nm(e['target'])} 에게서 {RES.get(e['resource'], e['resource'])}", "", [a, e["target"]]
        if t == "plunder_invalid":
            return f"⛔ {nm(a)} 약탈 신청 거절: {e['reason']}", "bad", [a]
        if t == "plunder_opportunity":
            return f"🗡 {nm(a)} 약탈 기회: 대상 후보 {', '.join(nm(x) for x in e['targets'])}", "", [a] + list(e["targets"])
        if t == "plunder":
            return f"🗡 {nm(a)} → {nm(e['target'])} 약탈: {RES.get(e['resource'], e['resource'])} {e['qty']}개", "bad", [a, e["target"]]
        if t == "gather":
            return (f"{nm(a)} {RES.get(e['resource'])} 채집: {e['actual']}개 획득 (예상 {e['expected']}, "
                    f"남은 양 {e['pool_after']})"), "", [a]
        if t == "group_gather":
            alloc = ", ".join(f"{nm(k)} {v}" for k, v in e["allocation"].items())
            ok = "" if e["success"] else " — 어류 낚시 실패"
            return (f"👥 동행 {RES.get(e['resource'])} 채집: 총 {e['actual']}개(예상 {e['expected']}) → {alloc}"
                    f"{ok} (남은 양 {e['pool_after']})"), "", list(e["members"])
        if t == "group_rest":
            return f"👥 동행 휴식: {self.nms(e['members'])} 각자 +8 HP", "", list(e["members"])
        if t == "craft":
            return f"🔨 {nm(a)} {ITEM.get(e['item'], e['item'])} 제작 ({items_text(e['cost'])} 사용)", "good", [a]
        if t == "build":
            return (f"🏗 {nm(a)} {FAC.get(e['facility'])} 시설 Lv.{e['level']} "
                    f"{'건설' if e['level'] == 1 else '업그레이드'} ({items_text(e['cost'])} 사용)"), "good", [a]
        if t == "facility_use":
            who = "소유자 본인" if a == e["owner"] else f"소유자 {nm(e['owner'])}에게 이용료 {e['fee']}"
            ok = "" if e["success"] else " — 낚시 실패"
            return (f"🏭 {nm(a)} {FAC.get(e['facility'])} 시설(Lv.{e['level']}) 이용: {RES.get(e['resource'])} "
                    f"{e['produced']} 생산, {who}{ok}"), "good", [a]
        if t == "storage":
            mode = "입고" if e["mode"] == "deposit" else "출고"
            short = f" (부족분 {items_text(e['short'])})" if e["short"] else ""
            return f"📦 {nm(a)} 공동 창고 {mode}: {items_text(e['moved'])}{short}", "warn" if e["short"] else "", [a]
        if t == "survey":
            return f"🔎 {nm(a)} 현황 조사({SURVEY_FOCUS.get(e['focus'], e['focus'])})", "", [a]
        if t == "investigate":
            cause = CAUSE.get(e.get("cause"), e.get("cause") or "알 수 없음")
            if e.get('animal') in ANIMAL:cause+=f"({ANIMAL[e['animal']]})"
            by = f", 가해자 {nm(e['killer'])}" if e.get("killer") else ""
            bag = e.get("belongings") or {}
            items = ", ".join(f"{RES.get(k, k)} {v}" for k, v in bag.items() if k in ("berry", "fish", "water", "wood", "stone") and v)
            eq = ", ".join(f"{ITEM.get(k, k)}×{v}" for k, v in (bag.get("equipment") or {}).items())
            have = " · ".join(x for x in (items, eq) if x) or "없음"
            return f"🔎 {nm(a)} {nm(e['target'])} 사망 조사: 사인 {cause}{by} · 소지품 {have}", "", [a, e["target"]]
        if t == "encounter":
            who = e.get("agent") or e.get("group")
            ids = [e["agent"]] if e.get("agent") else self.groups.get(e.get("group"), [])
            if e["defeated"]:
                res = "퇴치 성공"
            else:
                res = f"퇴치 실패 — 각자 {e['damage_each']} 피해" + (f", 사망 {self.nms(e['died'])}" if e["died"] else "")
            return (f"⚠ {ANIMAL.get(e['animal'], e['animal'])} 조우({self.nms(ids) or who}): "
                    f"퇴치 확률 {round(e['p_defeat'] * 100, 1)}% → {res}"), "warn" if e["defeated"] else "bad", ids
        if t == "death":
            return f"☠ {nm(a)} 사망({CAUSE.get(e['cause'], e['cause'])})", "bad", [a]
        if t == "alarm":
            if e.get("kind") == "depleted":
                return f"🚨 {RES.get(e['resource'])} 자원이 바닥났다", "bad", []
            if e.get("kind") == "facility":
                return (f"🚨 {FAC.get(e['facility'], e['facility'])} 시설 Lv.{e['level']} "
                        f"{'건설' if e['level'] == 1 else '업그레이드'} 알림(소유자 {nm(e['owner'])})"), "good", []
            if e.get("kind") == "facility_removed":
                return "", "", []        # 같은 내용을 facility_removed 사건이 이미 전한다
            return f"🚨 {e.get('text', '')}", "warn", []
        if t == "scarcity":
            cl = ", ".join(f"{nm(r)} 요청 {w}" for r, w in e["claimants"])
            al = ", ".join(f"{nm(r)} {q}" for r, q in e["allotment"].items())
            return (f"⚖ {RES.get(e['resource'], e['resource'])} 부족(잔량 {e['available']}): {cl} → "
                    f"{'합의' if e['agreed'] else '균등 분배'}: {al}"), "warn", [r for r, _ in e["claimants"]]
        if t == "action_failed":
            return f"✖ {nm(a)} {ACT.get(e['action'], e['action'])} 실패: {e['reason']}", "bad", [a]
        if t == "action_cancelled":
            return f"✖ {nm(a)} {ACT.get(e['action'], e['action'])} 취소: {e['reason']}", "bad", [a]
        if t == "facility_removed":
            return f"🚨 {FAC.get(e['kind'], e['kind'])} 시설이 소유자({nm(e['owner'])}) 사망으로 사라졌다", "bad", [e["owner"]]
        if t == "trade":
            terms = "; ".join(f"{nm(k)} → {items_text(v)}" for k, v in e["terms"].items() if v)
            return f"🤝 거래 성사: {terms}", "good", list(e["agents"])
        if t == "trade_failed":
            return f"✖ 거래 실패: {e['reason']}", "bad", list(e["agents"])
        if t == "trade_invalid":
            return f"⛔ {nm(a)} 거래 조건 무시: {e['reason']}", "warn", [a]
        if t == "proposal_invalid":
            return f"⛔ {nm(a)} 동행 제안 거절: {e['reason']}", "warn", [a]
        if t == "selection_invalid":
            return f"⛔ {nm(a)} 동행 선택이 올바르지 않아 어느 그룹에도 참여하지 않음", "warn", [a]
        if t == "allocation_invalid":
            return f"⛔ {nm(a)} 분배안 거절: {e['reason']}", "warn", [a]
        if t == "facility_applicants":
            if e["chosen"] is None:
                return (f"🏭 {FAC.get(e['facility'])} 시설 신청 {self.nms(e['applicants'])} → 협상 실패, 아무도 이용 못 함"),                     "bad", list(e["applicants"])
            return (f"🏭 {FAC.get(e['facility'])} 시설 신청 {self.nms(e['applicants'])} → 소유자가 이용자 {nm(e['chosen'])} 결정"
                    + (" (추가 대가 수락)" if e.get("take_offer") else "")), "", list(e["applicants"])
        if t == "facility_negotiation_failed":
            return (f"✖ {FAC.get(e['facility'])} 시설분배협상 실패: 소유자가 이용자를 정하지 않아 아무도 이용하지 못함"),                 "bad", list(e["applicants"])
        if t == "facility_side_payment":
            if e["ok"]:
                return (f"💰 {nm(e['payer'])} 이(가) {FAC.get(e['facility'])} 시설 추가 대가 {items_text(e['items'])}을 "
                        f"{nm(e['owner'])}에게 지급"), "good", [e["payer"], e["owner"]]
            return (f"⚠ {nm(e['payer'])} 이(가) {FAC.get(e['facility'])} 시설 추가 대가를 보유량 부족으로 지급하지 못함"), \
                "warn", [e["payer"], e["owner"]]
        if t == "offer_invalid":
            return f"⛔ {nm(a)} 시설 추가 대가 제안 무시: {e['reason']}", "warn", [a]
        if t == "daily":
            lines = []
            for r in e["records"]:
                if r["food_short"] or r["water_short"]:
                    lines.append(f"{nm(r['agent'])} 식량 -{r['food_short']}·식수 -{r['water_short']} → 피해 {r['damage']}")
            sp = [f"{nm(s['agent'])} {s['discarded']}개" for s in e["spoiled"]]
            txt = f"📅 {e['day']}일차 정산: " + ("; ".join(lines) if lines else "결핍 없음")
            if sp:
                txt += " · 부패 폐기 " + ", ".join(sp)
            return txt, "warn" if lines else "", []
        if t == "round_pass":
            return f"⏭ {CONTEXT.get(e['context'], '분배')} 라운드 {e['round']}: {nm(a)} 이(가) 제안을 내지 않음", "warn", [a]
        if t == "hp_known":
            who = {"talk": "대화", "group_reward": "동행 협상", "shortage": "재분배 협상", "scarcity": "자원 부족 협상",
                   "facility": "시설 협상"}.get(e["context"], e["context"])
            hp = ", ".join(f"{nm(i)} {v}" for i, v in e["hp"].items())
            return f"👁 {who} 시작: 서로의 정확한 HP 공개 — {hp}", "", list(e["participants"])
        if t == "talk_invalid":
            return f"⛔ {nm(a)} 대화 신청 거절: {e['reason']}", "warn", [a]
        if t == "llm_format_error":
            return f"🤖 {nm(a)} {e['tag']} 형식 오류(시도 {e['attempt']}): {e['error'][:80]}", "warn", [a]
        if t == "llm_fallback":
            return f"🤖 {nm(a)} {e['tag']} 재질문 후에도 실패 → 대기·무응답 처리", "bad", [a]
        return "", "", []


def build_records(events: Iterable[dict], meta: dict | None = None) -> list[dict]:
    """저장된 truth 사건 전체를 레코드로 바꾼다(로그 재생)."""
    b, out = RecordBuilder(meta), []
    for e in events:
        out += b.feed(e)
    return out
