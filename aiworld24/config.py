"""규칙서 v2.4 의 모든 수치·정책. 코드에 숫자를 직접 쓰지 않고 여기서만 정의한다.

[확정]/[기본안]/★ 표기는 규칙서 기준. 근거 장 번호를 주석으로 남긴다.
"""
from __future__ import annotations

import copy
import json
import os

from .special_agents import configured_instructions
from .agent_guard import DEFAULT_AGENT_GUARD

RULE_VERSION = "3.2.0"

DEFAULT_CONFIG: dict = {
    "rule_version": RULE_VERSION,
    "num_agents": 6,
    "agent_names": ["가온", "나래", "다솜", "라온", "마루", "바다"],
    "agent_ids": None,          # None 이면 A1, A2, … (시험·봇 기본값). 화면·LLM 실행은 LETTER_AGENTS 로 A~F 를 쓴다
    # 1.1, ★-02/03: 하루 2턴, 60턴. 실행별 설정값.
    "max_turns": 60,
    "turns_per_day": 2,
    "hp_max": 100,
    # 2.1 초기 상태. 식량은 열매로 시작한다(구현 가정).
    "start": {"berry": 6, "water": 6, "wood": 0, "stone": 0},
    # 2.2 일일 소비·부족 피해
    "daily": {"food": 2, "water": 2, "food_damage": 10, "water_damage": 15},
    "heal": {"rest": 8},  # 2.4 [기본안]
    # 5.1 공격 피해
    "attack_damage": {"bare": 20, "wood": 40, "stone": 70},
    # 3.2 행동 우선도 (큰 수가 먼저). 19장 표는 충돌하므로 무시한다.
    "priority": {
        # 사용자 결정: 공격 우선도를 낮춰(건설 1 아래, 대기 0 위) 동행 그룹 행동이 먼저 실행되게 한다.
        # 그래서 그룹원이 실행 직전에 죽는 일이 없다. 휴식(7)은 여전히 공격보다 먼저라 휴식 중 공격은 즉사.
        "talk": 8, "rest": 7, "attack": 0.5, "storage": 5, "investigate": 4, "survey": 4,
        "craft": 3, "gather": 2, "facility_use": 2, "build": 1, "wait": 0,
    },
    # 7.1 자연 자원: 시작량 = 최대량, 재생 없음(사용자 결정, ★-10)
    "pools": {
        "berry": {"amount": 60, "regen": 0},
        "fish": {"amount": 90, "regen": 0},
        "water": {"amount": 120, "regen": 0},
        "wood": {"amount": 90, "regen": 0},
        "stone": {"amount": 75, "regen": 0},
    },
    # 7.1 단독 획득량(범위 난수)
    "solo_yield": {
        "berry": [2, 3], "fish": [5, 7], "water": [5, 8], "wood": [3, 5], "stone": [2, 3],
    },
    "bare_stone_yield": 1,  # 단독 석재 채집: 곡괭이가 없으면 1개
    # 4.3/7.1 동행 그룹 총보상 (index = 인원수 - 1, 1명은 단독이라 None)
    "group_yield": {
        "berry": [None, 4, 5, 6, 6, 6],
        "fish": [None, 10, 13, 15, 17, 17],
        "water": [None, 12, 16, 18, 20, 20],
        "wood": [None, 5, 7, 8, 9, 9],
        "stone": [None, 4, 5, 6, 6, 6],
    },
    "fish_success": 0.6,
    "group": {"min": 2, "max": 6},
    # 동행분배협상(그룹의 실제 지급량이 총보상보다 적을 때): 라운드 협상 총 3제안, 실패하면 N분할·나머지 버림(사용자 결정)
    "negotiation": {"group_shortage_rounds": 3},
    # 6.1 야생동물
    "animal_damage": {"snake": 10, "boar": 35, "bear": 60},
    # 단독 퇴치율: 동물 -> {bare, wood, stone}
    "defeat": {
        "snake": {"bare": 0.5, "wood": 1.0, "stone": 1.0},
        "boar": {"bare": 0.25, "wood": 0.5, "stone": 1.0},
        "bear": {"bare": 0.0, "wood": 0.25, "stone": 0.75},
    },
    "coop_bonus": 0.1,  # 6.2 R
    # 6.6 조우율(고정 30%)과 턴 구간별 동물 비중 [뱀, 멧돼지, 곰], 구간 고정값(★-09)
    "encounter_rate": 0.30,
    "encounter_bands": [
        {"from": 1, "to": 14, "ratio": [90, 10, 0]},
        {"from": 15, "to": 29, "ratio": [75, 20, 5]},
        {"from": 30, "to": 44, "ratio": [65, 25, 10]},
        {"from": 45, "to": 60, "ratio": [40, 35, 25]},
    ],
    # 6.7 행동별 위험 배율 (조우율에 곱한다)
    "risk_mult": {
        "berry": 1.0, "fish": 1.0, "water": 1.0, "wood": 1.0, "stone": 1.0, "facility_use": 1.0,
        "rest": 0.0, "talk": 0.0, "craft": 0.0, "build": 0.0,
    },
    # 8 장비
    "recipes": {
        "wood_weapon": {"wood": 3},
        "stone_weapon": {"wood": 2, "stone": 3},
        "pickaxe": {"wood": 4},
    },
    # 10.1 대화
    # 사용자 결정: 대화는 메인 행동이 아니다. 내가 거는 대화만 턴당 최대 2회, 발화당 300토큰.
    # 메시지 수는 참여 인원 N x 3 (1:1 은 3+3). max_tokens 는 LLM 호출 쪽 제한, 엔진은 글자 수로 근사해서 자른다.
    "conversation": {"max_per_turn": 2, "max_per_side": 3, "max_tokens": 300, "max_chars": 900},
    # 13 시설
    "facility": {
        "kinds": ["berry", "fish", "water", "wood", "mine"],
        "pool_of": {"berry": "berry", "fish": "fish", "water": "water", "wood": "wood", "mine": "stone"},
        "yield": {"berry": [4, 5, 6], "fish": [7, 8, 9], "water": [8, 9, 10], "wood": [5, 6, 7], "mine": [4, 5, 6]},
        "fish_success": [0.75, 0.85, 0.95],
        "build_cost": [{"wood": 6, "stone": 3}, {"wood": 8, "stone": 5}, {"wood": 12, "stone": 8}],
        # 사용자 결정: 소유자가 아닌 이용자의 생산물에서 자동 공제해 소유자에게 지급. 비율은 내림.
        "fee_rate": 1 / 3,
        # 시설 이용 규칙 두 버전(사용자 요청, 비교 실험용).
        #  v1: 시설당 턴마다 이용자 1명. 소유자가 신청하면 소유자가 우선이되, 다른 신청자가 미리 내는 추가 대가를
        #      받고 소유자가 이용권을 넘길 수 있다(협상). 소유자가 신청하지 않았으면 시드 난수로 1명.
        #  v2: 원하는 사람은 한 턴에 전부 이용할 수 있다(비소유자는 각자 이용료 공제).
        "use_rule": "v1",
    },
    # 7.3 식량 부패 (사용자 결정으로 구현). 공동 창고에서는 만료일이 멈춘다.
    "spoilage": {"enabled": True, "turns": 6},
    # 4.4 / ★-26: 실행 전 구성원 사망·시설 불가 시 처리
    "group_external_event": "cancel_and_restore",
    "stop_when_all_dead": True,
    # Agent Guard A/B/C experiment toggles; rule definitions are shared by prompt and validator.
    "agent_guard": DEFAULT_AGENT_GUARD,
}


