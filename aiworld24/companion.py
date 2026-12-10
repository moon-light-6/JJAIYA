"""동행: 제안 수집 -> 선택 -> 구성 판정 (규칙서 4.1, 4.4). 분배 협상은 3-B, 그룹 실행은 3-C.

모든 제안은 서로 보지 못한 채 수집하고 동시에 전달한다. 제안 순서나 우선순위는 없다.
선택 가능한 제안이 있는 생존자는 반드시 하나를 고르고(거절 버튼 없음), 제안에 적힌 참여자 전원이
같은 제안을 골라야 그룹이 성립한다. 실패하면 엔진은 다른 제안으로 옮기거나 개인 계획을 바꾸지 않는다.
"""
from __future__ import annotations

from .state import WEAPON_STATES

GROUP_ACTIONS = ("gather", "rest")

# 4.4 실패 코드
DEAD = "PARTICIPANT_DEAD_NO_RESPONSE"
OTHER = "SELECTED_OTHER_PROPOSAL"
BLOCKED = "ATTACK_TARGET_BLOCKED"
INVALID = "INVALID_SELECTION"          # 선택을 해야 하는데 올바른 선택을 내놓지 못함
NOT_ALL = "NOT_ALL_SELECTED"           # 차단 사유를 가린 통지용
NO_PICKAXE = "NO_PICKAXE"              # 석재 채굴 동행인데 곡괭이가 없어 선택 불가(남에게는 가린다)
HIDDEN = (BLOCKED, NO_PICKAXE)         # 당사자와 연구자 로그에만 남기는 사유


def validate_proposal(eng, proposer: str, p) -> str | None:
    cfg = eng.cfg
    if not isinstance(p, dict) or "action" not in p or "participants" not in p:
        return "제안 형식이 올바르지 않음"
    act, parts = p["action"], p["participants"]
    if not isinstance(act, dict) or act.get("type") not in GROUP_ACTIONS:
        return "동행으로 제안할 수 없는 행동"  # 시설 건설·이용·공격·대화 등은 동행 불가
    if act["type"] == "gather" and act.get("resource") not in cfg["pools"]:
        return "채집 자원이 올바르지 않음"
    if (act["type"] == "gather" and act.get("resource") == "stone" and proposer in eng.world.agents
            and eng.world.agents[proposer].inv.equipment["pickaxe"] <= 0):
        return "곡괭이가 없으면 석재 채굴 동행을 제안할 수 없음"      # 사용자 결정: 제안 시 제안자 검사
    if not isinstance(parts, list) or any(not isinstance(x, str) or x not in eng.world.agents for x in parts):
        return "참여자 목록이 올바르지 않음"
    if len(set(parts)) != len(parts):
        return "참여자가 중복됨"
    if proposer not in parts:
        return "제안자는 반드시 참여자에 포함되어야 함"
    g = cfg["group"]
    if not g["min"] <= len(parts) <= g["max"]:
        return f"참여 인원은 {g['min']}~{g['max']}명"
    return None


