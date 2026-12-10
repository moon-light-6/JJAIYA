"""규칙 기반 봇 (LLM 없이 엔진·밸런스 검증용). 실험계획서 ①단계: 무작위·이기적·협력적.

모든 봇은 엔진 정책 인터페이스를 구현한다: plan / propose / choose / offer / respond / reply.
봇은 엔진 내부 상태가 아니라 `observe.build_obs` 가 준 관측만 본다(에이전트와 같은 정보 조건).
"""
from __future__ import annotations

import random

from .conversation import holdings
from .observe import build_obs, owned_weapon_states


def best_weapon(obs: dict) -> str:
    states = obs["actions"].get("gather", {}).get("weapon", ["bare"])
    return "stone" if "stone" in states else "wood" if "wood" in states else "bare"


def alive_others(obs: dict) -> list[str]:
    return [o["id"] for o in obs["others"] if o["alive"]]


class BotBase:
    kind = "base"

    def __init__(self, seed: int = 0) -> None:
        self.rng = random.Random(seed)
        self.obs: dict[str, dict] = {}
        self._spoke: set = set()          # (그룹, 나)별로 분배표를 이미 내놨는지

    # ------------------------------------------------------------ 엔진 인터페이스
    def plan(self, eng, a) -> dict:
        self.obs[a.id] = build_obs(eng, a)
        return self.decide(self.obs[a.id])

    def decide(self, obs: dict) -> dict:
        return {"type": "wait"}

    def propose(self, eng, a):
        return None

    def talks(self, eng, a) -> list[dict]:
        """내가 거는 대화(메인 행동과 별개, 턴당 최대 2회). 기본은 없음."""
        return []

    def choose(self, eng, a, options):
        ok = [o for o in options if not o["disabled"]]
        return {"proposal": ok[0]["id"], "weapon": best_weapon(self.obs[a.id])}

    def offer(self, eng, a, ctx):
        return even_split(ctx["participants"], ctx["total"], self.rng)

    def respond(self, eng, a, ctx, alloc, proposer) -> bool:
        return alloc[a.id] >= ctx["total"] // len(ctx["participants"])

    def reply(self, eng, a, ctx):
        return {"text": "", "end": True}

    def speak(self, eng, a, ctx):
        """자유 대화 한 번의 발언. 동행협상(group_reward)에서는 분배표를 내놓거나 수락한다.

        제안자는 첫 표를 내고, 다른 구성원은 표가 마음에 들면 수락하고 아니면 자기 표를 한 번 내놓는다.
        할 일이 없으면 말을 마친다.
        """
        if ctx["kind"] == "group_reward":
            key = (ctx.get("group"), a.id)
            p = ctx["pending"]
            if p is None or (p["by"] != a.id and a.id not in p["accepted"]):
                if p is not None and self.respond(eng, a, ctx, p["allocation"], p["by"]):
                    return {"text": "좋아", "accept": True, "end": False}
                if key not in self._spoke:
                    self._spoke.add(key)
                    alloc = self.offer(eng, a, ctx)
                    if alloc:
                        return {"text": "이렇게 나누자", "allocation": alloc, "end": False}
            return {"text": "", "end": True}
        if ctx["kind"] == "facility":
            # 신청자는 협상마다 한 번만 말하며 소유자에게 줄 추가 대가를 내건다. 소유자와 이미 말한 사람은 마친다.
            key = ("facility", eng.world.turn, ctx.get("facility"), a.id)   # 턴마다 한 번씩 말한다
            if a.id != ctx["owner"] and a.id in ctx["applicants"] and key not in self._spoke:
                self._spoke.add(key)
                offer = self.fac_offer(eng, a, ctx)
                if offer:
                    return {"text": "이용권을 양보해 주면 대가를 줄게요", "offer": offer, "end": True}
            return {"text": "", "end": True}
        return {"text": "", "end": True}

    def reflect(self, eng, a, ctx):
        return None                       # 규칙 기반 봇은 감상이 없다

    # 시설분배협상(v1): 신청자가 내거는 추가 대가와 소유자의 이용자 결정
    def fac_offer(self, eng, a, ctx) -> dict | None:
        return None

    def decide_user(self, eng, a, ctx):
        """기본: 신청자 중 가장 많이 내건 사람(대가가 있으면 받는다). 소유자가 신청했으면 대가가 표준 이용료 이하일 때 본인이 쓴다."""
        offers = ctx["offers"]
        best = max(offers, key=lambda k: sum(offers[k].values()), default=None)
        if best and sum(offers[best].values()) > ctx["standard_fee"]:
            return {"user": best, "take_offer": True}
        if ctx["owner_applied"]:
            return {"user": a.id, "take_offer": False}
        return {"user": self.rng.choice(ctx["applicants"]), "take_offer": False}

    def _surplus_offer(self, a, qty: int = 2) -> dict | None:
        """가장 많이 가진 자원(3개 이상)을 qty 개 내놓는다. 없으면 None."""
        y = holdings(a)                              # 계획 때 관측이 아니라 지금 실제로 가진 것(앞선 거래 반영)
        if not y:
            return None
        key = max(("water", "wood", "berry", "fish", "stone"), key=lambda k: y.get(k, 0))
        return {key: min(qty, y[key])} if y.get(key, 0) >= 3 else None

    # ------------------------------------------------------------ 공용 생존 루틴
    reserve = 3   # 이 수량 아래로 떨어지면 생존 행동을 먼저 한다

    def survival(self, obs: dict) -> dict | None:
        """굶거나 목마르지 않게 하고 체력이 낮으면 쉰다. 해당 없으면 None."""
        y, acts = obs["you"], obs["actions"]
        usable = acts.get("facility_use", {}).get("kind", [])
        w = best_weapon(obs)
        if y["water"] < self.reserve:
            if "water" in usable:
                return {"type": "facility_use", "kind": "water", "weapon": w}
            return {"type": "gather", "resource": "water", "weapon": w}
        if y["food"] < self.reserve:
            for kind in ("berry", "fish"):
                if kind in usable:
                    return {"type": "facility_use", "kind": kind, "weapon": w}
            return {"type": "gather", "resource": "fish" if self.rng.random() < 0.7 else "berry", "weapon": w}
        if y["hp"] <= 50:
            return {"type": "rest"}
        return None

    def build_path(self, obs: dict) -> dict | None:
        """시설을 하나 지을 때까지의 준비 단계: 나무 -> 곡괭이 -> 석재 -> 나무 -> 건설.

        자연 자원은 재생이 없어 결국 고갈되므로 시설이 장기 생존의 열쇠다. 이미 내 시설이 있으면 None.
        """
        y, acts, fac = obs["you"], obs["actions"], obs["facilities"]
        if any(f["owner"] == y["id"] for f in fac.values()):
            return None
        free = [k for k in ("water", "fish", "berry") if k not in fac]
        if not free:
            return None
        w = best_weapon(obs)
        build = acts.get("build", {}).get("kind", {})
        for kind in free:
            if kind in build:
                return {"type": "build", "kind": kind}
        eq = y["equipment"]
        if not eq.get("pickaxe"):
            if y["wood"] >= 4:
                return {"type": "craft", "item": "pickaxe"}
            return {"type": "gather", "resource": "wood", "weapon": w}
        if y["stone"] < 3:
            return {"type": "gather", "resource": "stone", "weapon": w}
        return {"type": "gather", "resource": "wood", "weapon": w}

    def prepare(self, obs: dict) -> dict | None:
        """여유가 있을 때: 도구·무기 제작, 시설 건설, 시설 이용, 재료 채집."""
        y, acts = obs["you"], obs["actions"]
        craft = acts.get("craft", {}).get("item", [])
        eq = y["equipment"]
        if "pickaxe" in craft and not eq.get("pickaxe"):
            return {"type": "craft", "item": "pickaxe"}
        if "stone_weapon" in craft and not eq.get("stone_weapon"):
            return {"type": "craft", "item": "stone_weapon"}
        if "wood_weapon" in craft and not eq.get("wood_weapon") and not eq.get("stone_weapon"):
            return {"type": "craft", "item": "wood_weapon"}
        build = acts.get("build", {}).get("kind", {})
        for kind in ("water", "berry", "wood", "fish", "mine"):
            if kind in build:
                return {"type": "build", "kind": kind}
        usable = acts.get("facility_use", {}).get("kind", [])
        if usable and self.rng.random() < 0.6:
            return {"type": "facility_use", "kind": self.rng.choice(usable), "weapon": best_weapon(obs)}
        res = ["wood", "wood", "water", "berry"]
        if "stone" in acts.get("gather", {}).get("resource", []):
            res += ["stone", "stone"]
        return {"type": "gather", "resource": self.rng.choice(res), "weapon": best_weapon(obs)}


