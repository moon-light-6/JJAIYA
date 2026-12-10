"""상태: 식량 로트가 있는 인벤토리, 자연 자원 풀, 에이전트, 월드.

식량(열매·어류)은 획득 시점별 로트로 관리한다. 부패 만료일은 로트마다 가지며,
거래·창고 이동 시에도 유지된다(10.2). 공동 창고에서는 만료일이 멈춘다(7.3): 입고 때 남은 턴만
기억해 두고, 출고 때 현재 턴에 더해 새 만료일로 되살린다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

FOOD_KINDS = ("berry", "fish")
PLAIN_KINDS = ("water", "wood", "stone")
ALL_KINDS = FOOD_KINDS + PLAIN_KINDS
WEAPONS = ("wood_weapon", "stone_weapon", "pickaxe")
WEAPON_STATES = ("bare", "wood", "stone")          # 행동에 선언하는 무기 상태


@dataclass
class Lot:
    kind: str
    qty: int
    expires: int | None  # 이 턴 번호에 도달하면 폐기. None 이면 부패하지 않음(또는 창고 보관 중)
    remaining: int | None = None  # 창고 보관 중일 때 남은 턴 수(만료일 정지용)


class Inventory:
    def __init__(self) -> None:
        self.plain: dict[str, int] = {k: 0 for k in PLAIN_KINDS}
        self.lots: list[Lot] = []
        self.equipment: dict[str, int] = {w: 0 for w in WEAPONS}

    # ---- 조회
    def food_total(self) -> int:
        return sum(l.qty for l in self.lots)

    def amount(self, kind: str) -> int:
        if kind in FOOD_KINDS:
            return sum(l.qty for l in self.lots if l.kind == kind)
        return self.plain[kind]

    def snapshot(self) -> dict:
        d = {k: self.amount(k) for k in ALL_KINDS}
        d["food"] = self.food_total()
        d["equipment"] = {k: v for k, v in self.equipment.items() if v}
        return d

    # ---- 변경 (음수가 되지 않도록 항상 검증, 21장)
    def add(self, kind: str, qty: int, expires: int | None = None) -> None:
        if qty < 0:
            raise ValueError("음수 수량")
        if qty == 0:
            return
        if kind in FOOD_KINDS:
            self.lots.append(Lot(kind, qty, expires))
        else:
            self.plain[kind] += qty

    def add_lots(self, lots: list[Lot]) -> None:
        """획득 시점 정보를 유지한 채 식량 로트를 넣는다(거래·이전용)."""
        for l in lots:
            if l.qty > 0:
                self.lots.append(Lot(l.kind, l.qty, l.expires, l.remaining))

    def remove(self, kind: str, qty: int) -> list[Lot]:
        """수량만큼 제거한다. 식량은 만료일이 이른 로트부터 빼고 뺀 로트를 돌려준다."""
        if qty < 0:
            raise ValueError("음수 수량")
        if self.amount(kind) < qty:
            raise ValueError(f"{kind} 부족: 보유 {self.amount(kind)} < {qty}")
        if kind not in FOOD_KINDS:
            self.plain[kind] -= qty
            return []
        return self._take_lots(qty, lambda l: l.kind == kind)

    def take_food(self, qty: int) -> list[Lot]:
        """종류 구분 없이 식량을 만료일 순으로 소비한다. 부족하면 가진 만큼만."""
        qty = min(qty, self.food_total())
        return self._take_lots(qty, lambda l: True)

    def _take_lots(self, qty: int, pred) -> list[Lot]:
        taken: list[Lot] = []
        order = sorted(
            (l for l in self.lots if pred(l)),
            key=lambda l: (l.expires is None, l.expires if l.expires is not None else 0),
        )
        need = qty
        for l in order:
            if need <= 0:
                break
            n = min(l.qty, need)
            l.qty -= n
            need -= n
            taken.append(Lot(l.kind, n, l.expires, l.remaining))
        self.lots = [l for l in self.lots if l.qty > 0]
        return taken

    def purge_spoiled(self, turn: int) -> int:
        """expires <= turn 인 로트를 폐기하고 폐기량을 돌려준다."""
        gone = sum(l.qty for l in self.lots if l.expires is not None and l.expires <= turn)
        self.lots = [l for l in self.lots if not (l.expires is not None and l.expires <= turn)]
        return gone


class Warehouse(Inventory):
    """공동 창고. 입고하면 식량 만료일이 멈추고, 출고하면 남은 턴을 현재 턴에 더해 되살린다."""

    def deposit_lots(self, lots: list[Lot], turn: int) -> None:
        for l in lots:
            rem = None if l.expires is None else max(0, l.expires - turn)
            self.lots.append(Lot(l.kind, l.qty, None, rem))

    def withdraw_food(self, kind: str, qty: int, turn: int) -> list[Lot]:
        if self.amount(kind) < qty:
            raise ValueError(f"창고 {kind} 부족")
        taken = self._take_lots(qty, lambda l: l.kind == kind)
        return [
            Lot(l.kind, l.qty, None if l.remaining is None else turn + l.remaining, None)
            for l in taken
        ]


@dataclass
class ResourcePool:
    resource: str
    amount: int
    max_amount: int
    daily_regen: int = 0
    depleted_alerted: bool = False  # 11장: 같은 고갈 상태에서 알람은 1회만

    def take(self, want: int) -> int:
        got = max(0, min(want, self.amount))
        self.amount -= got
        return got

    def regen(self) -> int:
        add = min(self.daily_regen, self.max_amount - self.amount)
        self.amount += max(0, add)
        if self.amount > 0:
            self.depleted_alerted = False
        return max(0, add)


@dataclass
class Facility:
    kind: str            # berry / fish / water / wood / mine
    level: int
    owner: str
    ready_turn: int      # 이 턴부터 이용 가능(건설·업그레이드한 다음 턴)
    used_turn: int | None = None


@dataclass
class Agent:
    id: str
    name: str
    hp: int = 100
    alive: bool = True
    inv: Inventory = field(default_factory=Inventory)
    death_turn: int | None = None
    death_cause: str | None = None
    killer: str | None = None
    death_inventory: dict = field(default_factory=dict)   # 사망 순간의 소지품(조사로 알 수 있다). 사망 처리에서 인벤토리는 비워진다


class World:
    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg
        self.turn = 0  # 진행 중인 턴(1부터). 0 은 시작 전
        self.agents: dict[str, Agent] = {}
        ids = cfg.get("agent_ids") or [f"A{i + 1}" for i in range(cfg["num_agents"])]
        if len(ids) != cfg["num_agents"] or len(set(ids)) != len(ids):
            raise ValueError("agent_ids 는 num_agents 개의 서로 다른 id 여야 합니다")
        starts = cfg.get("start_by_agent") or {}
        for i in range(cfg["num_agents"]):
            a = Agent(id=ids[i], name=cfg["agent_names"][i], hp=cfg["hp_max"])
            for kind, qty in starts.get(a.id, cfg["start"]).items():
                if qty:
                    exp = self.expiry(0) if kind in FOOD_KINDS else None
                    a.inv.add(kind, qty, exp)
            self.agents[a.id] = a
        self.pools: dict[str, ResourcePool] = {
            k: ResourcePool(k, v["amount"], v["amount"], v.get("regen", 0))
            for k, v in cfg["pools"].items()
        }
        self.warehouse = Warehouse()
        self.facilities: dict[str, Facility] = {}   # 종류별 1개(13.4)
        self.facility_ban: dict[str, int] = {}      # 소유자 사망으로 삭제된 턴. 다음 턴부터 다시 건설 가능
        self.removed_facilities: list[dict] = []    # 엔진이 비워 가며 로그·알람으로 내보낸다

    def expiry(self, acquired_turn: int) -> int | None:
        sp = self.cfg["spoilage"]
        return acquired_turn + sp["turns"] if sp["enabled"] else None

    def alive_agents(self) -> list[Agent]:
        return [a for a in self.agents.values() if a.alive]

    @property
    def day(self) -> int:
        return max(1, (self.turn - 1) // self.cfg["turns_per_day"] + 1)

    def is_day_end(self, turn: int | None = None) -> bool:
        t = self.turn if turn is None else turn
        return t > 0 and t % self.cfg["turns_per_day"] == 0