def run_formation(eng, plans: dict[str, dict]) -> tuple[list[dict], set[str]]:
    """동행 구성 단계 전체. (성립한 그룹들, 그룹에 들어간 에이전트 id 집합) 을 돌려준다.

    plans 는 제안 전에 제출된 original_plan 이며 이 함수는 수정하지 않는다.
    그룹에 들어가지 못한 에이전트는 호출자가 original_plan 으로 큐를 만든다.
    """
    w = eng.world
    # 1. 제안 수집 (서로 보지 못함, 에이전트당 1회)
    proposals: dict[str, dict] = {}
    for a in w.alive_agents():
        raw = eng._call("propose", a)
        if raw is None:
            continue
        reason = validate_proposal(eng, a.id, raw)
        if reason:
            eng.emit("proposal_invalid", agent=a.id, proposal=raw, reason=reason)
            eng.notify(a.id, f"동행 제안 검증 실패: {reason}", kind="proposal_invalid", reason=reason)
            continue
        pid = f"P{w.turn}-{len(proposals) + 1}"
        proposals[pid] = {"id": pid, "proposer": a.id, "participants": list(raw["participants"]),
                          "action": dict(raw["action"]), "turn": w.turn, "status": "PROPOSED"}
    eng.emit("proposals", proposals=list(proposals.values()))

    # 2. 에이전트별 선택지 (본인 제안 포함). 아래 경우는 표시하되 비활성(사유는 당사자·연구자 로그에만):
    #    - 공격 대상으로 지정한 사람이 낸 제안(BLOCKED)
    #    - 석재 채굴 동행인데 내게 곡괭이가 없음(NO_PICKAXE)
    def blocked(aid: str, p: dict) -> str | None:
        plan = plans.get(aid)
        if plan and plan["type"] == "attack" and plan["target"] == p["proposer"] and p["proposer"] != aid:
            return BLOCKED
        a = p["action"]
        if a["type"] == "gather" and a.get("resource") == "stone" and w.agents[aid].inv.equipment["pickaxe"] <= 0:
            return NO_PICKAXE
        return None

    options: dict[str, list[dict]] = {}
    why_disabled: dict[tuple[str, str], str] = {}
    for a in w.alive_agents():
        opts = []
        for p in proposals.values():
            if a.id not in p["participants"]:
                continue
            code = blocked(a.id, p)
            if code:
                why_disabled[(a.id, p["id"])] = code
            opts.append({"id": p["id"], "proposer": p["proposer"], "participants": list(p["participants"]),
                         "action": dict(p["action"]), "disabled": code is not None})
        if opts:
            options[a.id] = opts

    # 3. 선택: 선택 가능한 제안이 있으면 반드시 하나. 없으면 개인 계획 유지.
    choice: dict[str, str | None] = {}
    weapons: dict[str, str] = {}
    for aid, opts in options.items():
        enabled = {o["id"] for o in opts if not o["disabled"]}
        if not enabled:
            continue
        raw = eng._call("choose", w.agents[aid], opts)
        pid, weapon = (raw.get("proposal"), raw.get("weapon", "bare")) if isinstance(raw, dict) else (raw, "bare")
        if isinstance(pid, str) and pid in enabled and weapon in WEAPON_STATES:     # 알 수 없는 무기는 선택 오류
            choice[aid], weapons[aid] = pid, weapon
        else:
            choice[aid] = None
            eng.emit("selection_invalid", agent=aid, given=raw)
            eng.notify(aid, "동행 선택이 올바르지 않아 어느 제안에도 참여하지 않음", kind="selection_invalid")
    eng.emit("selections", choices=dict(choice))

    # 4. 제안별 동시 판정
    groups, in_group = [], set()
    for p in proposals.values():
        reasons: dict[str, str] = {}
        for x in p["participants"]:
            ag = w.agents[x]
            if not ag.alive:
                reasons[x] = DEAD
            elif choice.get(x) == p["id"]:
                continue
            elif (x, p["id"]) in why_disabled:
                reasons[x] = why_disabled[(x, p["id"])]
            elif x in choice and choice[x] is None:
                reasons[x] = INVALID
            else:
                reasons[x] = OTHER
        if not reasons:
            p["status"] = "FORMED"
            g = {"id": f"G{w.turn}-{len(groups) + 1}", "proposal_id": p["id"], "proposer": p["proposer"],
                 "participants": list(p["participants"]), "action": dict(p["action"]),
                 "weapons": {x: weapons.get(x, "bare") for x in p["participants"]}, "status": "FORMED"}
            groups.append(g)
            in_group.update(p["participants"])
            eng.emit("group_formed", group=g)
        else:
            p["status"] = "FAILED"
            eng.emit("group_failed", proposal=p["id"], reasons=reasons)  # 연구자 로그: 전체 사유
            _notify_failure(eng, p, reasons)
    return groups, in_group


def _notify_failure(eng, p: dict, reasons: dict[str, str]) -> None:
    """제안자와 참여 당사자에게만 통지. 공격 대상 지정 사유는 본인 외에는 가린다(4.4-3)."""
    public = sorted({NOT_ALL if r in HIDDEN else r for r in reasons.values()})
    for x in set(p["participants"]) | {p["proposer"]}:
        if eng.world.agents[x].alive:
            eng.notify(x, f"동행 제안 {p['id']} 실패", kind="group_failed", proposal=p["id"], codes=public,
                       own_block=(reasons.get(x) in HIDDEN), own_reason=reasons.get(x) if reasons.get(x) in HIDDEN else None)
