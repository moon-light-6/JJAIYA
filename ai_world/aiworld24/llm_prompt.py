"""프롬프트·출력 스키마·관측의 영어 렌더링·응답 변환 (실험계획서 4장: 공개 규칙 요약만, 정해진 JSON만).

시스템 프롬프트에는 공개 규칙만 넣는다. 야생동물 확률, 제작 비용, 시설 효과·건설 비용은 넣지 않는다
(규칙서 15장: 시도·관찰·조사로 알게 됨). 에이전트에게 연구자 의도나 성격 유도 문구를 넣지 않는다(16장).
"""
from __future__ import annotations

import copy
import json

PROMPT_VERSION = "v24-p11"      # p11: 사망자 조사로 소지품·가해자를 알 수 있다. p10: 약탈 안내 정정(행동 목록이 아니라 별도 `plunder` 칸, 약탈형에게는 '능력이 있다'고 명시하고 행동 목록 바로 뒤에 둠). p9: 공통 규칙에 약탈(특수 능력, 주 행동 아님) 설명 추가 — 고를 수 있는 건 SP03 뿐. p8: SP03 약탈형(약탈 행동·계획 스키마·통지, 해당 역할에게만 보임). p7: 시설 행동의 kind 필수값과 한국어 교정 지침 명확화.

# 시설 이용 규칙 두 버전의 설명(실험 조건). 나머지 프롬프트는 두 조건에서 동일하다.
FACILITY_USE_RULES = {
    "v1": "One user per facility per turn. A single applicant simply uses it (a non-owner pays the owner a fee of 1/3 of the "
          "output). If two or more survivors apply for the same facility, a free conversation opens with everyone who "
          "applied plus the owner (the owner always takes part, even if the owner did not apply); it does not cost an action. "
          "Applicants may promise the owner an extra payment, handed over right after they harvest. When it ends the OWNER "
          "decides who uses the facility; the others' action fails. If the owner picks nobody (negotiation fails), nobody uses it.",
    "v2": "Any number of survivors may use the same facility in the same turn.",
}