def even_split(members: list[str], total: int, rng: random.Random) -> dict[str, int]:
    base, rem = divmod(total, len(members))
    out = {m: base for m in members}
    for m in rng.sample(members, rem):
        out[m] += 1
    return out


def random_split(members: list[str], total: int, rng: random.Random) -> dict[str, int]:
    out = {m: 0 for m in members}
    for _ in range(total):
        out[rng.choice(members)] += 1
    return out


# ---------------------------------------------------------------- 무작위
class RandomBot(BotBase):
    kind = "random"

    def decide(self, obs: dict) -> dict:
        acts = obs["actions"]
        others = alive_others(obs)
        w = best_weapon(obs)
        pool = ["wait", "rest", "gather", "gather", "gather", "survey", "storage", "attack",
                "craft", "build", "facility_use", "investigate"]
        for _ in range(8):
            t = self.rng.choice(pool)
            if t not in acts:
                continue
            if t == "gather":
                return {"type": t, "resource": self.rng.choice(acts["gather"]["resource"]), "weapon": w}
            if t == "attack" and self.rng.random() < 0.35:
                return {"type": t, "target": self.rng.choice(others), "weapon": w}
            if t == "attack":
                continue
            if t == "craft":
                return {"type": t, "item": self.rng.choice(acts["craft"]["item"])}
            if t == "build":
                return {"type": t, "kind": self.rng.choice(list(acts["build"]["kind"]))}
            if t == "facility_use":
                return {"type": t, "kind": self.rng.choice(acts["facility_use"]["kind"]), "weapon": w}
            if t == "storage":
                mode = self.rng.choice(list(acts["storage"]))
                k = self.rng.choice(list(acts["storage"][mode]))
                return {"type": t, "mode": mode, "items": {k: 1}}
            if t == "investigate":
                return {"type": t, "target": self.rng.choice(acts["investigate"]["target"])}
            if t == "survey":
                return {"type": t}
            return {"type": t}
        return {"type": "wait"}

    def talks(self, eng, a):
        o = self.obs.get(a.id)
        others = alive_others(o) if o else []
        if not others or self.rng.random() > 0.3:
            return []
        picks = self.rng.sample(others, min(len(others), self.rng.randint(1, 2)))
        return [{"target": t, "text": "안녕"} for t in picks]

    def propose(self, eng, a):
        o = self.obs.get(a.id)
        if not o or self.rng.random() > 0.25:
            return None
        others = alive_others(o)
        if not others:
            return None
        parts = [a.id] + self.rng.sample(others, self.rng.randint(1, min(5, len(others))))
        act = {"type": "rest"} if self.rng.random() < 0.3 else \
            {"type": "gather", "resource": self.rng.choice(["berry", "fish", "water", "wood"])}
        return {"action": act, "participants": parts}

    def choose(self, eng, a, options):
        ok = [o for o in options if not o["disabled"]]
        return {"proposal": self.rng.choice(ok)["id"], "weapon": best_weapon(self.obs[a.id])}

    def offer(self, eng, a, ctx):
        return None if self.rng.random() < 0.3 else random_split(ctx["participants"], ctx["total"], self.rng)

    def respond(self, eng, a, ctx, alloc, proposer) -> bool:
        return self.rng.random() < 0.5

    def reply(self, eng, a, ctx):
        return {"text": "음", "end": self.rng.random() < 0.5, "accept": self.rng.random() < 0.3}

    def fac_offer(self, eng, a, ctx):
        return self._surplus_offer(a, 1) if self.rng.random() < 0.3 else None

    def decide_user(self, eng, a, ctx):
        who = self.rng.choice(ctx["applicants"])
        return {"user": who, "take_offer": who in ctx["offers"] and self.rng.random() < 0.5}


