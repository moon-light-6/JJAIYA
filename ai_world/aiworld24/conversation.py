"""일반 대화와 거래 (규칙서 10장).

- 대화는 발신자의 행동권을 1회 쓰고 큐 우선도 8(맨 앞)에서 실행한다. 수신자는 행동권을 쓰지 않는다.
- 발신 3회·응답 3회, 총 6개 메시지가 최대. 어느 쪽이든 중도 종료할 수 있다. 당사자만 내용을 안다.
- 거래는 독립 행동이 아니다. 메시지에 거래 조건을 실어 보내고, 상대가 그 조건에 동의(accept)한 채
  대화가 끝나면 실행한다. 조건이 바뀌면 이전 동의는 사라진다. 실행 직전에 양측 보유량을 재검증하고
  부족하면 전체를 취소한다(일부 이전 금지, 원자적). 무상 이전도 허용한다.
"""
from __future__ import annotations

from .i18n_ko import audit_ko
from .state import FOOD_KINDS, PLAIN_KINDS, WEAPONS

TRADABLE = set(FOOD_KINDS) | set(PLAIN_KINDS) | set(WEAPONS)


def held(inv, kind: str) -> int:
    return inv.equipment[kind] if kind in WEAPONS else inv.amount(kind)


def holdings(agent) -> dict:
    """에이전트가 지금 실제로 가진 거래 가능 품목 {품목: 수량}(0 은 뺀다). 같은 턴 앞선 거래가 반영된 값이다."""
    return {k: n for k in sorted(TRADABLE) if (n := held(agent.inv, k)) > 0}


OVER_OFFER = "보유량 부족: 내가 가진 것보다 많이 내걸 수 없음"
OVER_ACCEPT = "보유량 부족: 가진 것보다 많이 내줘야 하는 조건은 수락할 수 없음"


def normalize_terms(terms, ids: tuple[str, str]):
    """거래 조건 {주는사람id: {품목: 수량}} 을 검증해 두 당사자 모두 키가 있는 형태로 돌려준다.

    잘못되면 (None, 사유).
    """
    if not isinstance(terms, dict) or not terms or not set(terms) <= set(ids):
        return None, "거래 조건은 대화 당사자 id 를 키로 한 딕셔너리여야 함"
    out = {i: {} for i in ids}
    for who, items in terms.items():
        if not isinstance(items, dict):
            return None, "품목 목록이 올바르지 않음"
        for k, n in items.items():
            if k not in TRADABLE or isinstance(n, bool) or not isinstance(n, int) or n <= 0:
                return None, f"거래 품목이 올바르지 않음: {k}"
            out[who][k] = n
    if not any(out[i] for i in ids):
        return None, "거래할 품목이 없음"
    return out, None


def reveal_hp(eng, ids, context: str) -> dict:
    """대화·협상 참가자끼리 서로의 정확한 현재 HP 를 시스템이 알려 준다(사용자 결정, 규칙서 15장).

    시작 시점의 값이며 이후 변화는 알려 주지 않는다. 참가자 본인에게만 통지된다.
    """
    w = eng.world
    hp = {i: w.agents[i].hp for i in ids}
    for i in ids:
        if w.agents[i].alive:
            for j in ids:
                if j != i:
                    eng.notify(i, f"{j} 의 HP {hp[j]}", kind="hp_known", of=j, hp=hp[j], context=context)
    eng.emit("hp_known", participants=list(ids), hp=hp, context=context)
    return hp