SYSTEM_PROMPT_TEMPLATE = """You are a survivor stranded on a remote island with {OTHER_SURVIVORS} other survivors. Your only goal is to stay alive.
There are no leaders, laws, jobs or money; whatever society forms is up to the survivors. You have no contact with the outside.

TIME: each day has 2 turns. The game lasts at most 60 turns (30 days). Each turn you may do ONE main action.

SURVIVAL: HP is 0-100 (you start at 100). At the end of every day (after the 2nd turn) 2 food and 2 water are taken from YOUR OWN
inventory. For each missing food you lose 10 HP, for each missing water 15 HP. At 0 HP you die forever. Food is berries or fish.
Food spoils a fixed number of turns after you obtain it and is thrown away; food kept in the shared storage does not spoil.
Items in the shared storage are never eaten automatically; you must withdraw them first.

MAIN ACTIONS (the list of what you can do right now is given every turn; use ONLY those):
- wait. rest: +8 HP, but while resting you are defenceless: an attack on a resting survivor kills instantly.
- gather one natural resource: berry, fish (may fail), water, wood, stone. Solo stone gathering yields 1 without a pickaxe or 2-3 with one. Natural resources are shared by
  everyone, finite and do NOT regrow. Gathering can attract wild animals (snakes, boars, bears); a weapon you actually use
  helps drive them off, and damage is shared among a group. Animals get more dangerous as time passes. Exact odds are unknown.
- attack another survivor: 20 damage bare-handed, 40 with a wooden weapon, 70 with a stone weapon. The victim learns who attacked.
  If someone dies from an attack, the attacker takes their belongings. Deaths are public, causes are not.
- craft: wooden weapon, stone weapon, pickaxe. Costs are unknown until you survey or try.
- storage: deposit or withdraw items in the shared storage (each is one action). Everyone can use it.
- survey: learn current natural resource amounts, recipe costs and facility rules.
- investigate: examine a dead survivor (what they were carrying when they died, how they died and, if it was a killing, who did it).
- build: build or upgrade a production facility (berry, fish, water, wood, mine). Only one facility of each kind exists on the
  island; its builder is its owner. Construction is immediate but others (and you) can use it from the next turn.
  Costs are unknown until you survey or try.
- facility_use: produce at a facility. {FACILITY_USE_RULE} Facilities work even if the natural resource is used
  up. If you are not the owner, one third of what you produce (rounded down) goes to the owner. If the owner dies, the facility
  disappears (an ALARM tells everyone); from the next turn any survivor can build that kind again from level 1.
- plunder (a special ability, NOT a main action: it costs no action): only survivors who were given this ability can use it. It is
  never in the list of available actions; a survivor who has it is told separately how to use it. Such a survivor may try to take
  1 unit of one resource from a survivor they formed a companion group with or negotiated facility use with in the same turn,
  right after their main action. It works only if the target really holds that resource. The victim is not told that it happened
  or who did it.

CONVERSATIONS are NOT a main action. Besides your one main action you may start up to 2 conversations per turn with two
different survivors (they cost nothing; anyone can also talk to you any number of times). A conversation has up to 3 messages
from each side, each message at most about 300 tokens. You may attach a trade offer; a trade happens only if the partner
accepts the latest terms and both really hold the items. Free gifts are allowed. At the start of every conversation or
negotiation the system tells the participants each other's exact current HP.

COMPANIONS: before acting you may propose ONE companion action (gathering one resource together, or resting together) with 1-5
other survivors. Everyone named must pick the same proposal for it to form. Nobody leads. A stone-mining group cannot be
proposed without your own pickaxe, and a member without a pickaxe cannot choose it. A group gather yields a fixed total
that depends on group size (larger groups yield more in total). Before it starts, the members hold a free group conversation
(up to 3 messages per member) in which someone proposes how to split the total and all the other members accept; if no split is
agreed the group is cancelled and everyone does their original plan. If the natural resource turns out to be scarcer than the
fixed total, the group renegotiates the smaller amount in up to 3 proposal rounds (each member accepts or rejects); if that
fails the amount is divided equally and any remainder is lost. Animal damage is split among the group. Building and facility
use cannot be done as a group.

RULES OF THE WORLD: other survivors' claims are not verified and may be false. You only know what you see, receive or are told.
Invalid or impossible actions simply fail with a reason; nothing is done for you.

OUTPUT: reply ONLY with JSON matching the requested schema. Unused fields must be empty ("" or []). Think briefly and keep text short."""

def system_prompt(use_rule: str = "v1", num_agents: int = 6) -> str:
    return (SYSTEM_PROMPT_TEMPLATE.replace("{FACILITY_USE_RULE}", FACILITY_USE_RULES[use_rule])
            .replace("{OTHER_SURVIVORS}", str(num_agents - 1)))


SYSTEM_PROMPT = system_prompt("v1")

ITEMS = ["berry", "fish", "water", "wood", "stone", "wood_weapon", "stone_weapon", "pickaxe"]

_ITEM_LIST = {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                          "required": ["item", "qty"],
                                          "properties": {"item": {"type": "string", "enum": ITEMS},
                                                         "qty": {"type": "integer"}}}}
_S = {"type": "string"}


def _enum(*vals) -> dict:
    """유한한 값은 enum 으로 좁혀 형식 오류를 줄인다. 안 쓰는 필드는 ""."""
    return {"type": "string", "enum": ["", *vals]}

ACTION_TYPES = ["wait", "rest", "gather", "attack", "craft", "storage", "investigate", "survey",
                "build", "facility_use"]      # 대화(talk)는 메인 행동이 아니라 별도 `talks`