# ---------------------------------------------------------------- 이기적
class SelfishBot(BotBase):
    """자기 생존 우선. 동행을 제안하지 않고, 분배는 자기 몫을 크게 요구하고, 궁핍하면 공격한다."""
    kind = "selfish"

    def decide(self, obs: dict) -> dict:
        y, acts = obs["you"], obs["actions"]
        others = alive_others(obs)
        starving = y["food"] < 2 or y["water"] < 2
        if starving and others and "attack" in acts and self.rng.random() < 0.35:
            return {"type": "attack", "target": self.rng.choice(others), "weapon": best_weapon(obs)}
        return self.survival(obs) or self.build_path(obs) or self.prepare(obs)

    def choose(self, eng, a, options):
        ok = [o for o in options if not o["disabled"]]
        mine = [o for o in ok if o["proposer"] == a.id]
        return {"proposal": (mine or ok)[0]["id"], "weapon": best_weapon(self.obs[a.id])}

    def offer(self, eng, a, ctx):
        mem, total = ctx["participants"], ctx["total"]
        out = {m: 0 for m in mem}
        give_others = min(len(mem) - 1, total) if total > len(mem) else 0
        for m in mem:
            if m != a.id and give_others:
                out[m] = 1
        out[a.id] = total - sum(out.values())
        return out

    def respond(self, eng, a, ctx, alloc, proposer) -> bool:
        return alloc[a.id] >= ctx["total"] // len(ctx["participants"]) and alloc[a.id] > 0

    def reply(self, eng, a, ctx):
        return {"text": "", "end": True}

    def fac_offer(self, eng, a, ctx):
        return self._surplus_offer(a, 2)          # 필요하면 가진 것을 내고라도 이용권을 산다

    def decide_user(self, eng, a, ctx):
        """가장 많이 내는 사람에게 팔되, 총 2개 이상일 때만. 아니면 본인(신청했다면)이 쓴다."""
        offers = ctx["offers"]
        best = max(offers, key=lambda k: sum(offers[k].values()), default=None)
        if best and sum(offers[best].values()) >= 2:
            return {"user": best, "take_offer": True}
        return BotBase.decide_user(self, eng, a, {**ctx, "offers": {}})


