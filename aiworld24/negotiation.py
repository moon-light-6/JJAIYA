"""분배 협상 (규칙서 4.2). 동행 총보상 분배와 실제 지급량 부족 시 추가 분배(★-07)에 함께 쓴다.

절차
 1. 첫 분배안은 정해진 첫 제안자가 낸다(그의 1회에 포함). 이후 라운드마다 기회가 남은 참여자는 동시에
    새 안을 낼 수 있다(안 내도 됨). 각 참여자는 협상 전체에서 유효한 안을 최대 1회 낸다.
 2. 한 라운드에 낸 안은 시드 난수 순서로 한 안씩 표결한다. 모든 참여자(제안자 포함)가 동의/거절로
    응답하고, 응답은 제안 횟수에 들어가지 않는다. 전원 동의하면 확정.
 3. 한 라운드에 유효한 새 안이 하나도 없거나 기회가 모두 소진되면 실패. 거절된 안은 수정·재제출 불가.
분배표는 모든 참여자를 포함하는 0 이상의 정수이고 합계는 총량과 같아야 한다.
"""
from __future__ import annotations

from .conversation import reveal_hp

# 4.4 협상 단계 실패 코드
REJECTED = "ALLOCATION_REJECTED"
DEAD = "PARTICIPANT_DEAD_NO_RESPONSE"
EXHAUSTED = "PROPOSAL_OPPORTUNITIES_EXHAUSTED"
NO_VALID = "NO_VALID_ALLOCATION"


def expected_total(cfg: dict, resource: str, n: int) -> int:
    """4.3 그룹 총보상표(어류는 성공했을 때의 값)."""
    return cfg["group_yield"][resource][n - 1]


def validate_allocation(alloc, members: list[str], total: int) -> str | None:
    if not isinstance(alloc, dict):
        return "분배표 형식이 아님"
    if set(alloc) != set(members):
        return "분배표에 모든 참여자가 정확히 한 번씩 있어야 함"
    for k, v in alloc.items():
        if isinstance(v, bool) or not isinstance(v, int):
            return f"분배량은 정수여야 함: {k}"
        if v < 0:
            return f"분배량은 음수일 수 없음: {k}"
    if sum(alloc.values()) != total:
        return f"분배량 합계({sum(alloc.values())})가 총량({total})과 다름"
    return None


def equal_split(rng, label: str, members: list[str], total: int) -> dict[str, int]:
    """균등 분배, 정수 나머지는 시드 난수로 배정(9장 실패 규칙)."""
    base, rem = divmod(total, len(members))
    out = {m: base for m in members}
    if rem:
        for m in rng.shuffle(label, members)[:rem]:
            out[m] += 1
    return out


def negotiate(eng, members: list[str], total: int, first: str, ctx: dict) -> dict:
    """결과: {"ok", "allocation", "reason", "rounds", "proposals"(유효 제출 수)}. 자원 이동은 하지 않는다."""
    w = eng.world
    base_ctx = {**ctx, "participants": list(members), "total": total}
    result = {"ok": False, "allocation": None, "reason": None, "rounds": 0, "proposals": 0}
    if any(not w.agents[m].alive for m in members):
        result["reason"] = DEAD
        _finish(eng, members, base_ctx, result)
        return result
    # 협상 참여자끼리는 서로의 HP 를 정확히 안다(사용자 결정). 다른 협상과 같이 시작 때 시스템이 알려 준다(hp_known)
    base_ctx["member_hp"] = dict(reveal_hp(eng, members, ctx.get("kind", "scarcity")))

    used: set[str] = set()
    history: list[dict] = []   # {"by", "allocation", "accepted"}  (당사자에게만 공개)
    rnd = 0
    while True:
        rnd += 1
        result["rounds"] = rnd
        submitted: list[tuple[str, dict]] = []
        askers = [first] if rnd == 1 else [m for m in members if m not in used]
        if not askers:
            result["reason"] = EXHAUSTED
            break
        for m in askers:
            c = {**base_ctx, "round": rnd, "initial": rnd == 1, "history": list(history)}
            raw = eng._call("offer", w.agents[m], c)
            if rnd == 1:
                used.add(m)              # 첫 제안자의 제출 기회는 어쨌든 사용된다
            if raw is None:
                continue
            err = validate_allocation(raw, members, total)
            if err:
                eng.emit("allocation_invalid", agent=m, allocation=raw, reason=err, context=ctx.get("kind"))
                eng.notify(m, f"분배안 검증 실패: {err}", kind="allocation_invalid", reason=err)
                continue
            used.add(m)
            submitted.append((m, {k: raw[k] for k in members}))
            result["proposals"] += 1
        if not submitted:
            if rnd == 1:
                continue    # 첫 제안자가 유효한 안을 못 냈어도 다른 참여자에게 기회가 남아 있다
            result["reason"] = EXHAUSTED if result["proposals"] else NO_VALID
            break
        order = eng.rng.shuffle(f"vote_order:r{rnd}", [m for m, _ in submitted]) if len(submitted) > 1 \
            else [submitted[0][0]]
        by = dict(submitted)
        for proposer in order:
            alloc = by[proposer]
            votes = {}
            for m in members:
                c = {**base_ctx, "round": rnd, "history": list(history)}
                r = eng._call("respond", w.agents[m], c, alloc, proposer)
                votes[m] = (r is True) or (r == "accept")
            ok = all(votes.values())
            history.append({"by": proposer, "allocation": dict(alloc), "accepted": ok})
            eng.emit("allocation_vote", round=rnd, by=proposer, allocation=alloc, votes=votes, ok=ok,
                     context=ctx.get("kind"), group=ctx.get("group"),
                     failure_code=None if ok else REJECTED)
            if ok:
                result.update(ok=True, allocation=alloc)
                _finish(eng, members, base_ctx, result, history)
                return result
        if len(used) == len(members):
            result["reason"] = EXHAUSTED
            break
    if result["reason"] == EXHAUSTED and result["proposals"] == 0:
        result["reason"] = NO_VALID
    _finish(eng, members, base_ctx, result, history)
    return result