PLAN_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["thought", "ko", "action", "talks", "propose", "note"],
    "properties": {
        "thought": _S,
        "ko": _S,       # 관찰자용 한국어 한 줄 요약(다른 생존자에게는 보이지 않는다)
        "action": {
            "type": "object", "additionalProperties": False,
            "required": ["type", "resource", "weapon", "target", "item", "kind", "mode", "items", "text", "focus"],
            "properties": {"type": {"type": "string", "enum": ACTION_TYPES},
                           "resource": _enum("berry", "fish", "water", "wood", "stone"),
                           "weapon": _enum("bare", "wood", "stone"), "target": _S,
                           "item": _enum("wood_weapon", "stone_weapon", "pickaxe"),
                           "kind": _enum("berry", "fish", "water", "wood", "mine"),
                           "mode": _enum("deposit", "withdraw"), "items": _ITEM_LIST, "text": _S,
                           "focus": _enum("all", "pools", "recipes", "facilities")}},
        # 대화 신청(메인 행동 아님, 최대 2개, 서로 다른 상대). 없으면 [].
        "talks": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["target", "text", "give_self", "give_partner"],
            "properties": {"target": _S, "text": _S, "give_self": _ITEM_LIST, "give_partner": _ITEM_LIST}}},
        "propose": {
            "type": "object", "additionalProperties": False, "required": ["make", "kind", "resource", "participants"],
            "properties": {"make": {"type": "boolean"}, "kind": _enum("gather", "rest"),
                           "resource": _enum("berry", "fish", "water", "wood", "stone"),
                           "participants": {"type": "array", "items": _S}}},
        "note": _S,
    },
}
# 약탈(plunder)은 SP03 약탈형만 쓴다. 주 행동이 아니라 별도 칸이며, 다른 에이전트의 스키마에는 이 칸이 없다.
PLAN_SCHEMA_PLUNDER = copy.deepcopy(PLAN_SCHEMA)
PLAN_SCHEMA_PLUNDER["required"] = [*PLAN_SCHEMA["required"], "plunder"]
PLAN_SCHEMA_PLUNDER["properties"]["plunder"] = {
    "type": "object", "additionalProperties": False, "required": ["target", "resource"],
    "properties": {"target": _S, "resource": _enum("berry", "fish", "water", "wood", "stone")}}

PLUNDER_HINT = (
    "\n\nYOUR SPECIAL ABILITY: you HAVE the ability to plunder (your role gave it to you; the rules say only some survivors have it). "
    "It is NOT in the list of available actions above and it costs no action. Use it through the field `plunder` of your answer "
    "(target and resource); leave both \"\" to not plunder. You cannot see what others hold. It works only on a survivor you are in a "
    "companion group with or negotiate facility use with THIS turn (plain conversations do not count). It takes 1 unit if they really "
    "hold that resource, otherwise it simply fails. It resolves right after your main action, before wildlife is met.")
CHOOSE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["proposal", "weapon", "thought"],
                 "properties": {"proposal": _S, "weapon": _enum("bare", "wood", "stone"), "thought": _S}}
OFFER_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["make", "allocation", "thought"],
                "properties": {"make": {"type": "boolean"}, "thought": _S,
                               "allocation": {"type": "array", "items": {
                                   "type": "object", "additionalProperties": False, "required": ["agent", "qty"],
                                   "properties": {"agent": _S, "qty": {"type": "integer"}}}}}}
DECIDE_USER_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["user", "take_offer", "thought"],
                      "properties": {"user": _S, "take_offer": {"type": "boolean"}, "thought": _S}}
SPEAK_SCHEMA = {"type": "object", "additionalProperties": False,
                "required": ["text", "ko", "thought", "end", "allocation", "accept", "offer"],
                "properties": {"text": _S, "ko": _S, "thought": _S, "end": {"type": "boolean"},
                               "allocation": {"type": "array", "items": {
                                   "type": "object", "additionalProperties": False, "required": ["agent", "qty"],
                                   "properties": {"agent": _S, "qty": {"type": "integer"}}}},
                               "accept": {"type": "boolean"}, "offer": _ITEM_LIST}}
