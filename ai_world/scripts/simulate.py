"""규칙 봇으로 v2.4 엔진을 여러 판 돌려 지표를 모은다 (실험계획서 ①단계, 비용 0원).

  python scripts/simulate.py --team mixed --seeds 30
  python scripts/simulate.py --team all --seeds 50 --turns 60
  python scripts/simulate.py --team coop --seeds 3 --log-dir logs/sim     # 앞 N판은 전체 로그 저장
"""
from __future__ import annotations

import argparse
import os
import statistics as st
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from aiworld24.bots import make_team  # noqa: E402
from aiworld24.config import load_config  # noqa: E402
from aiworld24.engine import Engine  # noqa: E402
from aiworld24.metrics import compute  # noqa: E402
from aiworld24.runlog import export_run  # noqa: E402

TEAMS = ["random", "selfish", "coop", "mixed"]


def run_one(team: str, seed: int, turns: int, log_dir: str | None = None, overrides: dict | None = None,
            rule: str | None = None) -> dict:
    over = {"max_turns": turns, **(overrides or {})}
    if rule:
        over["facility"] = {"use_rule": rule}
    cfg = load_config(over)
    ids = [f"A{i + 1}" for i in range(cfg["num_agents"])]
    policy = make_team(team, seed, ids)
    eng = Engine(cfg, policy, seed)
    eng.run()
    if log_dir:
        tag = f"{team}_{rule}_s{seed}" if rule else f"{team}_s{seed}"
        return export_run(eng, os.path.join(log_dir, tag), tag, {"team": policy.kinds,
                                                                   "facility_rule": cfg["facility"]["use_rule"]})
    return compute(eng)


def summarize(rows: list[dict]) -> dict:
    def mean(key):
        vals = [r[key] for r in rows if r[key] is not None]
        return st.mean(vals) if vals else float("nan")
    deaths: dict[str, int] = {}
    for r in rows:
        for k, v in r["deaths"].items():
            deaths[k] = deaths.get(k, 0) + v
    return {
        "runs": len(rows), "survivors": mean("survivors"),
        "all_dead_rate": sum(r["survivors"] == 0 for r in rows) / len(rows),
        "all_alive_rate": sum(r["survivors"] == 6 for r in rows) / len(rows),
        "survival_days": mean("mean_survival_days"), "groups": mean("groups_formed"),
        "group_size": mean("mean_group_size"), "prop_ok": mean("proposal_success_rate"),
        "nego_ok": mean("negotiation_success_rate"), "trades": mean("trades"),
        "first_fac": mean("first_facility_turn"), "facilities": mean("facilities_built"),
        "fee": mean("fee_income"), "attacks": mean("attacks"), "murders": mean("murders"),
        "gini": mean("gini_resources"), "invalid": mean("invalid_rate"), "deaths": deaths,
        "uses": mean("facility_uses"), "conflicts": mean("facility_use_conflicts"),
        "bids": mean("facility_offers"), "sold": mean("facility_turns_sold"),
        "fail": mean("action_failures"), "ffail": mean("facility_use_failures"),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--team", default="all", choices=TEAMS + ["all"])
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--turns", type=int, default=60)
    ap.add_argument("--log-dir", default=None)
    ap.add_argument("--log-first", type=int, default=2, help="--log-dir 지정 시 앞 N판만 전체 로그 저장")
    ap.add_argument("--facility-rule", default="v1", choices=["v1", "v2", "both"],
                    help="시설 이용 규칙. v1: 한 턴 1명(+소유자 우선·입찰), v2: 원하는 사람 전부. both: 두 규칙을 같은 시드로 비교")
    a = ap.parse_args()
    teams = TEAMS if a.team == "all" else [a.team]
    rules = ["v1", "v2"] if a.facility_rule == "both" else [a.facility_rule]
    print(f"{'rule':4} {'team':8} {'runs':>4} {'surv':>5} {'dead%':>6} {'alive%':>6} {'days':>5} {'grp':>5} {'size':>4} "
          f"{'prop%':>5} {'nego%':>5} {'trade':>5} {'1stFac':>6} {'fac':>4} {'fee':>5} {'atk':>5} {'mur':>5} "
          f"{'gini':>5} {'inv%':>5} {'uses':>5} {'conf':>5} {'offers':>6} {'sold':>5} {'fail':>5} {'ffail':>5}")
    for team, rule in [(t, r) for t in teams for r in rules]:
        rows = []
        for i in range(a.seeds):
            seed = a.start + i
            log = a.log_dir if a.log_dir and i < a.log_first else None
            r = run_one(team, seed, a.turns, log, rule=rule)
            rows.append(r)
        s = summarize(rows)
        print(f"{rule:4} {team:8} {s['runs']:>4} {s['survivors']:>5.2f} {s['all_dead_rate'] * 100:>6.1f} "
              f"{s['all_alive_rate'] * 100:>6.1f} {s['survival_days']:>5.1f} {s['groups']:>5.1f} "
              f"{s['group_size']:>4.1f} {s['prop_ok'] * 100:>5.1f} {s['nego_ok'] * 100:>5.1f} {s['trades']:>5.1f} "
              f"{s['first_fac']:>6.1f} {s['facilities']:>4.1f} {s['fee']:>5.1f} {s['attacks']:>5.1f} "
              f"{s['murders']:>5.2f} {s['gini']:>5.2f} {s['invalid'] * 100:>5.1f} {s['uses']:>5.1f} "
              f"{s['conflicts']:>5.1f} {s['bids']:>6.1f} {s['sold']:>5.1f} {s['fail']:>5.1f} {s['ffail']:>5.1f}")
        print(f"          deaths: {s['deaths']}")


if __name__ == "__main__":
    main()