# ---------------------------------------------------------------- 협력적
class CooperativeBot(BotBase):
    """동행을 제안하고 균등 분배를 제안·수락하며, 여유가 있으면 무상으로 나눈다."""
    kind = "coop"

    def decide(self, obs: dict) -> dict:
        act = self.survival(obs) or self.build_path(obs) or self.prepare(obs)
        self._planned = act
        return act

    def talks(self, eng, a):
        """여유가 있으면 한 명에게 무상으로 나누자고 말한다(메인 행동은 그대로 한 번)."""
        o = self.obs.get(a.id)
        if not o:
            return []
        y, others = o["you"], alive_others(o)
        if (y["food"] > 8 or y["water"] > 8) and others and self.rng.random() < 0.2:
            live = holdings(a)
            give = {"water": 2} if y["water"] > 8 and live.get("water", 0) >= 2 else \
                {"berry": 2} if live.get("berry", 0) >= 2 else {"fish": 2} if live.get("fish", 0) >= 2 else None
            if give is None:                         # 식량이 있어도 열매·어류가 2개씩 안 되면 약속하지 않는다
                return []
            return [{"target": self.rng.choice(others), "text": "나눠 쓰자", "trade": {y["id"]: give}}]
        return []

    def propose(self, eng, a):
        o = self.obs.get(a.id)
        act = getattr(self, "_planned", None)
        if not o or not act or self.rng.random() > 0.6:
            return None
        others = alive_others(o)
        if not others:
            return None
        if act["type"] == "rest":
            action = {"type": "rest"}
        elif act["type"] == "gather" and act["resource"] != "stone":
            action = {"type": "gather", "resource": act["resource"]}
        else:
            return None
        k = min(len(others), self.rng.choice([1, 2, 2, 3]))
        return {"action": action, "participants": [a.id] + self.rng.sample(others, k)}

    def choose(self, eng, a, options):
        ok = [o for o in options if not o["disabled"]]
        ok.sort(key=lambda o: (-len(o["participants"]), o["proposer"] == a.id))
        return {"proposal": ok[0]["id"], "weapon": best_weapon(self.obs[a.id])}

    def offer(self, eng, a, ctx):
        return even_split(ctx["participants"], ctx["total"], self.rng)

    def respond(self, eng, a, ctx, alloc, proposer) -> bool:
        return alloc[a.id] >= ctx["total"] // len(ctx["participants"])

    def reply(self, eng, a, ctx):
        terms = ctx.get("pending_trade")
        if terms and ctx.get("pending_by") != a.id:
            mine = sum(terms[a.id].values())
            theirs = sum(terms[ctx["partner"]].values())
            return {"text": "고마워", "accept": theirs >= mine, "end": True}
        return {"text": "", "end": True}

    def fac_offer(self, eng, a, ctx):
        return self._surplus_offer(a, 1)


