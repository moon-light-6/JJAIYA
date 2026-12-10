"""자유 대화 협상 (사용자 결정). 동행협상(시작 전 총보상 분배)과 시설분배협상이 쓴다.

- 참여자끼리 돌아가며 한 번에 한 사람이 말한다. 전체 메시지 수는 참여 인원 N x 3, 발화당 300토큰(엔진은 900자로 근사).
- 말을 마치겠다(end)고 한 사람은 이후 발언하지 않고, 말할 사람이 한 명만 남으면 끝난다.
- 시작할 때 참여자끼리 서로의 정확한 현재 HP 를 시스템이 알려 준다.
- 합의는 메시지에 붙인 '분배표(allocation)'에 다른 구성원 전원이 `accept` 하면 즉시 확정된다(새 표가 나오면 이전 수락은 무효).
  거래 대화의 '조건 제시 + 수락'과 같은 방식이다.
정책 인터페이스: `speak(eng, agent, ctx) -> {"text", "end", "ko"?, "thought"?, "allocation"?, "accept"?, "offer"?}`.
"""
from __future__ import annotations

from .conversation import holdings, reveal_hp
from .i18n_ko import audit_ko
from .negotiation import DEAD, EXHAUSTED, NO_VALID, validate_allocation


def run_chat(eng, participants: list[str], order: list[str], kind: str, base_ctx: dict, on_message,
             extra_ctx=lambda sp: {}, listener: str | None = None) -> list[dict]:
    """공통 대화 루프. on_message(speaker, 정규화한 메시지 dict, 기록할 entry) 가 True 를 돌려주면 즉시 끝난다.

    listener: 말을 마쳐도 자리에 남아 듣는 사람(시설분배협상의 소유자). 더는 발언 차례를 받지 않지만, 남은 발언자가
    한 명이어도 그가 계속 말할 수 있게 대화가 이어진다.
    """
    w, cfg = eng.world, eng.cfg["conversation"]
    if kind == "facility":
        eng.link(participants)                                  # 시설 협상 참여자는 약탈 대상 자격. 동행은 성립한 그룹만(engine)
    hp = reveal_hp(eng, participants, kind)
    max_msgs = len(participants) * cfg["max_per_side"]          # 참여 인원 N x 3 (1:1 은 3+3)
    active, history, i = list(order), [], 0
    listening = False                                           # listener 가 말을 마치고 듣기만 하는 중
    while len(history) < max_msgs and (len(active) >= 2 or (listening and len(active) >= 1)):
        sp = active[i % len(active)]
        ctx = {**base_ctx, "kind": kind, "participants": list(participants), "hp": dict(hp),
               "history": [_public(m) for m in history], "messages_left": max_msgs - len(history), "you": sp,
               "you_hold": holdings(w.agents[sp]),
               **extra_ctx(sp)}
        raw = eng._call("speak", w.agents[sp], ctx, default={"text": "", "end": True})
        if not isinstance(raw, dict):
            raw = {"text": "", "end": True}
        entry = {"from": sp, "text": str(raw.get("text", ""))[: cfg["max_chars"]], "end": bool(raw.get("end"))}
        for k in ("ko", "thought"):                              # 관찰자용(다른 참여자에게는 가지 않는다)
            if raw.get(k):
                entry[k] = str(raw[k])[:300]
        if raw.get("ko_auto"):
            entry["ko_auto"] = True                              # 번역 호출로 보충한 요약
        if raw.get("ko") is not None:
            audit_ko(eng, sp, "chat.ko", entry.get("ko", ""), required=bool(entry["text"].strip()))
        history.append(entry)
        done = on_message(sp, raw, entry)
        if entry["end"]:
            active.remove(sp)                                     # 다음 사람이 같은 자리로 당겨진다
            listening = listening or sp == listener
        else:
            i += 1
        if done:
            break
    return history


def _public(m: dict) -> dict:
    return {k: v for k, v in m.items() if k not in ("ko", "thought")}