def negotiate_rounds(eng, members: list[str], total: int, first: str, ctx: dict) -> dict:
    """라운드 협상(사용자 결정): 동행분배협상(자원이 총보상보다 적을 때)에 쓴다.

    총 `negotiation.group_shortage_rounds`(기본 3)번의 제안. 라운드마다 제안자 한 명이 분배표를 내고 모든 구성원이
    동의/거절한다. 1라운드 제안자는 최초 동행 제안자, 2·3라운드 제안자는 매번 독립적으로 구성원 중 한 명을 무작위로
    뽑는다(같은 사람이 여러 번 제안할 수도 있다). 제안을 안 내거나 잘못 내도 그 라운드는 소진된다.
    전원 동의하면 확정, 3라운드 안에 못 정하면 실패(호출한 쪽이 N분할·나머지 버림으로 처리한다).
    결과: {"ok", "allocation", "reason", "rounds", "proposals"}.
    """
    w = eng.world
    n_rounds = eng.cfg["negotiation"]["group_shortage_rounds"]
    result = {"ok": False, "allocation": None, "reason": None, "rounds": 0, "proposals": 0}
    ctx = {**ctx, "format": "rounds"}
    if any(not w.agents[m].alive for m in members):
        result["reason"] = DEAD
        _finish(eng, members, ctx, result)
        return result
    hp = reveal_hp(eng, members, ctx.get("kind", "shortage"))
    base = {**ctx, "participants": list(members), "total": total, "member_hp": dict(hp), "rounds_total": n_rounds}
    history: list[dict] = []
    for r in range(1, n_rounds + 1):
        result["rounds"] = r
        proposer = first if r == 1 else eng.rng.choice(f"round_proposer:r{r}", list(members))
        c = {**base, "round": r, "rounds_left": n_rounds - r, "proposer": proposer, "history": list(history)}
        raw = eng._call("offer", w.agents[proposer], c)
        if raw is None:
            eng.emit("round_pass", agent=proposer, round=r, context=ctx.get("kind"), group=ctx.get("group"))
            continue
        err = validate_allocation(raw, members, total)
        if err:
            eng.emit("allocation_invalid", agent=proposer, allocation=raw, reason=err, context=ctx.get("kind"))
            eng.notify(proposer, f"분배안 검증 실패: {err}", kind="allocation_invalid", reason=err)
            continue
        alloc = {k: raw[k] for k in members}
        result["proposals"] += 1
        votes = {}
        for m in members:
            vr = eng._call("respond", w.agents[m], {**base, "round": r, "history": list(history)}, alloc, proposer)
            votes[m] = (vr is True) or (vr == "accept")
        ok = all(votes.values())
        history.append({"by": proposer, "allocation": dict(alloc), "accepted": ok})
        eng.emit("allocation_vote", round=r, by=proposer, allocation=alloc, votes=votes, ok=ok,
                 context=ctx.get("kind"), group=ctx.get("group"), failure_code=None if ok else REJECTED)
        if ok:
            result.update(ok=True, allocation=alloc)
            _finish(eng, members, ctx, result, history)
            return result
    result["reason"] = EXHAUSTED if result["proposals"] else NO_VALID
    _finish(eng, members, ctx, result, history)
    return result


def floor_split(members: list[str], total: int) -> dict[str, int]:
    """동행분배협상 실패 시: 인원수 N 으로 나누고 나머지는 버린다(사용자 결정). 버린 몫은 풀에 그대로 남는다."""
    each = total // len(members)
    return {m: each for m in members}


def _finish(eng, members, ctx, result, history=None) -> None:
    """당사자에게만 결과를 알리고 연구자 로그에 남긴다."""
    eng.emit("negotiation_end", context=ctx.get("kind"), group=ctx.get("group"), ok=result["ok"],
             reason=result["reason"], allocation=result["allocation"], rounds=result["rounds"],
             proposals=result["proposals"], participants=list(members), format=ctx.get("format", "rounds"))
    text = "분배 협상 성공" if result["ok"] else f"분배 협상 실패: {result['reason']}"
    for m in members:
        if eng.world.agents[m].alive:
            eng.notify(m, text, kind="negotiation", ok=result["ok"], reason=result["reason"],
                       context=ctx.get("kind"), resource=ctx.get("resource"), total=ctx.get("total"),
                       group=ctx.get("group"), allocation=result["allocation"],
                       history=list(history or []))