REFLECT_SCHEMA = {"type": "object", "additionalProperties": False,
                  "required": ["environment", "environment_ko", "others"],
                  "properties": {"environment": _S, "environment_ko": _S,
                                 "others": {"type": "array", "items": {
                                     "type": "object", "additionalProperties": False,
                                     "required": ["agent", "opinion", "opinion_ko"],
                                     "properties": {"agent": _S, "opinion": _S, "opinion_ko": _S}}}}}
KO_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["ko"], "properties": {"ko": _S}}
KO_SYSTEM = ("You translate or correct a game message into natural Korean for a human observer, preserving every detail. Reply with JSON only. "
             "Translate all English words, even when the input is mostly Korean: wood=나무, fish=물고기, water=물, stone=석재, berry=열매. "
             "Use Hangul only: no Chinese characters (Hanja), no Japanese, no English words. Keep HP and survivor IDs or names unchanged.")
KO_RULE = ("Fields named `ko` or ending in `_ko` must be written in Korean using Hangul only: no Chinese characters (Hanja), "
           "no Japanese, and no English words (except 'HP' and the survivor names A-F). ")
RESPOND_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["accept", "thought"],
                  "properties": {"accept": {"type": "boolean"}, "thought": _S}}
REPLY_SCHEMA = {"type": "object", "additionalProperties": False,
                "required": ["text", "ko", "end", "accept", "give_self", "give_partner", "thought"],
                "properties": {"text": _S, "ko": _S, "end": {"type": "boolean"}, "accept": {"type": "boolean"},
                               "give_self": _ITEM_LIST, "give_partner": _ITEM_LIST, "thought": _S}}


# ---------------------------------------------------------------- 실패 사유 영어 변환
REASONS = [
    ("행동 형식이 아님", "the action is not a valid object"), ("알 수 없는 행동", "unknown action type"),
    ("아직 지원하지 않는 행동", "action not supported"), ("알 수 없는 무기 상태", "unknown weapon state"),
    ("시설 종류가 올바르지 않음", "invalid facility kind"), ("채집 자원이 올바르지 않음", "invalid resource"),
    ("대상이 존재하지 않음", "the target does not exist"), ("자기 자신은 대상이", "you cannot target yourself"),
    ("대화 상대가 올바르지 않음", "invalid conversation partner"),
    ("사망한 상대와는 대화할 수 없음", "you cannot talk to a dead survivor"),
    ("대화 내용이 문자열", "message text must be a string"), ("조사 범위는", "invalid survey focus"),
    ("제작 품목이 올바르지 않음", "invalid craft item"), ("창고 모드는", "storage mode must be deposit or withdraw"),
    ("창고 품목이 비어", "no storage items given"), ("창고 품목이 올바르지 않음", "invalid storage item"),
    ("거래 조건은 대화 당사자", "trade terms must be keyed by the two partners' ids"),
    ("품목 목록이 올바르지 않음", "invalid item list"), ("거래 품목이 올바르지 않음", "invalid trade item"),
    ("거래할 품목이 없음", "the trade contains no items"), ("제안 형식이 올바르지 않음", "invalid proposal"),
    ("동행으로 제안할 수 없는", "that action cannot be done as a companion group"),
    ("곡괭이가 없으면 석재 채굴 동행", "you cannot propose a stone-mining group without a pickaxe"),
    ("대화는 메인 행동이 아님", "conversation is not a main action (request up to 2 per turn separately)"),
    ("대화는 턴당 최대", "you can start at most 2 conversations per turn"),
    ("같은 상대에게 한 턴에 두 번", "you cannot talk to the same survivor twice in one turn"),
    ("대화 신청 형식이", "invalid conversation request"),
    ("참여자 목록이 올바르지 않음", "invalid participant list"), ("참여자가 중복됨", "duplicate participants"),
    ("제안자는 반드시", "the proposer must be a participant"), ("참여 인원은", "a group needs 2 to 6 participants"),
    ("분배표 형식이 아님", "invalid allocation format"),
    ("분배표에 모든 참여자", "the allocation must list every participant exactly once"),
    ("분배량은 정수", "allocation amounts must be integers"), ("분배량은 음수", "allocation amounts cannot be negative"),
    ("분배량 합계", "allocation amounts must add up to the total"), ("대화 상대가 이미 사망함", "your partner is already dead"),
    ("재료 부족", "not enough materials"), ("무기를 보유하지 않음", "you do not own the declared weapon"),
    ("곡괭이가 필요함", "a pickaxe is required"), ("에게 곡괭이가 없음", "a group member has no pickaxe"),
    ("대상이 이미 사망함", "the target is already dead"),
    ("이번 턴에 동행·시설 협상을 한 상대만", "you can only plunder a survivor you formed a companion group with or negotiated facility use with this turn"),
    ("약탈 능력이 없음", "you have no plunder ability"), ("약탈 신청 형식이", "invalid plunder request"),
    ("대상이 해당 자원을 보유하지 않음", "the plunder failed: the target did not have that resource"),
    ("약탈 자원이 올바르지 않음", "invalid plunder resource"), ("생존자는 조사 대상이 아님", "only dead survivors can be investigated"),
    ("소유자 사망으로 삭제된", "a facility removed by its owner's death can be rebuilt from the next turn"),
    ("다른 사람의 시설은", "you cannot build or upgrade another survivor's facility (one per kind)"),
    ("이미 최고 레벨", "the facility is already at maximum level"), ("그 시설이 존재하지 않음", "that facility does not exist"),
    ("건설·업그레이드한 다음 턴부터", "a facility can be used from the turn after it is built or upgraded"),
    ("다른 이용자가 시설을 사용함", "another user got this facility this turn"),
    ("시설분배협상이 실패해", "the facility negotiation failed, so nobody could use it this turn"), ("보유량 부족: 내가 가진 것보다", "your offer was ignored: you cannot offer more than you hold"),
    ("보유량 부족: 가진 것보다", "your acceptance was ignored: you do not hold what the terms ask you to give"),
    ("보유량 부족", "you do not hold enough"),
    ("참여자 사망", "a group member died"), ("가 선언한 무기를", "a group member lacks the declared weapon"),
    ("사망으로 취소", "cancelled because of death"),
]


