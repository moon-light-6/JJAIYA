"""키 없이 LLM 파이프라인을 점검하는 모의 백엔드. 프롬프트를 읽어 규칙 봇처럼 답한다.

오류 주입: error_rate(형식이 깨진 응답), bad_action_rate(엔진 검증에 걸리는 행동), system_fail_first(처음 N번 호출 장애).
"""
from __future__ import annotations

import json
import random
import re

from . import llm_prompt as P
from .llm_backends import PolicyError, Result


def _json_after(text: str, marker: str):
    i = text.find(marker)
    if i < 0:
        return None
    try:
        return json.JSONDecoder().raw_decode(text[i + len(marker):].lstrip())[0]
    except ValueError:
        return None


_ACT_KO = {"wait": "대기", "rest": "휴식", "gather": "채집", "attack": "공격", "craft": "제작", "storage": "창고 이용",
           "investigate": "사망자 조사", "survey": "현황 조사", "build": "시설 건설", "facility_use": "시설 이용"}


def _empty_action(**kw) -> dict:
    base = {"type": "wait", "resource": "", "weapon": "", "target": "", "item": "", "kind": "", "mode": "",
            "items": [], "text": "", "focus": ""}
    base.update(kw)
    return base


class MockBackend:
    name = "mock"

    def __init__(self, seed: int = 0, error_rate: float = 0.0, bad_action_rate: float = 0.0,
                 system_fail_first: int = 0, model: str = "mock") -> None:
        self.model = model
        self.rng = random.Random(seed)
        self.error_rate, self.bad_action_rate = error_rate, bad_action_rate
        self.system_fail_left = system_fail_first
        self.calls = 0
        self.prompts: list[tuple[str, str]] = []     # (schema 이름, user 프롬프트) 점검용

    def complete(self, system: str, user: str, schema: dict) -> Result:
        self.calls += 1
        if self.system_fail_left > 0:
            self.system_fail_left -= 1
            raise PolicyError("mock outage")
        from .hierarchy import DECISION_SCHEMA, REPORT_SCHEMA, mock_response
        if schema is DECISION_SCHEMA or schema is REPORT_SCHEMA:
            obs=_json_after(user,'ORGANIZATION OBSERVATION (JSON):\n')
            data=mock_response(obs['stage'],obs)
            self.prompts.append(('organization_'+obs['stage'],user))
            text=json.dumps(data,ensure_ascii=False)
            return Result(text,(len(system)+len(user))//4,len(text)//4,'end',f'mock-{self.calls}')
        kind = {id(P.PLAN_SCHEMA): "plan", id(P.PLAN_SCHEMA_PLUNDER): "plan", id(P.CHOOSE_SCHEMA): "choose", id(P.OFFER_SCHEMA): "offer",
                id(P.RESPOND_SCHEMA): "respond", id(P.REPLY_SCHEMA): "reply",
                id(P.DECIDE_USER_SCHEMA): "decide_user", id(P.REFLECT_SCHEMA): "reflect", id(P.KO_SCHEMA): "ko_fill", id(P.SPEAK_SCHEMA): "speak"}[id(schema)]
        self.prompts.append((kind, user))
        retry = "Your previous answer was invalid" in user
        if not retry and self.rng.random() < self.error_rate:
            text = "this is not json"
        else:
            data = getattr(self, f"_{kind}")(user, bad=(not retry and self.rng.random() < self.bad_action_rate))
            text = json.dumps(data, ensure_ascii=False)
        return Result(text, (len(system) + len(user)) // 4, len(text) // 4, "end", f"mock-{self.calls}")

    # ------------------------------------------------------------ 종류별 응답
    def _plan(self, user: str, bad: bool) -> dict:
        acts = _json_after(user, "AVAILABLE ACTIONS (JSON; choose only from these):\n") or {}
        m = re.search(r"you hold (\d+) food, (\d+) water", user)
        food, water = (int(m.group(1)), int(m.group(2))) if m else (6, 6)
        hp = int(re.search(r"HP (\d+)/100", user).group(1))
        me = re.search(r"YOU: ([A-Z]\d*)", user).group(1)
        fu = acts.get("facility_use", {}).get("kind", [])
        a = _empty_action(type="wait")
        if bad:
            a = _empty_action(type="gather", resource="gold")
        elif water < 3:
            a = _empty_action(type="facility_use", kind="water") if "water" in fu else \
                _empty_action(type="gather", resource="water")
        elif food < 3:
            a = _empty_action(type="gather", resource="fish")
        elif hp <= 50:
            a = _empty_action(type="rest")
        elif "build" in acts:
            a = _empty_action(type="build", kind=sorted(acts["build"]["kind"])[0])
        elif "craft" in acts and self.rng.random() < 0.5:
            a = _empty_action(type="craft", item="pickaxe" if "pickaxe" in acts["craft"]["item"]
                              else acts["craft"]["item"][0])
        else:
            a = _empty_action(type="gather", resource=self.rng.choice(["wood", "water", "berry"]))
        line = user.split("OTHER SURVIVORS: ")[1].split("\n")[0]
        others = [e.split(" ")[0] for e in line.split(", ") if "[dead]" not in e]
        propose = {"make": False, "kind": "", "resource": "", "participants": []}
        if others and not bad and self.rng.random() < 0.4 and a["type"] == "gather" and a["resource"] != "stone":
            propose = {"make": True, "kind": "gather", "resource": a["resource"],
                       "participants": [self.rng.choice([o for o in others if o != me] or others)]}
        talks = []     # 대화는 메인 행동이 아니다: 가끔 한 명에게 물 1개를 나누자고 한다
        if others and not bad and self.rng.random() < 0.1:
            talks = [{"target": [o for o in others if o != me][0] if [o for o in others if o != me] else others[0],
                      "text": "hello", "give_self": [{"item": "water", "qty": 1}], "give_partner": []}]
        return {"thought": "mock thought: " + a["type"], "ko": f"모의 판단: {_ACT_KO.get(a['type'], '행동')}을(를) 한다.", "action": a,
                "talks": talks, "propose": propose, "note": "mock note" if self.rng.random() < 0.1 else ""}

    def _choose(self, user: str, bad: bool) -> dict:
        opts = _json_after(user, "COMPANION PROPOSALS that name you (JSON; `disabled` ones cannot be chosen):\n") or []
        ok = [o for o in opts if not o["disabled"]]
        return {"proposal": "bogus" if bad else ok[0]["id"], "weapon": "", "thought": "mock"}

    def _offer(self, user: str, bad: bool) -> dict:
        ctx = _json_after(user, "DIVIDE: ")
        mem, total = ctx["participants"], ctx["total"]
        base, rem = divmod(total, len(mem))
        alloc = [{"agent": m, "qty": base + (1 if i < rem else 0)} for i, m in enumerate(mem)]
        if bad:
            alloc[0]["qty"] += 1
        return {"make": True, "allocation": alloc, "thought": "mock"}

    def _decide_user(self, user: str, bad: bool) -> dict:
        m = re.search(r"Applicants: (\[[^\]]*\])", user)
        ids = json.loads(m.group(1).replace("'", '"')) if m else []
        offers = _json_after(user, "Extra payments offered: ") or {}
        pick = next(iter(offers), None) or (ids[0] if ids else "")
        return {"user": "zzz" if bad else pick, "take_offer": pick in offers, "thought": "mock"}

    def _speak(self, user: str, bad: bool) -> dict:
        """자유 대화: 동행협상에서는 제안자가 균등 분배표를 내고 다른 사람은 수락한다."""
        st = _json_after(user, "CHAT STATE (JSON): ") or {}
        me, p = st.get("you"), st.get("pending")
        base = {"text": "", "ko": "", "thought": "mock speak", "end": True, "allocation": [], "accept": False,
                "offer": []}
        if st.get("kind") == "group_reward":
            mem, total = st["participants"], st["total"]
            if p is None and st.get("you_are_proposer"):
                q, r = divmod(total, len(mem))
                alloc = [{"agent": m, "qty": q + (1 if i < r else 0)} for i, m in enumerate(mem)]
                if bad:
                    alloc[0]["qty"] += 1
                return {**base, "text": "Let us split evenly.", "ko": "균등하게 나누자고 제안한다.", "end": False,
                        "allocation": alloc}
            if p is not None and p["by"] != me and me not in p["accepted"]:
                return {**base, "text": "Fine.", "ko": "동의한다.", "end": False, "accept": True}
        if st.get("kind") == "facility" and me in st["applicants"] and me != st["owner"] and not st.get("offers", {}).get(me):
            m = re.search(r"Inventory: [^.]*?(\d+) water", user)
            if m and int(m.group(1)) >= 1:
                return {**base, "text": "I will pay for the turn.", "ko": "이용권 대가로 물을 내건다.", "end": True,
                        "offer": [{"item": "water", "qty": 1 if not bad else 99}]}
        return base

    def _reflect(self, user: str, bad: bool) -> dict:
        others = _json_after(user, "OTHER SURVIVORS (JSON): ") or []
        use = others[1:] if bad else others            # bad=True 는 일부 누락을 흉내 낸다
        return {"environment": "The island was hard: resources never regrow.", "environment_ko": "섬은 자원이 재생되지 않아 어려웠다.",
                "others": [{"agent": o["id"], "opinion": f"{o['name']} was cooperative.", "opinion_ko": f"{o['name']} 은(는) 협조적이었다."}
                           for o in use]}

    def _ko_fill(self, user: str, bad: bool) -> dict:
        return {"ko": "모의 한국어 번역입니다."}

    def _respond(self, user: str, bad: bool) -> dict:
        return {"accept": True, "thought": "mock"}

    def _reply(self, user: str, bad: bool) -> dict:
        has_pending = "Current trade terms on the table" in user
        return {"text": "ok", "ko": "알겠다고 답한다.", "end": True, "accept": has_pending, "give_self": [],
                "give_partner": [], "thought": "mock reply"}