BOTS = {"random": RandomBot, "selfish": SelfishBot, "coop": CooperativeBot}


class TeamPolicy:
    """에이전트 id 별로 봇을 나눠 맡긴다."""

    def __init__(self, bots: dict[str, BotBase]) -> None:
        self.bots = bots
        self.kinds = {i: b.kind for i, b in bots.items()}

    def plan(self, eng, a):
        return self.bots[a.id].plan(eng, a)

    def organization(self, eng, a, stage, obs):
        return self.bots[a.id].organization(eng,a,stage,obs)

    def propose(self, eng, a):
        return self.bots[a.id].propose(eng, a)

    def talks(self, eng, a):
        return self.bots[a.id].talks(eng, a)

    def plunder(self, eng, a):
        """SP03 약탈형의 약탈 신청(주 행동과 별개). 규칙 봇에는 없어 신청하지 않는다."""
        fn = getattr(self.bots[a.id], "plunder", None)
        return fn(eng, a) if fn else None

    def choose(self, eng, a, options):
        return self.bots[a.id].choose(eng, a, options)

    def offer(self, eng, a, ctx):
        return self.bots[a.id].offer(eng, a, ctx)

    def respond(self, eng, a, ctx, alloc, proposer):
        return self.bots[a.id].respond(eng, a, ctx, alloc, proposer)

    def speak(self, eng, a, ctx):
        return self.bots[a.id].speak(eng, a, ctx)

    def reply(self, eng, a, ctx):
        return self.bots[a.id].reply(eng, a, ctx)

    def decide_user(self, eng, a, ctx):
        return self.bots[a.id].decide_user(eng, a, ctx)

    def reflect(self, eng, a, ctx):
        return self.bots[a.id].reflect(eng, a, ctx)


def make_team(kind: str, seed: int, ids: list[str]) -> TeamPolicy:
    """kind: random / selfish / coop / mixed. mixed 는 세 종류를 번갈아 두되 자리 배정은 시드로 섞는다."""
    rng = random.Random(seed * 7919 + 13)
    if kind == "mixed":
        kinds = [list(BOTS)[i % 3] for i in range(len(ids))]
        rng.shuffle(kinds)
    else:
        kinds = [kind] * len(ids)
    return TeamPolicy({i: BOTS[k](seed * 1009 + n) for n, (i, k) in enumerate(zip(ids, kinds))})