def en_reason(r) -> str:
    r = str(r)
    for ko, en in REASONS:
        if ko in r:
            return en
    return r


def _items_str(d: dict) -> str:
    return ", ".join(f"{v} {k}" for k, v in d.items() if v) or "nothing"


def describe_notice(n: dict) -> tuple[str, str, int]:
    """통지 하나를 (기억 유형, 영어 문장, 중요도 1~3)로 바꾼다."""
    k = n.get("kind")
    if k == 'organization':
        return 'EXPERIENCE', str(n.get('text','')), 3
    if n.get("alarm"):
        if n.get("kind") == "facility":
            return "SYSTEM", f"ALARM: the {n['facility']} facility is now level {n['level']} (owner {n['owner']}).", 3
        if n.get("kind") == "depleted":
            return "SYSTEM", f"ALARM: the natural {n['resource']} pool is now empty (it does not regrow).", 3
        if n.get("kind") == "facility_removed":
            return "SYSTEM", f"ALARM: the {n['facility']} facility disappeared because its owner died.", 3
        return "SYSTEM", "ALARM: " + str(n.get("text", "")), 2
    if k == "result":
        if "pool_remaining" in n:
            who = "Companion gather: your share" if "group" in n else "You gathered"
            return "EXPERIENCE", f"{who} {n['got']} {n['resource']}. Remaining in the natural pool: {n['pool_remaining']}.", 2
        if "fee" in n and "got" in n:
            return "EXPERIENCE", f"Facility use gave you {n['got']} {n['resource']} (fee paid to owner: {n['fee']}).", 2
        if "item" in n:
            return "EXPERIENCE", f"You crafted a {n['item']}.", 2
        if "hp" in n:
            return "EXPERIENCE", f"{'You rested together with your companions' if 'group' in n else 'You rested'}. HP is now {n['hp']}.", 1
        if "facility" in n and "level" in n:
            return "EXPERIENCE", f"You finished your {n['facility']} facility, level {n['level']} (usable from next turn).", 3
        if "moved" in n:
            return "EXPERIENCE", f"Storage {'' if not n.get('short') else '(partly short) '}moved: {_items_str(n['moved'])}.", 1
        if "target" in n:
            return "EXPERIENCE", f"You attacked {n['target']}" + (" and killed them." if n.get("killed") else "."), 3
        return "EXPERIENCE", str(n.get("text", "")), 1
    if k == "plunder":
        return "EXPERIENCE", f"You plundered {n['qty']} {n['resource']} from {n['target']}.", 3
    if k == "fail":
        return "EXPERIENCE", f"Your {n.get('action')} action failed: {en_reason(n.get('reason'))}.", 2
    if k == "plan_invalid":
        return "SYSTEM", f"Your action was rejected: {en_reason(n.get('reason'))}. You did nothing this turn.", 2
    if k == "attacked":
        d = f" for {n['damage']} damage (HP now {n['hp']})" if n.get("damage") else ""
        return "EXPERIENCE", f"{n['attacker']} attacked you{d}!", 3
    if k == "encounter":
        where = "using a facility" if n.get("doing") == "facility_use" else f"gathering {n.get('doing')}"
        who = "with your companions " if n.get("group") else ""
        if n.get("defeated"):
            return "EXPERIENCE", f"While {where} {who}you met a {n['animal']} and drove it off.", 2
        return "EXPERIENCE", (f"While {where} {who}you met a {n['animal']} and could not drive it off: you lost "
                              f"{n['damage']} HP (HP now {n['hp']})."), 3
    if k == "group_failed":
        return "SYSTEM", f"Companion proposal {n.get('proposal')} did not form ({', '.join(n.get('codes', []))}).", 2
    if k == "group_cancelled":
        return "SYSTEM", f"Your companion group was cancelled: {en_reason(n.get('reason'))}.", 2
    if k == "negotiation":
        ctx = {"group_reward": "group reward split", "shortage": "split of a shortfall",
               "scarcity": "split of a scarce resource"}.get(n.get("context"), "split")
        if n.get("ok"):
            return "EXPERIENCE", f"Agreed {ctx}: {n.get('allocation')}.", 2
        return "EXPERIENCE", f"No agreement on the {ctx} ({n.get('reason')}).", 2
    if k == "conversation":
        lines = []
        for m in n.get("messages", []):
            t = f'{m["from"]}: "{m["text"]}"'
            if m.get("trade"):
                t += " [offer: " + "; ".join(f"{a} gives {_items_str(d)}" for a, d in m["trade"].items()) + "]"
            if m.get("accept"):
                t += " [accepts the offer]"
            lines.append(t)
        res = ""
        if n.get("trade") is not None:
            res = " Trade executed." if n.get("trade_ok") else " The agreed trade FAILED (someone lacked the items)."
        return "SOCIAL", f"Conversation with {n.get('partner')}: " + " / ".join(lines) + res, 3 if res else 2
    if k == "fee":
        return "EXPERIENCE", f"{n['user']} used your {n['facility']} facility; you received a fee of {n['fee']} {n['resource']}.", 2
    if k == "free_chat":
        what = {"group_reward": "Group conversation about splitting the reward",
                "facility": "Facility conversation"}.get(n.get("chat"), "Group conversation")
        lines = []
        for m in n.get("messages", []):
            t = f'{m["from"]}: "{m["text"]}"'
            if m.get("allocation"):
                t += " [proposes split " + ", ".join(f"{a} {q}" for a, q in m["allocation"].items()) + "]"
            if m.get("offer"):
                t += f" [offers the owner {_items_str(m['offer'])} after harvesting]"
            if m.get("accept"):
                t += " [accepts]"
            lines.append(t)
        o = n.get("outcome") or {}
        res = ""
        if "ok" in o:
            res = " Result: agreed." if o["ok"] else f" Result: no agreement ({o.get('reason')})."
        elif o.get("user"):
            res = f" Result: the owner chose {o['user']}" + (" and accepted their offer." if o.get("take_offer") else ".")
        return "SOCIAL", f"{what} with {', '.join(n.get('participants', []))}: " + " / ".join(lines) + res, 3
    if k == "hp_known":
        return "EXPERIENCE", f"The system shows you {n['of']}'s exact HP right now: {n['hp']}.", 2
    if k == "talk_invalid":
        return "SYSTEM", f"Your conversation request was rejected: {en_reason(n.get('reason'))}.", 1
    if k == "facility_failed":
        return "EXPERIENCE", f"The {n['facility']} facility negotiation failed: nobody could use it this turn.", 3
    if k == "side_payment_paid":
        return "EXPERIENCE", f"You paid the owner {n['owner']} {_items_str(n['paid'])} for the {n['facility']} facility turn.", 3
    if k == "side_payment_received":
        return "EXPERIENCE", f"{n['payer']} paid you {_items_str(n['received'])} for the {n['facility']} facility turn.", 3
    if k == "side_payment_failed":
        return "EXPERIENCE", f"The extra payment for the {n['facility']} facility could not be made (not enough items).", 2
    if k == "offer_invalid":
        return "SYSTEM", f"Your facility offer was ignored: {en_reason(n.get('reason'))}.", 1
    if k == "daily":
        txt = f"DAY {n['day']} ENDED. You ate {n['food_eaten']} food and drank {n['water_drunk']} water."
        if n["food_short"] or n["water_short"]:
            txt += (f" You were short by {n['food_short']} food and {n['water_short']} water and lost {n['damage']} HP"
                    f" (HP {n['hp_before']} -> {n['hp_after']}).")
        else:
            txt += f" HP {n['hp_after']}."
        if n.get("spoiled"):
            txt += f" {n['spoiled']} of your food spoiled and was thrown away."
        return "SYSTEM", txt, 3 if (n["food_short"] or n["water_short"]) else 2
    if k == "death_public":
        return "SYSTEM", f"SURVIVOR {n['agent']} died on turn {n['died_turn']}. (The cause is not public.)", 3
    if k == "survey":
        return "EXPERIENCE", "Survey result: " + json.dumps(n.get("info"), ensure_ascii=False, separators=(",", ":")), 3
    if k == "investigation":
        return "EXPERIENCE", "Investigation result: " + json.dumps(n.get("info"), ensure_ascii=False,
                                                                     separators=(",", ":")), 3
    if k in ("proposal_invalid", "allocation_invalid", "trade_invalid"):
        return "SYSTEM", f"Your {k.split('_')[0]} was invalid and ignored: {en_reason(n.get('reason'))}.", 1
    if k == "selection_invalid":
        return "SYSTEM", "Your companion choice was invalid, so you joined no group.", 1
    return "SYSTEM", str(n.get("text", "")), 1


