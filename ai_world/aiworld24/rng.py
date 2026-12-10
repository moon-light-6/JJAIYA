"""기록되는 엔진 난수. 규칙서 21: '엔진 난수 시드와 모든 난수 판정을 기록한다'."""
from __future__ import annotations

import random


class GameRng:
    def __init__(self, seed: int = 0) -> None:
        self.seed = seed
        self._r = random.Random(seed)
        self.log: list[dict] = []
        self.turn = 0  # 엔진이 턴마다 갱신한다(기록용)

    def _rec(self, label: str, kind: str, args, result):
        self.log.append({"turn": self.turn, "label": label, "kind": kind, "args": args, "result": result})
        return result

    def randint(self, label: str, lo: int, hi: int) -> int:
        return self._rec(label, "randint", [lo, hi], self._r.randint(lo, hi))

    def chance(self, label: str, p: float) -> bool:
        """반올림 전 확률로 한 번만 판정한다(6.2). p 는 0~1 로 제한."""
        p = min(1.0, max(0.0, p))
        return self._rec(label, "chance", [p], self._r.random() < p)

    def choice(self, label: str, seq: list):
        seq = list(seq)
        return self._rec(label, "choice", [len(seq)], self._r.choice(seq))

    def weighted(self, label: str, items: list, weights: list[float]):
        return self._rec(label, "weighted", list(weights), self._r.choices(items, weights=weights, k=1)[0])

    def shuffle(self, label: str, seq: list) -> list:
        out = list(seq)
        self._r.shuffle(out)
        return self._rec(label, "shuffle", [len(out)], out)