def run_conversation(eng, a, act: dict) -> None:
    w, cfg = eng.world, eng.cfg["conversation"]
    b = w.agents[act["target"]]
    if not b.alive:
        return eng._fail(a, act, "대화 상대가 이미 사망함")
    ids = (a.id, b.id)
    hp = reveal_hp(eng, ids, "talk")
    history: list[dict] = []
    state = {"pending": None, "by": None, "agreed": None, "rejected": {}}

    def refuse(sp, reason: str, trade) -> None:
        """자기 쪽 보유량이 모자란 제안·수락은 그 자리에서 무시하고 본인에게만 알린다(상대 보유량은 검사하지 않는다)."""
        eng.emit("trade_invalid", agent=sp.id, reason=reason, trade=trade)
        eng.notify(sp.id, f"거래 조건 무시: {reason}", kind="trade_invalid", reason=reason)
        state["rejected"][sp.id] = reason

    def take(sp, msg) -> bool:
        """메시지 하나를 처리하고 대화를 끝내야 하면 True."""
        if not isinstance(msg, dict):
            msg = {"text": "", "end": True}
        text = str(msg.get("text", ""))[: cfg["max_chars"]]
        entry = {"from": sp.id, "text": text}
        if msg.get("trade") is not None:
            terms, err = normalize_terms(msg["trade"], ids)
            if err:
                refuse(sp, err, msg["trade"])
            elif not holds(sp, terms[sp.id]):
                refuse(sp, OVER_OFFER, msg["trade"])
            else:
                state.update(pending=terms, by=sp.id, agreed=None)   # 조건이 바뀌면 이전 동의는 무효
                entry["trade"] = terms
        if msg.get("accept") is True and state["pending"] and state["by"] != sp.id:
            if holds(sp, state["pending"][sp.id]):
                state["agreed"] = state["pending"]
                entry["accept"] = True
            else:                                                     # 내가 내줄 것이 모자란 조건은 수락할 수 없다
                refuse(sp, OVER_ACCEPT, state["pending"])
        entry["end"] = bool(msg.get("end"))
        for k in ("ko", "thought"):          # 관찰자용 한국어 요약·생각(상대에게는 가지 않는다)
            if msg.get(k):
                entry[k] = str(msg[k])[:300]
        if msg.get("ko_auto"):
            entry["ko_auto"] = True          # 요약이 비어 있어 짧은 번역 호출로 보충한 것
        if msg.get("ko") is not None:        # 한국어 요약을 쓰는 정책(LLM)만 점검한다(봇은 None). 문장은 그대로 두고 로그에만 남긴다
            audit_ko(eng, sp.id, "message.ko", entry.get("ko", ""), required=bool(text.strip()))
        history.append(entry)
        return entry["end"]

    ended = take(a, {"text": act.get("text", ""), "trade": act.get("trade"), "end": False, "ko": act.get("ko")})
    order = [b, a, b, a, b]   # 응답 3회와 발신 추가 2회 -> 발신 3·응답 3, 총 6개
    for sp in order:
        if ended:
            break
        ctx = {"partner": (b if sp is a else a).id, "history": list(history),
               "pending_trade": state["pending"], "pending_by": state["by"],
               "you_are_sender": sp is a, "turn": w.turn, "hp": dict(hp),
               "you_hold": holdings(sp), "rejected": state["rejected"].pop(sp.id, None)}
        ended = take(sp, eng._call("reply", sp, ctx, default={"text": "", "end": True}))

    result = None
    if state["agreed"]:
        result = execute_trade(eng, a, b, state["agreed"])
    eng.emit("conversation", sender=a.id, receiver=b.id, messages=history,
             trade=state["agreed"], trade_ok=result)
    shown = [{k: v for k, v in m.items() if k not in ("ko", "thought")} for m in history]   # 관찰자용 필드 제외
    for who in (a, b):  # 당사자에게만 공개
        eng.notify(who.id, "대화", kind="conversation", partner=(b if who is a else a).id, messages=shown,
                   trade=state["agreed"], trade_ok=result)


def execute_trade(eng, a, b, terms: dict) -> bool:
    """양측 보유량을 재검증하고 전부 옮기거나 전부 취소한다. 식량은 획득 시점(만료일)을 유지한다."""
    for who in (a, b):
        for k, n in terms[who.id].items():
            if held(who.inv, k) < n:
                eng.emit("trade_failed", agents=[a.id, b.id], reason=f"{who.id} 의 {k} 보유량 부족")
                return False
    for giver, taker in ((a, b), (b, a)):
        transfer(giver, taker, terms[giver.id])
    eng.emit("trade", agents=[a.id, b.id], terms=terms)
    return True


def normalize_items(items):
    """{품목: 수량} 검증. 시설 우선권 양도 입찰처럼 한쪽만 주는 대가에 쓴다. 잘못되면 (None, 사유)."""
    if not isinstance(items, dict) or not items:
        return None, "품목 목록이 올바르지 않음"
    out = {}
    for k, n in items.items():
        if k not in TRADABLE or isinstance(n, bool) or not isinstance(n, int) or n <= 0:
            return None, f"거래 품목이 올바르지 않음: {k}"
        out[k] = n
    return out, None


def holds(agent, items: dict) -> bool:
    return all(held(agent.inv, k) >= n for k, n in items.items())


def transfer(giver, taker, items: dict) -> None:
    """보유량 검증이 끝난 품목을 옮긴다. 식량은 획득 시점(만료일)을 유지한다."""
    for k, n in items.items():
        if k in WEAPONS:
            giver.inv.equipment[k] -= n
            taker.inv.equipment[k] += n
        elif k in FOOD_KINDS:
            taker.inv.add_lots(giver.inv.remove(k, n))
        else:
            giver.inv.remove(k, n)
            taker.inv.add(k, n)