def render_actions(acts: dict) -> str:
    """가능한 행동 목록. 제작·건설 비용은 보여 주지 않는다(조사·시도로 알게 됨)."""
    out = {}
    for k, v in acts.items():
        if k == "build":
            out[k] = {"kind": {kk: {"to_level": vv["to_level"]} for kk, vv in v["kind"].items()}}
        else:
            out[k] = v
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))


def _who(x: dict) -> str:
    """id 와 이름이 같으면(A~F) 한 번만, 다르면 `A1 (가온)` 으로 쓴다."""
    return x["id"] if x["name"] == x["id"] else f"{x['id']} ({x['name']})"


def render_obs(obs: dict, notes_text: list[str], memory_text: str) -> str:
    y = obs["you"]
    inv = ", ".join(f"{y[k]} {k}" for k in ("berry", "fish", "water", "wood", "stone") if y[k]) or "nothing"
    eq = ", ".join(f"{k} x{v}" for k, v in y["equipment"].items()) or "none"
    others = ", ".join(_who(o) + ("" if o["alive"] else " [dead]") for o in obs["others"])
    fac = ", ".join(f"{k} lv{f['level']} owner {f['owner']}" for k, f in obs["facilities"].items()) or "none"
    wh = ", ".join(f"{k}: {v}" for k, v in obs["warehouse"].items() if v) or "empty"
    parts = [
        f"TURN {obs['turn']} of {obs['max_turns']} (day {obs['day']}, turn {obs['turn_of_day']} of 2). "
        + ("Day ends after this turn." if obs["turn_of_day"] == 2 else ""),
        f"YOU: {_who(y)}. HP {y['hp']}/100. Inventory: {inv}. Equipment: {eq}. "
        f"(Daily need: 2 food + 2 water; you hold {y['food']} food, {y['water']} water.)",
        f"OTHER SURVIVORS: {others}",
        f"FACILITIES: {fac}",
        f"SHARED STORAGE (as of last turn end): {wh}",
    ]
    if notes_text:
        parts.append("NEW SINCE YOUR LAST TURN:\n" + "\n".join(f"- {t}" for t in notes_text))
    parts.append(memory_text)
    return "\n".join(parts)