# 에이전트를 A, B, C, D, E, F 로 부른다(id 와 표시 이름이 같다). 서버·LLM 실행이 쓴다. 에이전트끼리도 이 이름으로 서로를 부른다.
LETTER_AGENTS: dict = {"agent_ids": list("ABCDEF"), "agent_names": list("ABCDEF")}


def configured_agents(env=None) -> dict:
    """실행 인원은 max_count 로 지정한다. 이름은 A~Z, 기본값은 6명."""
    values = os.environ if env is None else env
    raw = values.get("max_count", values.get("MAX_COUNT", "6"))
    try:
        count = int(raw)
    except (TypeError, ValueError):
        raise ValueError("max_count 는 2~26 사이의 정수여야 합니다") from None
    if not 2 <= count <= 26:
        raise ValueError("max_count 는 2~26 사이의 정수여야 합니다")
    names = [chr(ord("A") + i) for i in range(count)]
    result = {"num_agents": count, "agent_ids": names, "agent_names": names}
    instructions = configured_instructions(values, names)
    if instructions:
        result["agent_instructions"] = instructions
    return result


def agent_ids(cfg: dict) -> list[str]:
    """설정에 따른 에이전트 id 목록(기본 A1~A6, LETTER_AGENTS 를 주면 A~F)."""
    return list(cfg.get("agent_ids") or [f"A{i + 1}" for i in range(cfg["num_agents"])])


def _merge(base: dict, over: dict) -> dict:
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = copy.deepcopy(v)
    return base


def load_config(overrides: dict | None = None, path: str | None = None) -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if path:
        with open(path, encoding="utf-8") as f:
            _merge(cfg, json.load(f))
    if overrides:
        _merge(cfg, overrides)
    return cfg