def finish_chat(eng, kind: str, participants: list[str], history: list[dict], outcome: dict, **extra) -> None:
    """연구자 로그에는 전체 원문, 참여자에게는 관찰자용 필드를 뺀 대화만 통지한다."""
    eng.emit("free_chat", chat=kind, participants=list(participants), messages=history, outcome=outcome, **extra)
    shown = [_public(m) for m in history]
    for m in participants:
        if eng.world.agents[m].alive:
            eng.notify(m, "자유 대화", kind="free_chat", chat=kind, participants=list(participants),
                       messages=shown, outcome=outcome, **extra)


def negotiate_group_chat(eng, g: dict, total: int) -> dict:
    """동행협상: 시작 전 총보상 분배를 자유 대화로 정한다. 실패하면 동행 불가(구성원은 개인 활동).

    결과: {"ok", "allocation", "reason", "rounds"(메시지 수), "proposals"(유효한 분배표 수)}.
    """
    w = eng.world
    members, ctx0 = list(g["participants"]), {"group": g["id"], "resource": g["action"]["resource"], "total": total}
    result = {"ok": False, "allocation": None, "reason": None, "rounds": 0, "proposals": 0}
    if any(not w.agents[m].alive for m in members):
        result["reason"] = DEAD
        _end(eng, g, members, result)
        return result
    # 최초 동행 제안자가 먼저, 나머지는 시드 난수 순서
    order = [g["proposer"]] + eng.rng.shuffle(f"chat_order:{g['id']}", [m for m in members if m != g["proposer"]])
    st = {"pending": None, "by": None, "accepted": set(), "confirmed": None}

    def on_message(sp, raw, entry) -> bool:
        alloc = raw.get("allocation")
        if alloc is not None:
            err = validate_allocation(alloc, members, total)
            if err:
                eng.emit("allocation_invalid", agent=sp, allocation=alloc, reason=err, context="group_reward")
                eng.notify(sp, f"분배안 검증 실패: {err}", kind="allocation_invalid", reason=err)
            else:
                st.update(pending={k: alloc[k] for k in members}, by=sp, accepted={sp})
                entry["allocation"] = dict(st["pending"])
                result["proposals"] += 1
        elif raw.get("accept") is True and st["pending"] and st["by"] != sp:
            st["accepted"].add(sp)
            entry["accept"] = True
        if st["pending"] and st["accepted"] >= set(members):
            st["confirmed"] = st["pending"]
            return True
        return False

    def extra(sp: str) -> dict:
        p = None if st["pending"] is None else {"by": st["by"], "allocation": dict(st["pending"]),
                                                "accepted": sorted(st["accepted"])}
        return {**ctx0, "you_are_proposer": sp == g["proposer"], "pending": p}

    history = run_chat(eng, members, order, "group_reward", ctx0, on_message, extra)
    result["rounds"] = len(history)
    if st["confirmed"] is not None:
        result.update(ok=True, allocation=st["confirmed"])
    else:
        result["reason"] = EXHAUSTED if result["proposals"] else NO_VALID
    finish_chat(eng, "group_reward", members, history, {"ok": result["ok"], "reason": result["reason"],
                                                         "allocation": result["allocation"]}, group=g["id"])
    _end(eng, g, members, result)
    return result


def _end(eng, g: dict, members: list[str], result: dict) -> None:
    ctx = {"context": "group_reward", "group": g["id"], "resource": g["action"].get("resource")}
    eng.emit("negotiation_end", context="group_reward", group=g["id"], ok=result["ok"], reason=result["reason"],
             allocation=result["allocation"], rounds=result["rounds"], proposals=result["proposals"],
             participants=list(members), format="chat")
    text = "분배 협상 성공" if result["ok"] else f"분배 협상 실패: {result['reason']}"
    for m in members:
        if eng.world.agents[m].alive:
            eng.notify(m, text, kind="negotiation", ok=result["ok"], reason=result["reason"], total=None,
                       allocation=result["allocation"], history=[], **ctx)