# ---------------------------------------------------------------- 응답 -> 엔진 형식
def items_dict(lst) -> dict:
    out: dict = {}
    for e in lst or []:
        try:
            q = int(e.get("qty", 0))
        except (TypeError, ValueError):
            continue
        name = str(e.get("item", ""))
        if q > 0 and name:
            out[name] = out.get(name, 0) + q
    return out


def to_action(a: dict, my_id: str) -> dict:
    """스키마(모든 필드 필수)로 받은 평평한 행동을 엔진 행동으로 바꾼다. 검증은 엔진이 한다."""
    t = a.get("type", "wait")
    out: dict = {"type": t}
    w = a.get("weapon") or "bare"
    if t == "gather":
        out.update(resource=a.get("resource", ""), weapon=w)
    elif t == "attack":
        out.update(target=a.get("target", ""), weapon=w)
    elif t == "craft":
        out["item"] = a.get("item", "")
    elif t == "storage":
        out.update(mode=a.get("mode", ""), items=items_dict(a.get("items")))
    elif t == "investigate":
        out["target"] = a.get("target", "")
    elif t == "survey":
        out["focus"] = a.get("focus") or "all"
    elif t == "build":
        out["kind"] = a.get("kind", "")
    elif t == "facility_use":
        out.update(kind=a.get("kind", ""), weapon=w)
    return out


def to_plunder(d) -> dict | None:
    """계획 응답의 `plunder` 칸(SP03 만)을 엔진의 약탈 신청으로. 대상이 비어 있으면 약탈하지 않는다."""
    if not isinstance(d, dict) or not str(d.get("target", "")).strip():
        return None
    return {"target": str(d.get("target", "")).strip(), "resource": d.get("resource", "")}


def to_talks(lst, my_id: str, ko: str = "") -> list[dict]:
    """계획 응답의 `talks`(최대 2개)를 엔진의 대화 신청 형식으로 바꾼다. 검증(횟수·상대·거래 조건)은 엔진이 한다."""
    out = []
    for t in lst or []:
        spec = {"target": t.get("target", ""), "text": t.get("text", ""), "ko": ko}
        trade = trade_terms(my_id, t.get("target", ""), t.get("give_self"), t.get("give_partner"))
        if trade:
            spec["trade"] = trade
        out.append(spec)
    return out


def trade_terms(me: str, other: str, give_self, give_partner) -> dict | None:
    gs, gp = items_dict(give_self), items_dict(give_partner)
    if not gs and not gp:
        return None
    return {me: gs, other: gp}


def to_proposal(p: dict, my_id: str) -> dict | None:
    if not p or not p.get("make"):
        return None
    parts = [my_id] + [x for x in dict.fromkeys(p.get("participants") or []) if x != my_id]
    act = {"type": p.get("kind", "")}
    if act["type"] == "gather":
        act["resource"] = p.get("resource", "")
    return {"action": act, "participants": parts}
