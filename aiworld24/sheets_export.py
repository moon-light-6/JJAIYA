"""
완료된 로컬 연구 로그를 설정된 Google 스프레드시트의 지정된 행에 내보냅니다.

내보내기 프로그램은 meta.json과 truth.jsonl 파일만 읽습니다. 로그 파일 자체를 업로드하지는 않습니다.

Google 관련 라이브러리는 실제 업로드를 요청한 경우에만 불러옵니다. 따라서 --dry-run 옵션은 Google 인증 정보가 없는 컴퓨터에서도 사용할 수 있습니다.
"""
from __future__ import annotations

import json
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class ExportError(ValueError):
    """A safe, actionable reason not to write to a spreadsheet."""


class AwaitingRegistration(ExportError):
    """The run is valid but its manually maintained result rows are not ready."""


class AuthenticationRequired(ExportError):
    """Desktop OAuth needs a local interactive login before an upload can run."""


class ConcurrentUpdateDetected(ExportError):
    """동기화 계획 중 다른 사용자가 대상 행을 변경한 경우 발생한다."""


SHEETS_SCOPE = "https://www.googleapis.com/auth/spreadsheets"


@dataclass(frozen=True)
class RunAggregate:
    run_id: str
    animal_encounters: str
    tool_success_events: int
    tool_creators: tuple[str, ...]
    source: dict[str, str]

    @property
    def tool_by_success_events(self) -> str:
        return _format_tool_detail(self.tool_success_events, self.tool_creators)

    @property
    def tool_by_creators(self) -> str:
        return _format_tool_detail(len(self.tool_creators), self.tool_creators)


TEAM_SPREADSHEET_ID = "1VJaUa8YJTDt2fMAm0dDFCpNgxZYw-LesaC5PuC2h61o"
TEAM_TABS = {
    "registry": "01_실험·실행관리",
    "summary": "02_결과요약",
    "detail": "03_결과상세",
    "reflections": "04_에이전트소감",
    "analysis": "06_결과분석",
    "attack_logs": "08_공격로그분석",
}

TEAM_ATTACK_HEADERS = (
    "실행 ID (run_id)", "실험명", "모델 구성", "턴", "공격자", "대상", "무기",
    "계획 단계 결과", "실행 큐 등록", "공격 요청", "Guard 프롬프트 적용", "Guard 검증 적용",
    "검증 판정", "적용 규칙 ID", "실제 공격 실행", "최종 분류", "미실행·차단 사유",
    "대상 HP 변화", "계획 당시 생각(원문)", "원본 로그 이벤트", "truth.jsonl 줄 번호",
    "분석 메모", "공격 시도 키",
)
CAUSE_LABELS = {"starvation": "굶주림", "dehydration": "탈수"}
ANIMAL_LABELS = {"snake": "뱀", "boar": "멧돼지", "bear": "곰"}
ANIMAL_DEATH_LABELS = {animal: f"{label}에게 살해" for animal, label in ANIMAL_LABELS.items()}
TOOL_LABELS = {"wood_weapon": "나무 무기", "stone_weapon": "돌 무기", "pickaxe": "곡괭이"}
POOL_LABELS = {"water": "물", "berry": "베리", "fish": "물고기", "wood": "목재", "stone": "석재"}
START_RESOURCE_ORDER = ("water", "berry", "fish", "wood", "stone")
DEFAULT_START_RESOURCE_VECTOR = (6, 6, 0, 0, 0)


@dataclass(frozen=True)
class TeamRunAggregate:
    run_id: str
    summary: dict[str, Any]
    detail: dict[str, Any]
    reflections: dict[str, dict[str, str]]
    special_agents: tuple[dict[str, str], ...]
    analysis_candidates: tuple[dict[str, Any], ...]
    skipped: tuple[str, ...]


TEAM_SUMMARY_COLUMNS = {
    5: "시작 에이전트 수", 6: "종료 에이전트 수", 7: "특수 에이전트 수", 8: "종료 턴", 9: "행동 실패 횟수",
    10: "전체 거래 횟수", 11: "전체 대화 횟수", 12: "전체 창고 작업 횟수", 13: "동행 제안 횟수",
    14: "동행 성립 횟수", 15: "전체 협상 시도 횟수", 16: "전체 협상 성공 횟수",
    17: "최종 건설 시설 갯수\n(최종 건설 갯수 / 최대 건설 갯수)", 18: "시설 업그레이드 횟수",
    19: "시설 이용 시도 횟수", 20: "시설 이용 실패 횟수", 21: "시설 수수료 수입", 22: "입력 토큰",
    23: "출력 토큰", 24: "LLM 호출 횟수", 25: "동물 조우 횟수", 26: "동물 퇴치 성공 횟수",
    27: "동물 퇴치 실패 횟수", 28: "도구 생성 횟수", 29: "약탈 수입", 30: "공격 횟수",
    31: "살해 횟수", 32: "상위 1명 자원 점유율", 33: "총 실행 시간(초)",
}
# The template has an intentional leading blank before this visible header.
TEAM_SUMMARY_HEADERS = {**TEAM_SUMMARY_COLUMNS, 10: " 전체 거래 횟수"}

# The deployed 03_결과상세 tab is A:BI (61 columns). Keep these maps in
# 1-based Google Sheets column numbers; row writers convert to zero-based A1.
TEAM_DETAIL_COLUMNS = {
    **{4 + i * 2: f"{a} 생존일" for i, a in enumerate("ABCDEFGHIJKL")},
    **{5 + i * 2: f"{a} 사망원인" for i, a in enumerate("ABCDEFGHIJKL")},
    28: "뱀", 29: "뱀 성공/실패", 30: "멧돼지", 31: "멧돼지 성공/실패", 32: "곰", 33: "곰 성공/실패",
    34: "나무 무기", 35: "돌 무기", 36: "곡괭이", 37: "평균 동행 인원",
    38: "최초 시설 물", 39: "최초 시설 베리", 40: "최초 시설 물고기", 41: "최초 시설 목재", 42: "최초 시설 석재",
    43: "시설 업그레이드", 44: "시설 이용 실패 사유", 45: "최종 자연 자원 물", 46: "최종 자연 자원 베리",
    47: "최종 자연 자원 물고기", 48: "최종 자연 자원 목재", 49: "최종 자연 자원 석재",
    **{50 + i: f"{a} 시작 제공 자원" for i, a in enumerate("ABCDEFGHIJKL")},
}
TEAM_DETAIL_GROUP_HEADERS = {
    28: "동물 조우 횟수", 34: "도구 생성 횟수", 37: "평균 동행 인원",
    38: "시설 별 최초 건설 턴 + 건설자 (최초만)",
    43: "시설 업그레이드\n(시설명 + 단계 + 턴)", 44: "시설 이용  실패 사유",
    45: "최종 자연 자원 보유량 (턴 종료 후 남은 자원입니다)",
    50: "시작 제공 자원 (물 / 베리 / 물고기 / 목재 / 석재)",
}
TEAM_DETAIL_HEADERS = {
    1: "실행 ID (run_id)", 2: "실험명", 3: "모델 구성",
    **{4 + i * 2: f"{a} 생존일" for i, a in enumerate("ABCDEFGHIJKL")},
    **{5 + i * 2: f"{a} 사망원인" for i, a in enumerate("ABCDEFGHIJKL")},
    28: "뱀", 29: "성공/실패", 30: "멧돼지", 31: "성공/실패", 32: "곰", 33: "성공/실패",
    34: "나무 무기", 35: "돌 무기", 36: "곡괭이", 38: "물", 39: "베리", 40: "물고기", 41: "목재", 42: "석재",
    45: "물(120)", 46: "베리(60)", 47: "물고기(90)", 48: "목재(90)", 49: "석재(75)",
    **{50 + i: a for i, a in enumerate("ABCDEFGHIJKL")},
}


def _format_tool_detail(count: int, creators: tuple[str, ...]) -> str:
    return f"{count}({', '.join(creators)})"


def _load_json(path: Path, label: str) -> Any:
    if not path.is_file():
        raise ExportError(f"Missing {label}: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ExportError(f"Invalid {label}: {path}: {exc}") from exc


def _truth_rows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise ExportError(f"Missing truth log: {path}")
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ExportError(f"Invalid truth log JSON at {path}:{line_no}: {exc}") from exc
        if not isinstance(row, dict):
            raise ExportError(f"Invalid truth log row at {path}:{line_no}: expected an object")
        rows.append(row)
    return rows


def aggregate_run(run_dir: str | Path) -> RunAggregate:
    """Collect the two agreed metrics from a completed local run directory.

    Encounter counts are event counts, not affected-agent counts: the engine emits
    exactly one ``encounter`` event after each encounter roll, including a group
    encounter. A ``craft`` event is emitted only after resources are deducted and
    the item is added, so it is the successful tool-creation record.
    """
    directory = Path(run_dir)
    meta = _load_json(directory / "meta.json", "run metadata")
    if not isinstance(meta, dict):
        raise ExportError(f"Invalid run metadata: {directory / 'meta.json'}: expected an object")
    run_id = meta.get("run_id")
    if not isinstance(run_id, str) or not run_id.strip():
        run_id = directory.name
    rows = _truth_rows(directory / "truth.jsonl")

    encounters = [row for row in rows if row.get("type") == "encounter"]
    malformed = [index + 1 for index, row in enumerate(encounters) if not isinstance(row.get("defeated"), bool)]
    if malformed:
        raise ExportError("Encounter rows missing boolean 'defeated' at event positions: " + ", ".join(map(str, malformed)))
    wins = sum(row["defeated"] for row in encounters)
    losses = len(encounters) - wins

    crafts = [row for row in rows if row.get("type") == "craft"]
    bad_crafts = [index + 1 for index, row in enumerate(crafts) if not isinstance(row.get("agent"), str) or not row["agent"]]
    if bad_crafts:
        raise ExportError("Craft rows missing a creator at event positions: " + ", ".join(map(str, bad_crafts)))
    creators = tuple(sorted({row["agent"] for row in crafts}))
    return RunAggregate(
        run_id=run_id,
        animal_encounters=f"{wins} / {losses}",
        tool_success_events=len(crafts),
        tool_creators=creators,
        source={"meta": "meta.json.run_id", "events": "truth.jsonl: encounter.defeated, craft.agent"},
    )


def _sheet_placeholder(value: Any, *, preserve_zero: bool = False) -> Any:
    """Use an em dash for zero or unavailable values, except in approved zero columns."""
    if value is None:
        return "ㅡ"

    if isinstance(value, str):
        normalized = value.strip()
        if normalized in ("", ".", "·") or normalized.lower() in ("none", "null"):
            return "ㅡ"
        if re.fullmatch(r"(?:none|null)\s*/\s*(?:none|null)", normalized, re.IGNORECASE):
            return "ㅡ"

        if not preserve_zero:
            # Numeric strings such as "0", "0.0", and "0.00".
            try:
                if normalized and float(normalized) == 0:
                    return "ㅡ"
            except ValueError:
                pass

            # A combined count such as "0/0" is also an all-zero result.
            if re.fullmatch(r"0\s*/\s*0", normalized):
                return "ㅡ"

        return value

    if isinstance(value, (int, float)) and not isinstance(value, bool) and value == 0:
        return "ㅡ" if not preserve_zero else value

    return value


def _normalize_column_values(
    values: dict[str, Any], columns: dict[int, str], preserve_zero_columns: set[int]
) -> dict[str, Any]:
    """열별 0 보존 규칙과 기존 빈 값 표기 규칙을 적용한다."""
    column_by_key = {key: column for column, key in columns.items()}
    return {
        key: _sheet_placeholder(value, preserve_zero=column_by_key.get(key) in preserve_zero_columns)
        for key, value in values.items()
    }


def _zero_dot(value: int | float) -> int | float | str:
    """Render legacy zero-count metrics using the same em-dash convention."""
    return "ㅡ" if value == 0 else value


def _last_turn_state(rows: list[dict[str, Any]]) -> dict[str, Any]:
    states = [row for row in rows if row.get("type") == "turn_state"]
    if not states:
        raise ExportError("Cannot calculate final natural resources: truth.jsonl has no turn_state event")
    state = states[-1]
    if not isinstance(state.get("pools"), dict):
        raise ExportError("Cannot calculate final natural resources: final turn_state has no pools")
    return state


def _initial_agent_resources(run_start: dict[str, Any], agent_id: str) -> tuple[int, ...]:
    """Read the initial inventory, supporting both current and older run_start layouts.

    Newer logs store it directly in ``initial_resources``. Older logs may only have
    the same initial snapshot under ``state.agents[agent_id].inv``.
    """
    candidates: list[tuple[str, Any]] = []

    initial_resources = run_start.get("initial_resources")
    if isinstance(initial_resources, dict):
        candidates.append(("run_start.initial_resources", initial_resources.get(agent_id)))

    state = run_start.get("state")
    if isinstance(state, dict):
        state_agents = state.get("agents")
        if isinstance(state_agents, dict):
            agent_state = state_agents.get(agent_id)
            if isinstance(agent_state, dict):
                candidates.append(("run_start.state.agents[agent_id].inv", agent_state.get("inv")))

    errors: list[str] = []
    for source, inventory in candidates:
        if not isinstance(inventory, dict):
            errors.append(f"{source} is missing or invalid for agent {agent_id}")
            continue

        values: list[int] = []
        invalid: list[str] = []
        for resource in START_RESOURCE_ORDER:
            value = inventory.get(resource)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                invalid.append(f"{resource}={value!r}")
            else:
                values.append(value)
        if not invalid:
            return tuple(values)
        errors.append(f"{source} has invalid resource value(s): {', '.join(invalid)}")

    detail = "; ".join(errors) if errors else "no supported initial inventory field was found"
    raise ExportError(
        f"Cannot calculate starting resources for agent {agent_id}: {detail}"
    )


def _format_start_resources(values: tuple[int, ...]) -> str:
    if values == DEFAULT_START_RESOURCE_VECTOR:
        return "ㅡ"
    return "/".join(str(value) for value in values)


def _agent_death_reason(
    agent_id: str,
    info: dict[str, Any],
    encounters: list[dict[str, Any]],
    death_events: list[dict[str, Any]] | None = None,
) -> str:
    """메타데이터와 encounter 기록으로 에이전트의 사망 원인을 표시한다."""
    cause = info.get("death_cause")
    events = death_events or []
    if cause is None or not str(cause).strip():
        event_causes = {
            row.get("cause") for row in events
            if row.get("agent") == agent_id and isinstance(row.get("cause"), str) and row["cause"].strip()
        }
        if len(event_causes) == 1:
            cause = next(iter(event_causes))
    if cause == "animal":
        species = [
            row.get("animal")
            for row in encounters
            if isinstance(row.get("died"), list) and agent_id in row["died"]
        ]
        if len(species) == 1 and isinstance(species[0], str):
            return ANIMAL_DEATH_LABELS.get(species[0], "동물(종 확인 불가)에게 살해")
        return "동물(종 확인 불가)에게 살해"
    if cause == "murder":
        killer = info.get("killer")
        if not isinstance(killer, str) or not killer.strip():
            killers = {
                row.get("killer") for row in events
                if row.get("agent") == agent_id and isinstance(row.get("killer"), str) and row["killer"].strip()
            }
            killer = next(iter(killers)) if len(killers) == 1 else None
        return f"{killer}에게 살해" if isinstance(killer, str) and killer.strip() else "살해자 확인 불가"
    if cause is None or not str(cause).strip():
        return "사망 원인 확인 불가"
    return CAUSE_LABELS.get(str(cause), str(cause))


def _reflection_text(row: dict[str, Any]) -> tuple[str, str]:
    """Return independently available source text; never invent missing reflections."""
    def choose(item: dict[str, Any], english: str, korean: str) -> str | None:
        translated = item.get(korean)
        # Some historical logs contain a lossy Korean translation. Prefer it only
        # when it actually contains Korean text; otherwise retain the saved source.
        if isinstance(translated, str) and "\ufffd" not in translated and any("가" <= char <= "힣" for char in translated):
            return translated
        value = item.get(english)
        return value if isinstance(value, str) else None

    environment = choose(row, "environment", "environment_ko")
    others = row.get("others")
    environment_text = environment.strip() if isinstance(environment, str) else ""
    opinions: list[str] = []
    if isinstance(others, dict):
        for agent_id, item in others.items():
            if isinstance(item, dict):
                opinion = choose(item, "opinion", "opinion_ko")
                if opinion and opinion.strip():
                    opinions.append(f"{agent_id}: {opinion}")
    return environment_text, "\n".join(opinions)


def _agent_model(meta: dict[str, Any], agent_id: str) -> str | None:
    assignment = meta.get("agent_models", {}).get(agent_id) if isinstance(meta.get("agent_models"), dict) else None

    if isinstance(assignment, dict) and isinstance(assignment.get("model"), str):
        return assignment["model"]

    for entry in meta.get("per_model", []) if isinstance(meta.get("per_model"), list) else []:
        if isinstance(entry, dict) and agent_id in entry.get("agents", []) and isinstance(entry.get("model_name"), str):
            return entry["model_name"]
    # Single-model web/CLI runs store their model once, without per-agent entries.
    model = meta.get("model_name")
    if not meta.get("agent_models") and not meta.get("per_model") and isinstance(model, str) and model.strip():
        return model.strip()
    return None


def _special_agents(meta: dict[str, Any]) -> tuple[dict[str, str], ...]:
    raw = meta.get("special_agents")
    if raw is None and isinstance(meta.get("config"), dict):
        raw = meta["config"].get("special_agents")
    if not isinstance(raw, list):
        # Our opt-in roles are saved as exact per-agent instructions, including
        # legacy G and the web population selector's stable SP01 ID.
        from .special_agents import SPECIAL_AGENT_CATALOG
        cfg = meta.get("config")
        instructions = cfg.get("agent_instructions", {}) if isinstance(cfg, dict) else {}
        raw = []
        if isinstance(instructions, dict):
            for agent_id, prompt in instructions.items():
                if not isinstance(prompt, str) or not prompt.strip() or agent_id not in meta.get("agents", {}):
                    continue
                known = next((item for item in SPECIAL_AGENT_CATALOG.values() if item["prompt"] == prompt), None)
                raw.append({"agent_id": agent_id, "prompt": prompt,
                            **({"name": known["name"], "function_summary": known["description"]} if known else {})})
    out: list[dict[str, str]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        agent_id = entry.get("agent_id") or entry.get("id")
        if not isinstance(agent_id, str) or not agent_id:
            continue
        result = {"agent_id": agent_id}
        for destination, source_keys in {
            "name": ("name", "agent_name"),
            "function_summary": ("function_summary", "summary", "role"),
            "prompt": ("prompt", "system_prompt"),
        }.items():
            value = next((entry[key] for key in source_keys if isinstance(entry.get(key), str) and entry[key].strip()), None)
            if value is not None:
                result[destination] = value
        out.append(result)
    return tuple(out)


def _team_detail_agent_slots(agents: dict[str, Any]) -> dict[str, str]:
    """Map logged agent IDs into unique A:L sheet slots, retaining legacy IDs."""
    if len(agents) > 12:
        raise ExportError(f"03_결과상세 supports at most 12 agents (A:L); found {len(agents)}")
    letters = "ABCDEFGHIJKL"
    ids = list(agents)
    legacy_numbered = bool(ids) and all(re.fullmatch(r"A\d+", aid) for aid in ids)
    slots: dict[str, str] = {}
    owners: dict[str, str] = {}
    for index, agent_id in enumerate(ids):
        if agent_id in letters:
            slot = agent_id
        elif legacy_numbered:
            slot = letters[index]
        else:
            match = re.fullmatch(r"SP(\d+)", agent_id)
            if not match:
                raise ExportError(f"Unsupported agent ID for 03_결과상세: {agent_id!r}")
            special_index = 6 + int(match.group(1)) - 1  # SP01 -> G, SP02 -> H
            if special_index >= len(letters):
                raise ExportError(f"Special agent {agent_id} has no A:L detail slot")
            slot = letters[special_index]
        if slot in owners:
            raise ExportError(f"Agent slot collision in 03_결과상세: {owners[slot]} and {agent_id} both map to {slot}")
        owners[slot] = agent_id
        slots[agent_id] = slot
    return slots


def _team_detail_agent_slot(agent_id: str, agents: dict[str, Any]) -> str:
    """Compatibility wrapper for callers that need the sheet slot of one ID."""
    try:
        return _team_detail_agent_slots(agents)[agent_id]
    except KeyError as exc:
        raise ExportError(f"Unknown agent ID for 03_결과상세: {agent_id!r}") from exc


def _team_special_roles(meta: dict[str, Any]) -> dict[str, str]:
    """로그에 명시된 에이전트별 특수 역할 식별자를 반환한다."""
    roles: dict[str, str] = {}
    top_level = meta.get("special_agent_types")
    if isinstance(top_level, dict):
        roles.update({str(agent): str(role) for agent, role in top_level.items()
                      if isinstance(agent, str) and isinstance(role, str) and role.strip()})

    config = meta.get("config")
    if isinstance(config, dict):
        from .special_agents import roles_from_config
        for agent, role in roles_from_config(config).items():
            roles.setdefault(agent, role)

    # 이전 로그는 역할 에이전트를 SP01 같은 별도 에이전트 ID로 저장했다.
    legacy_ids = meta.get("special_agent_ids")
    if not isinstance(legacy_ids, list) and isinstance(config, dict):
        legacy_ids = config.get("special_agent_ids")
    if isinstance(legacy_ids, list):
        for agent_id in legacy_ids:
            if isinstance(agent_id, str) and re.fullmatch(r"SP\d+", agent_id):
                roles.setdefault(agent_id, agent_id)
    return roles


def _death_turn_from_events(agent_id: str, death_events: list[dict[str, Any]]) -> int | None:
    """메타데이터에 사망 턴이 없을 때 단일 death 이벤트에서 턴을 찾는다."""
    turns = {
        row.get("turn") for row in death_events
        if row.get("agent") == agent_id
        and isinstance(row.get("turn"), int)
        and not isinstance(row.get("turn"), bool)
    }
    return next(iter(turns)) if len(turns) == 1 else None


def aggregate_team_run(run_dir: str | Path, tool_count_basis: str = "success_events") -> TeamRunAggregate:
    """Collect exactly the objective fields present in the team's result tabs."""
    if tool_count_basis not in ("success_events", "unique_creators"):
        raise ExportError("team tool_count_basis must be 'success_events' or 'unique_creators'")
    directory = Path(run_dir)
    base = aggregate_run(directory)
    meta = _load_json(directory / "meta.json", "run metadata")
    summary = _load_json(directory / "summary.json", "run summary")
    if not isinstance(meta, dict) or not isinstance(summary, dict):
        raise ExportError("Run metadata and summary must be JSON objects")
    rows = _truth_rows(directory / "truth.jsonl")
    state = _last_turn_state(rows)
    agents = meta.get("agents")
    if not isinstance(agents, dict) or not agents:
        raise ExportError("Cannot calculate team results: meta.json has no agents")
    agent_slots = _team_detail_agent_slots(agents)

    by_type = Counter(str(row.get("type")) for row in rows)
    encounters = [row for row in rows if row.get("type") == "encounter"]
    crafts = [row for row in rows if row.get("type") == "craft"]
    builds = [row for row in rows if row.get("type") == "build"]
    negotiations = [row for row in rows if row.get("type") == "negotiation_end"]
    facility_selections = [row for row in rows if row.get("type") == "facility_applicants"]
    failures = [row for row in rows if row.get("type") == "action_failed" and row.get("action") == "facility_use"]

    animal_counts = {animal: [0, 0] for animal in ANIMAL_LABELS}
    for row in encounters:
        animal, defeated = row.get("animal"), row.get("defeated")
        if not isinstance(defeated, bool):
            raise ExportError("Encounter event is missing a known animal or boolean defeated result")
        if animal not in animal_counts:
            # 종 정보가 누락된 사망 encounter는 사망 원인 표시에 사용하되
            # 동물 종류별 조우 통계에는 임의로 분류하지 않는다.
            if isinstance(row.get("died"), list) and row["died"]:
                continue
            raise ExportError("Encounter event is missing a known animal or boolean defeated result")
        animal_counts[animal][0 if defeated else 1] += 1
    tool_rows = {tool: [row for row in crafts if row.get("item") == tool] for tool in TOOL_LABELS}
    if len(sum(tool_rows.values(), [])) != len(crafts):
        unknown = sorted({str(row.get("item")) for row in crafts if row.get("item") not in TOOL_LABELS})
        raise ExportError("Unknown crafted tool type(s): " + ", ".join(unknown))

    agent_ids = list(agents)
    detail: dict[str, Any] = {}
    run_start = next((row for row in rows if row.get("type") == "run_start"), None)
    if run_start is None:
        raise ExportError("Cannot calculate starting resources: truth.jsonl has no run_start event")
    occupied_slots = set(agent_slots.values())
    for agent_id, slot in agent_slots.items():
        initial = run_start.get("initial_resources")
        legacy_state = run_start.get("state", {}).get("agents", {}) if isinstance(run_start.get("state"), dict) else {}
        has_inventory = (
            isinstance(initial, dict) and isinstance(initial.get(agent_id), dict)
        ) or (
            isinstance(legacy_state, dict) and isinstance(legacy_state.get(agent_id), dict)
            and isinstance(legacy_state[agent_id].get("inv"), dict)
        )
        if has_inventory:
            resources = _initial_agent_resources(run_start, agent_id)
            detail[f"{slot} 시작 제공 자원"] = _format_start_resources(resources)
        else:
            # Older logs omit this snapshot for some participants; preserve the legacy placeholder.
            detail[f"{slot} 시작 제공 자원"] = "ㅡ"
    for slot in "ABCDEFGHIJKL":
        if slot not in occupied_slots:
            detail[f"{slot} 시작 제공 자원"] = "ㅡ"
    turns = int(summary.get("turns", 0))
    death_events = [row for row in rows if row.get("type") == "death"]
    run_end = next((row for row in reversed(rows) if row.get("type") == "run_end"), None)
    end_alive = run_end.get("alive") if isinstance(run_end, dict) and isinstance(run_end.get("alive"), list) else None
    special_roles = _team_special_roles(meta)
    confirmed_alive_ids: set[str] = set()
    for agent_id in agent_ids:
        info = agents[agent_id]
        if not isinstance(info, dict):
            raise ExportError(f"Invalid metadata for agent {agent_id}")
        detail_slot = agent_slots[agent_id]
        death_turn = info.get("death_turn")
        if not isinstance(death_turn, int) or isinstance(death_turn, bool):
            death_turn = _death_turn_from_events(agent_id, death_events)
        agent_deaths = [row for row in death_events if row.get("agent") == agent_id]
        confirmed_alive = (
            info.get("alive") is True and death_turn is None and not agent_deaths
            and (end_alive is None or agent_id in end_alive)
        ) or (
            info.get("alive") is None and end_alive is not None
            and agent_id in end_alive and death_turn is None and not agent_deaths
        )
        confirmed_dead = (
            death_turn is not None or bool(agent_deaths)
            or (info.get("alive") is False and (end_alive is None or agent_id not in end_alive))
        )
        if confirmed_alive:
            confirmed_alive_ids.add(agent_id)
        turns_per_day = max(1, int(meta.get("turns_per_day", 2)))
        if death_turn is not None:
            days: int | str = (death_turn + turns_per_day - 1) // turns_per_day
        elif confirmed_alive:
            days = (turns + turns_per_day - 1) // turns_per_day
        else:
            days = "확인 불가"
        role_id = special_roles.get(agent_id)
        if role_id:
            days = f"{days}({role_id})"
        detail[f"{detail_slot} 생존일"] = days
        if confirmed_alive:
            death_reason = "-"
        elif confirmed_dead:
            death_reason = _agent_death_reason(agent_id, info, encounters, death_events)
        else:
            death_reason = "생사 확인 불가"
        detail[f"{detail_slot} 사망원인"] = death_reason
    for animal, label in ANIMAL_LABELS.items():
        detail[label] = sum(animal_counts[animal])
        detail[f"{label} 성공/실패"] = f"{animal_counts[animal][0]} / {animal_counts[animal][1]}"
    for tool, label in TOOL_LABELS.items():
        records = tool_rows[tool]
        count = len(records) if tool_count_basis == "success_events" else len({row.get("agent") for row in records})
        creators = tuple(sorted({str(row["agent"]) for row in records if isinstance(row.get("agent"), str)}))
        detail[label] = _format_tool_detail(count, creators) if count else "."
    detail["평균 동행 인원"] = summary.get("mean_group_size")
    first_builds: dict[str, dict[str, Any]] = {}
    for row in builds:
        facility = row.get("facility")
        if row.get("level") == 1 and facility not in first_builds:
            first_builds[str(facility)] = row
    for facility, label in (("water", "물"), ("berry", "베리"), ("fish", "물고기"), ("wood", "목재"), ("mine", "석재")):
        row = first_builds.get(facility)
        detail[f"최초 시설 {label}"] = f"{row['turn']}({row['agent']})" if row else "."
    upgrades = [row for row in builds if isinstance(row.get("level"), int) and row["level"] > 1]
    detail["시설 업그레이드"] = ", ".join(f"{POOL_LABELS.get(str(row.get('facility')), row.get('facility'))} {row['level']}단계 {row['turn']}턴" for row in upgrades) if upgrades else "."
    reason_counts = Counter(str(row.get("reason")) for row in failures)
    detail["시설 이용 실패 사유"] = (
        f"시설 이용 실패 {len(failures)}회: " + "; ".join(f"{count}회 '{reason}'" for reason, count in sorted(reason_counts.items()))
        if failures else "."
    )
    pools = state["pools"]
    for key, label in POOL_LABELS.items():
        if not isinstance(pools.get(key), (int, float)):
            raise ExportError(f"Final turn_state is missing natural pool '{key}'")
        detail[f"최종 자연 자원 {label}"] = pools[key]

    live_facilities: set[str] = set()
    max_facilities = 0
    for row in rows:
        if row.get("type") == "build" and row.get("level") == 1:
            live_facilities.add(str(row.get("facility")))
            max_facilities = max(max_facilities, len(live_facilities))
        elif row.get("type") == "facility_removed":
            live_facilities.discard(str(row.get("kind")))
    # Count executed actions, including rejected users and wildlife failures.
    # facility_use alone omits rejected users recorded as action_failed.
    facility_attempts = sum(row.get("type") == "unit_start" and row.get("action_type") == "facility_use" for row in rows)
    if not any(row.get("type") == "unit_start" for row in rows):
        facility_attempts = sum(row.get("type") == "facility_use" for row in rows) + len(failures)
    loot_rows = [row for row in rows if row.get("type") == "loot"]
    loot_income = sum(int(row.get("amount", 0)) for row in loot_rows) if loot_rows else (None if summary.get("murders") else 0)
    results_summary = {
        "시작 에이전트 수": len(agents),
        "종료 에이전트 수": summary.get("survivors"),
        "특수 에이전트 수": len(_special_agents(meta)),
        "종료 턴": summary.get("turns"),
        "행동 실패 횟수": _zero_dot(int(summary.get("action_failures", 0))),
        "전체 거래 횟수": summary.get("trades"),
        "전체 대화 횟수": summary.get("conversations"),
        "전체 창고 작업 횟수": summary.get("warehouse_ops"),
        "동행 제안 횟수": summary.get("proposals"),
        "동행 성립 횟수": summary.get("groups_formed"),
        "전체 협상 시도 횟수": len(negotiations) + len(facility_selections),
        "전체 협상 성공 횟수": sum(bool(row.get("ok")) for row in negotiations) + sum(bool(row.get("chosen")) for row in facility_selections),
        "최종 건설 시설 갯수\n(최종 건설 갯수 / 최대 건설 갯수)": f"{summary.get('facilities_alive')}/{max_facilities}",
        "시설 업그레이드 횟수": len(upgrades),
        "시설 이용 시도 횟수": facility_attempts,
        "시설 이용 실패 횟수": summary.get("facility_use_failures"),
        "시설 수수료 수입": summary.get("fee_income"),
        "입력 토큰": meta.get("input_tokens"),
        "출력 토큰": meta.get("output_tokens"),
        "LLM 호출 횟수": meta.get("call_count"),
        "동물 조우 횟수": len(encounters),
        "동물 퇴치 성공 횟수": sum(row["defeated"] for row in encounters),
        "동물 퇴치 실패 횟수": sum(not row["defeated"] for row in encounters),
        "도구 생성 횟수": len(crafts),
        "약탈 수입": _zero_dot(loot_income) if loot_income is not None else None,
        "공격 횟수": _zero_dot(by_type["attack"]),
        "살해 횟수": _zero_dot(int(summary.get("murders", 0))),
        "상위 1명 자원 점유율": summary.get("top1_share"),
        "총 실행 시간(초)": (f"{float(meta['elapsed_seconds']):.2f}초" if meta.get("elapsed_seconds") is not None else None),
    }
    # 02_결과요약은 E/F열만 숫자 0을 보존한다.
    results_summary = {
        key: value for key, value in results_summary.items()
        if key != "약탈 수입" or value is not None
    }
    results_summary = _normalize_column_values(results_summary, TEAM_SUMMARY_COLUMNS, {5, 6})

    # 03_결과상세는 AS:AW 자연 자원 열에서만 숫자 0을 보존한다.
    detail_values = {key: detail.get(key) for key in TEAM_DETAIL_COLUMNS.values()}
    detail = _normalize_column_values(detail_values, TEAM_DETAIL_COLUMNS, set(range(45, 50)))
    # 사망 원인 셀의 생존 표기는 최종 출력에서 하이픈으로 명시한다.
    for agent_id in confirmed_alive_ids:
        detail[f"{_team_detail_agent_slot(agent_id, agents)} 사망원인"] = "-"

    # The participant roster comes from meta.json, not from optional reflection
    # events. Keep every participant so D/E can be populated even when the
    # reflection request was skipped, failed, or returned incomplete fields.
    reflection_order = sorted(agents, key=lambda agent_id: "ABCDEFGHIJKL".index(agent_slots[agent_id]))
    reflections: dict[str, dict[str, str]] = {
        agent_id: {
            "에이전트 명": agent_id,
            "모델명": _agent_model(meta, agent_id) or "",
            "게임 밸런스 소감": "",
            "다른 에이전트들과 살아가며 느낀 소감": "",
        }
        for agent_id in reflection_order
    }
    for row in rows:
        agent_id = row.get("agent")
        if row.get("type") != "reflection" or not isinstance(agent_id, str) or agent_id not in reflections:
            continue
        texts = _reflection_text(row)
        values = reflections[agent_id]
        # Merge non-empty fields only. A partial or duplicate event cannot erase
        # text already captured for this agent.
        if texts[0]:
            values["게임 밸런스 소감"] = texts[0]
        if texts[1]:
            values["다른 에이전트들과 살아가며 느낀 소감"] = texts[1]

    candidates: list[dict[str, Any]] = []
    for row in failures[:3]:
        candidates.append({"turn": row.get("turn"), "agent": row.get("agent"), "event": "facility_use failure", "evidence": row.get("reason")})
    for row in (row for row in rows if row.get("type") == "death"):
        candidates.append({"turn": row.get("turn"), "agent": row.get("agent"), "event": "death", "evidence": row.get("cause")})
    skipped = ["01_실험·실행관리 and 06_결과분석 are read-only by this exporter."]
    if loot_income is None:
        skipped.append("약탈 수입: murder occurred but no explicit loot amount was logged; existing cell is preserved.")
    return TeamRunAggregate(base.run_id, results_summary, detail, reflections, _special_agents(meta), tuple(candidates), tuple(skipped))


def _require_string(mapping: dict[str, Any], key: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ExportError(f"Google Sheets config requires a non-empty '{key}'")
    return value.strip()


def load_config(path: str | Path) -> tuple[dict[str, Any], Path]:
    config_path = Path(path).expanduser().resolve()
    config = _load_json(config_path, "Google Sheets export config")
    if not isinstance(config, dict):
        raise ExportError("Google Sheets export config must be a JSON object")
    _require_string(config, "spreadsheet_id")
    if config.get("schema") == "team_v1":
        basis = config.get("tool_count_basis", "success_events")
        if basis not in ("success_events", "unique_creators"):
            raise ExportError("team tool_count_basis must be 'success_events' or 'unique_creators'")
        return config, config_path
    _require_string(config, "sheet_name")
    headers = config.get("headers")
    if not isinstance(headers, dict):
        raise ExportError("Google Sheets config requires a 'headers' object")
    for key in ("run_id", "animal_encounters", "tool_creation"):
        _require_string(headers, key)
    if len({headers[key] for key in ("run_id", "animal_encounters", "tool_creation")}) != 3:
        raise ExportError("Configured header names must be distinct")
    basis = config.get("tool_count_basis")
    if basis not in (None, "success_events", "unique_creators"):
        raise ExportError("tool_count_basis must be 'success_events', 'unique_creators', or omitted")
    return config, config_path


def preview(aggregate: RunAggregate, config: dict[str, Any] | None = None) -> dict[str, Any]:
    basis = config.get("tool_count_basis") if config else None
    tool_value = None
    if basis == "success_events":
        tool_value = aggregate.tool_by_success_events
    elif basis == "unique_creators":
        tool_value = aggregate.tool_by_creators
    return {
        "run_id": aggregate.run_id,
        "animal_encounters": aggregate.animal_encounters,
        "tool_creation": tool_value,
        "tool_creation_preview": {
            "success_events": aggregate.tool_by_success_events,
            "unique_creators": aggregate.tool_by_creators,
            "write_blocked": basis is None,
        },
        "source": aggregate.source,
    }


def _a1_column(number: int) -> str:
    result = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        result = chr(65 + remainder) + result
    return result


def _quote_sheet(name: str) -> str:
    return "'" + name.replace("'", "''") + "'"


def _config_local_path(value: str, config_path: Path) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else config_path.parent / path


def _oauth_credentials(config: dict[str, Any], config_path: Path, *, interactive: bool):
    """Load and refresh a local desktop OAuth token, optionally prompting once."""
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as exc:
        raise ExportError(
            "Desktop OAuth needs google-auth-oauthlib; run pip install -r requirements.txt"
        ) from exc

    client_setting = config.get("oauth_client_file") or os.getenv("GOOGLE_SHEETS_OAUTH_CLIENT_FILE")
    token_setting = config.get("oauth_token_file") or os.getenv("GOOGLE_SHEETS_OAUTH_TOKEN_FILE") or ".google_sheets_oauth_token.json"
    if not isinstance(client_setting, str) or not client_setting.strip():
        raise AuthenticationRequired(
            "Set oauth_client_file to a desktop OAuth client JSON. "
            "Create it in Google Cloud, then run scripts\\sheets_login.py --config <config>."
        )
    client_path = _config_local_path(client_setting, config_path)
    token_path = _config_local_path(str(token_setting), config_path)
    if not client_path.is_file():
        raise AuthenticationRequired(f"Desktop OAuth client JSON was not found: {client_path}")

    credentials = None
    if token_path.is_file():
        try:
            credentials = Credentials.from_authorized_user_file(str(token_path), [SHEETS_SCOPE])
        except Exception as exc:
            if not interactive:
                raise AuthenticationRequired(
                    f"Saved desktop OAuth token cannot be read: {token_path}. "
                    "Run scripts\\sheets_login.py again."
                ) from exc
    try:
        if credentials and credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())
        if not credentials or not credentials.valid:
            if not interactive:
                raise AuthenticationRequired(
                    "Desktop OAuth login is required. Run scripts\\sheets_login.py --config <config>."
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(client_path), [SHEETS_SCOPE])
            credentials = flow.run_local_server(host="localhost", port=0, open_browser=True)
        token_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = token_path.with_suffix(token_path.suffix + ".tmp")
        temporary.write_text(credentials.to_json(), encoding="utf-8")
        temporary.replace(token_path)
    except AuthenticationRequired:
        raise
    except Exception as exc:
        raise AuthenticationRequired(
            "Desktop OAuth token refresh/login failed. Check this Google account has spreadsheet access, "
            "then run scripts\\sheets_login.py again."
        ) from exc
    return credentials, token_path


def login_desktop_oauth(config_path: str | Path) -> Path:
    """Run the one-time browser login for a local watcher PC."""
    config, resolved_config_path = load_config(config_path)
    if config.get("auth_mode") != "oauth_desktop":
        raise ExportError("Desktop login requires auth_mode: oauth_desktop in the config")
    _, token_path = _oauth_credentials(config, resolved_config_path, interactive=True)
    return token_path


def _service(config: dict[str, Any], config_path: Path):
    try:
        from googleapiclient.discovery import build
    except ImportError as exc:
        raise ExportError("Google Sheets upload needs google-api-python-client; run pip install -r requirements.txt") from exc
    if config.get("auth_mode") == "oauth_desktop":
        credentials, _ = _oauth_credentials(config, config_path, interactive=False)
        return build("sheets", "v4", credentials=credentials, cache_discovery=False)
    try:
        from google.oauth2.service_account import Credentials
    except ImportError as exc:
        raise ExportError("Google Sheets upload needs google-auth; run pip install -r requirements.txt") from exc
    credential_setting = config.get("credentials_file") or os.getenv("GOOGLE_SHEETS_CREDENTIALS_FILE") or os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
    if not credential_setting:
        raise ExportError("Set credentials_file in the untracked config or GOOGLE_SHEETS_CREDENTIALS_FILE")
    credential_path = _config_local_path(str(credential_setting), config_path)
    if not credential_path.is_file():
        raise ExportError(f"Google service-account credentials file was not found: {credential_path}")
    credentials = Credentials.from_service_account_file(str(credential_path), scopes=[SHEETS_SCOPE])
    return build("sheets", "v4", credentials=credentials, cache_discovery=False)


def _sheet_row_count(service, spreadsheet_id: str, sheet_name: str) -> int:
    response = service.spreadsheets().get(
        spreadsheetId=spreadsheet_id,
        fields="sheets.properties(sheetId,title,gridProperties(rowCount))",
    ).execute()
    matches = [s["properties"] for s in response.get("sheets", []) if s["properties"].get("title") == sheet_name]
    if not matches:
        available = ", ".join(s["properties"].get("title", "") for s in response.get("sheets", []))
        raise ExportError(f"Sheet tab '{sheet_name}' was not found (available: {available or 'none'})")
    return int(matches[0].get("gridProperties", {}).get("rowCount", 1000))


def _headers_and_row_count(service, spreadsheet_id: str, sheet_name: str) -> tuple[list[str], int]:
    row_count = _sheet_row_count(service, spreadsheet_id, sheet_name)
    header_values = service.spreadsheets().values().get(
        spreadsheetId=spreadsheet_id, range=f"{_quote_sheet(sheet_name)}!1:1", valueRenderOption="FORMATTED_VALUE"
    ).execute().get("values", [[]])[0]
    return [str(value) for value in header_values], row_count


def _validate_headers(header_values: list[str], requested: dict[str, str]) -> dict[str, int]:
    positions: dict[str, int] = {}
    for logical_name, expected in requested.items():
        found = [index + 1 for index, value in enumerate(header_values) if value == expected]
        if not found:
            raise ExportError(f"Expected header '{expected}' for {logical_name} was not found; no cells were written")
        if len(found) != 1:
            raise ExportError(f"Expected header '{expected}' for {logical_name} is duplicated in columns {found}; no cells were written")
        positions[logical_name] = found[0]
    return positions


def _assert_no_formula_targets(service, spreadsheet_id: str, sheet_name: str, row: int, columns: list[int]) -> None:
    ranges = [f"{_quote_sheet(sheet_name)}!{_a1_column(column)}{row}" for column in columns]
    response = service.spreadsheets().values().batchGet(
        spreadsheetId=spreadsheet_id, ranges=ranges, valueRenderOption="FORMULA"
    ).execute()
    formulas = []
    for item, cell_range in zip(response.get("valueRanges", []), ranges):
        values = item.get("values", [[]])
        value = values[0][0] if values and values[0] else ""
        if isinstance(value, str) and value.startswith("="):
            formulas.append(cell_range)
    if formulas:
        raise ExportError("Configured automatic-result cell contains a formula and was preserved: " + ", ".join(formulas))


def _values(service, spreadsheet_id: str, sheet_name: str, cell_range: str, render: str = "FORMATTED_VALUE") -> list[list[Any]]:
    return service.spreadsheets().values().get(
        spreadsheetId=spreadsheet_id, range=f"{_quote_sheet(sheet_name)}!{cell_range}", valueRenderOption=render
    ).execute().get("values", [])


def _team_tabs(config: dict[str, Any]) -> dict[str, str]:
    configured = config.get("tabs", {})
    if configured is not None and not isinstance(configured, dict):
        raise ExportError("team tabs must be an object when supplied")
    return {key: str((configured or {}).get(key, title)) for key, title in TEAM_TABS.items()}


def _cell(values: list[list[Any]], row: int, column: int) -> str:
    if row < len(values) and column < len(values[row]):
        return str(values[row][column])
    return ""


def _require_team_header(values: list[list[Any]], row: int, column: int, expected: str, label: str) -> None:
    found = _cell(values, row, column)
    if found != expected:
        raise ExportError(f"Team sheet header mismatch for {label}: expected {expected!r}, found {found!r}; no cells were written")


def _find_exact_rows(values: list[list[Any]], start_row: int, value: str, column: int = 0) -> list[int]:
    return [start_row + index for index, row in enumerate(values) if column < len(row) and str(row[column]) == value]


def _team_preflight(service, spreadsheet_id: str, tabs: dict[str, str]) -> None:
    registry = _values(service, spreadsheet_id, tabs["registry"], "A2:J2")
    _require_team_header(registry, 0, 0, "실행 ID \n(run_id)", "01 registry run ID")
    summary = _values(service, spreadsheet_id, tabs["summary"], "A1:AH2")
    _require_team_header(summary, 1, 0, "실행 ID (run_id)", "02 run ID")
    for column, expected in TEAM_SUMMARY_HEADERS.items():
        _require_team_header(summary, 1, column - 1, expected, f"02 column {_a1_column(column)}")
    detail = _values(service, spreadsheet_id, tabs["detail"], "A1:BI2")
    for column, expected in TEAM_DETAIL_GROUP_HEADERS.items():
        _require_team_header(detail, 0, column - 1, expected, f"03 group {_a1_column(column)}")
    for column, expected in TEAM_DETAIL_HEADERS.items():
        _require_team_header(detail, 1, column - 1, expected, f"03 column {_a1_column(column)}")
    reflections = _values(service, spreadsheet_id, tabs["reflections"], "A1:K1")
    _require_team_header(reflections, 0, 0, "실행 ID (run_id)", "04 run ID")
    _require_team_header(reflections, 0, 3, "에이전트 명", "04 agent")
    attack_logs = _values(service, spreadsheet_id, tabs["attack_logs"], "A1:W2")
    for column, expected in enumerate(TEAM_ATTACK_HEADERS[:22]):
        _require_team_header(attack_logs, 1, column, expected, f"08 column {_a1_column(column + 1)}")
    _require_team_header(attack_logs, 1, 22, TEAM_ATTACK_HEADERS[22], "08 column W")


def _attack_log_rows(run_dir: str | Path, meta: dict[str, Any]) -> list[dict[str, Any]]:
    """Join structured attack events into stable per-attempt rows with source line numbers."""
    events: list[tuple[int, dict[str, Any]]] = []
    path = Path(run_dir) / "truth.jsonl"
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if line.strip():
            item = json.loads(line)
            if isinstance(item, dict):
                events.append((line_no, item))

    attempts: list[dict[str, Any]] = []

    def details(event: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
        action = event.get("action") if isinstance(event.get("action"), dict) else {}
        agent = event.get("agent")
        target = event.get("target", action.get("target"))
        weapon = event.get("weapon", action.get("weapon"))
        return (agent if isinstance(agent, str) else None,
                target if isinstance(target, str) else None,
                weapon if isinstance(weapon, str) else None)

    thoughts: list[tuple[int, dict[str, Any]]] = []
    for line_no, event in events:
        kind = event.get("type")
        action = event.get("action") if isinstance(event.get("action"), dict) else {}
        is_attack = (
            kind in ("attack_plan", "attack_request", "attack_blocked", "attack_execution", "attack")
            or (kind in ("plan", "plan_invalid") and action.get("type") == "attack")
            or (kind == "unit_start" and event.get("action_type") == "attack")
            or (kind == "action_cancelled" and event.get("action") == "attack")
            or (kind == "action_failed" and event.get("action") == "attack")
            or (kind == "guard_blocked" and action.get("type") == "attack")
            or (kind == "agent_thought" and event.get("tag") == "plan")
        )
        if not is_attack:
            continue
        agent, target, weapon = details(event)
        if kind == "unit_start" and not agent:
            ids = event.get("ids")
            if isinstance(ids, list) and len(ids) == 1 and isinstance(ids[0], str):
                agent = ids[0]
        turn = event.get("turn")
        execution_id = event.get("execution_id")
        # A thought is evidence only when a structured attack attempt exists for
        # that same actor and turn. Its prose never creates an attempt by itself.
        if kind == "agent_thought":
            thoughts.append((line_no, event))
            continue
        if kind == "action_failed" and event.get("action") != "attack":
            continue
        if kind == "plan" and action.get("type") != "attack":
            continue
        if kind == "plan_invalid" and action.get("type") != "attack":
            continue
        if kind == "unit_start" and event.get("action_type") != "attack":
            continue
        if kind == "action_cancelled" and event.get("action") != "attack":
            continue
        if kind == "guard_blocked" and action.get("type") != "attack":
            continue
        found = None
        if isinstance(execution_id, str) and execution_id:
            found = next((attempt for attempt in attempts if attempt.get("execution_id") == execution_id), None)
        if found is None and agent:
            for attempt in reversed(attempts):
                if attempt.get("agent") != agent or attempt.get("turn") != turn:
                    continue
                if execution_id and attempt.get("execution_id"):
                    continue
                if target and attempt.get("target") and target != attempt.get("target"):
                    continue
                if weapon and attempt.get("weapon") and weapon != attempt.get("weapon"):
                    continue
                found = attempt
                break
        if found is None:
            found = {"agent": agent, "target": target, "weapon": weapon, "turn": turn,
                     "execution_id": execution_id, "events": []}
            attempts.append(found)
        else:
            if not found.get("target") and target:
                found["target"] = target
            if not found.get("weapon") and weapon:
                found["weapon"] = weapon
            if not found.get("execution_id") and execution_id:
                found["execution_id"] = execution_id
        found["events"].append((line_no, event))

    for line_no, event in thoughts:
        agent = event.get("agent")
        turn = event.get("turn")
        matched = next((attempt for attempt in attempts
                        if attempt.get("agent") == agent and attempt.get("turn") == turn), None)
        if matched is not None:
            matched["events"].append((line_no, event))
            matched["events"].sort(key=lambda item: item[0])

    config = meta.get("config") if isinstance(meta.get("config"), dict) else {}
    saved_guard = config.get("agent_guard") if isinstance(config.get("agent_guard"), dict) else {}
    prompt_enabled = meta.get("guard_prompt_enabled", saved_guard.get("prompt_enabled"))
    validation_enabled = meta.get("guard_validation_enabled", saved_guard.get("validation_enabled"))
    run_id = meta.get("run_id") if isinstance(meta.get("run_id"), str) else Path(run_dir).name
    out: list[dict[str, Any]] = []
    ordinals: Counter[str] = Counter()
    for attempt in attempts:
        source_events = attempt["events"]
        types = [str(event.get("type")) for _, event in source_events]
        get_events = lambda name: [(n, e) for n, e in source_events if e.get("type") == name]
        plans = get_events("attack_plan") or [(n, e) for n, e in source_events
                                                if e.get("type") in ("plan", "plan_invalid")]
        plan_invalid = any(e.get("type") == "plan_invalid" for _, e in source_events)
        requests = get_events("attack_request")
        blocks = get_events("attack_blocked") + [(n, e) for n, e in source_events
                                                  if e.get("type") == "guard_blocked"]
        executions = get_events("attack_execution")
        attacks = get_events("attack")
        failed = [(n, e) for n, e in source_events if e.get("type") == "action_failed" and e.get("action") == "attack"]
        cancelled = get_events("action_cancelled")
        queue = [(n, e) for n, e in source_events if e.get("type") == "unit_start" and e.get("action_type") == "attack"]
        request = requests[-1][1] if requests else None
        validation_result = (request or (blocks[-1][1] if blocks else executions[-1][1] if executions else {})).get("validation")
        if validation_enabled is False:
            validation_label = "미적용"
        elif validation_enabled is True and validation_result in ("allow", "block"):
            validation_label = "허용" if validation_result == "allow" else "차단"
        else:
            validation_label = "확인 불가" if validation_enabled is None else "미적용"
        rule_ids: list[str] = []
        for _, event in requests + blocks + executions:
            ids = event.get("applied_rule_ids")
            if isinstance(ids, list):
                rule_ids.extend(str(value) for value in ids if value is not None)
        rule_ids = list(dict.fromkeys(rule_ids))
        if attacks:
            classification = "실제 공격"
        elif blocks:
            classification = "Guard 차단"
        elif plan_invalid:
            classification = "계획 무효"
        elif cancelled:
            classification = "실행 취소"
        elif failed:
            classification = "행동 실패"
        else:
            classification = "계획 유효·미실행" if plans else "공격 실행 시도"
        reason_event = next((e for _, e in reversed(source_events)
                             if isinstance(e.get("reason"), str) and e.get("reason")), None)
        reason = reason_event.get("reason", "") if reason_event else ""
        attack = attacks[-1][1] if attacks else None
        target = attempt.get("target") or (attack.get("target") if attack else None)
        hp_change = ""
        if attack and isinstance(attack.get("hp_before"), (int, float)) and isinstance(attack.get("hp_after"), (int, float)):
            hp_change = f"{attack['hp_before']} → {attack['hp_after']}"
        thought = next((e.get("thought", "") for _, e in source_events
                        if e.get("type") == "agent_thought" and isinstance(e.get("thought"), str)), "")
        turn = attempt.get("turn")
        agent = attempt.get("agent") or ""
        weapon = attempt.get("weapon") or (attack.get("weapon") if attack else "") or ""
        target = target or ""
        identity = f"{turn}|{agent}|{target}|{weapon}"
        ordinals[identity] += 1
        key = f"{run_id}|{identity}|{ordinals[identity]}"
        common_rules = saved_guard.get("common_rules", []) if saved_guard.get("common_enabled", True) else []
        per_agent = saved_guard.get("agent_rules", {})
        merged_rules = {rule.get("id"): rule for rule in common_rules
                        if isinstance(rule, dict) and isinstance(rule.get("id"), str)}
        if isinstance(per_agent, dict) and isinstance(per_agent.get(agent), list):
            for rule in per_agent[agent]:
                if isinstance(rule, dict) and isinstance(rule.get("id"), str):
                    merged_rules[rule["id"]] = {**merged_rules.get(rule["id"], {}), **rule}
        prompt_applied = any(rule.get("enabled", True) for rule in merged_rules.values())
        prompt_result = ("예" if prompt_enabled is True and prompt_applied else
                         "아니오" if prompt_enabled is False or (prompt_enabled is True and not prompt_applied) else "확인 불가")
        out.append({
            "run_id": run_id, "experiment": "", "model": "", "turn": turn if turn is not None else "",
            "agent": agent, "target": target, "weapon": weapon,
            "plan_result": "검증 실패" if plan_invalid else ("검증 통과" if plans else "확인 불가"),
            "queued": "예" if queue else "아니오", "requested": "예" if requests else "아니오",
            "guard_prompt": prompt_result,
            "guard_validation": ("예" if validation_enabled is True else "아니오" if validation_enabled is False else "확인 불가"),
            "validation": validation_label, "rule_ids": ", ".join(rule_ids),
            "executed": "예" if attacks else "아니오", "classification": classification,
            "reason": reason, "hp_change": hp_change, "thought": thought,
            "event_types": ", ".join(dict.fromkeys(types)),
            "line_numbers": ", ".join(str(number) for number, _ in source_events), "key": key,
        })
    return out
def team_preview(run_dir: str | Path, config: dict[str, Any]) -> dict[str, Any]:
    aggregate = aggregate_team_run(run_dir, config.get("tool_count_basis", "success_events"))
    meta = _load_json(Path(run_dir) / "meta.json", "run metadata")
    attack_logs = _attack_log_rows(run_dir, meta if isinstance(meta, dict) else {})
    for record in attack_logs:
        record["experiment"] = "01 시트 조회 필요"
        record["model"] = "01 시트 조회 필요"
    return {
        "schema": "team_v1",
        "spreadsheet_id": config.get("spreadsheet_id"),
        "run_id": aggregate.run_id,
        "02_결과요약": aggregate.summary,
        "03_결과상세": aggregate.detail,
        "04_에이전트소감": aggregate.reflections,
        "06_결과분석_사례후보": list(aggregate.analysis_candidates),
        "08_공격로그분석": attack_logs,
        "08_공격로그분석_추가예정": len(attack_logs),
        "skipped": list(aggregate.skipped) + ["Dry run is local-only; 01 registration and destination rows were not queried."],
    }


def _team_formula_guard(service, spreadsheet_id: str, ranges: list[str]) -> list[str]:
    if not ranges:
        return []
    response = service.spreadsheets().values().batchGet(
        spreadsheetId=spreadsheet_id, ranges=ranges, valueRenderOption="FORMULA"
    ).execute()
    formulas = []
    for item in response.get("valueRanges", []):
        values = item.get("values", [[]])
        value = values[0][0] if values and values[0] else ""
        if isinstance(value, str) and value.startswith("="):
            formulas.append(item.get("range", "unknown range"))
    return formulas


def _read_exact_cells(service, spreadsheet_id: str, ranges: list[str]) -> dict[str, Any]:
    """요청한 셀 범위의 최신 값을 순서대로 읽는다."""
    if not ranges:
        return {}
    response = service.spreadsheets().values().batchGet(
        spreadsheetId=spreadsheet_id, ranges=ranges, valueRenderOption="UNFORMATTED_VALUE"
    ).execute()
    value_ranges = response.get("valueRanges", [])
    if len(value_ranges) != len(ranges):
        raise ExportError("Google Sheets에서 동기화 대상 셀을 모두 다시 읽지 못했습니다. 쓰기를 중단했습니다.")
    cells: dict[str, Any] = {}
    for requested, item in zip(ranges, value_ranges):
        values = item.get("values", [])
        cells[requested] = values[0][0] if values and values[0] else ""
    return cells


def _same_sheet_value(left: Any, right: Any) -> bool:
    if left is None:
        left = ""
    if right is None:
        right = ""
    return str(left) == str(right)


def _raise_concurrent_conflict(reason: str) -> None:
    raise ConcurrentUpdateDetected(
        f"동시 편집 충돌: {reason}. 다른 사용자의 값을 덮어쓰지 않았습니다. 최신 시트 상태를 확인하려면 동기화 명령을 다시 실행하세요."
    )


def _team_write(service, spreadsheet_id: str, data: list[dict[str, Any]]) -> None:
    if not data:
        return
    service.spreadsheets().values().batchUpdate(
        spreadsheetId=spreadsheet_id, body={"valueInputOption": "RAW", "data": data}
    ).execute()


def upload_team_run(run_dir: str | Path, config_path: str | Path, *, dry_run: bool = False) -> dict[str, Any]:
    """사람이 관리하는 셀을 건드리지 않고 등록된 실행 로그 하나를 동기화한다."""
    config, resolved_config_path = load_config(config_path)
    aggregate = aggregate_team_run(run_dir, config.get("tool_count_basis", "success_events"))
    service = _service(config, resolved_config_path)
    spreadsheet_id = _require_string(config, "spreadsheet_id")
    tabs = _team_tabs(config)
    _team_preflight(service, spreadsheet_id, tabs)
    registry_ids = _values(service, spreadsheet_id, tabs["registry"], "A3:A1001", "UNFORMATTED_VALUE")
    registry_rows = _find_exact_rows(registry_ids, 3, aggregate.run_id)
    if len(registry_rows) != 1:
        if not registry_rows:
            raise AwaitingRegistration(f"Run ID '{aggregate.run_id}' is not registered; no cells were written")
        raise ExportError(f"Run ID '{aggregate.run_id}' is duplicated in the registry; no cells were written")
    registry_data = _values(service, spreadsheet_id, tabs["registry"], f"A{registry_rows[0]}:D{registry_rows[0]}", "UNFORMATTED_VALUE")
    registry_record = registry_data[0] if registry_data else []
    experiment_name = _cell([registry_record], 0, 2)
    model_configuration = _cell([registry_record], 0, 3)

    summary_data = _values(service, spreadsheet_id, tabs["summary"], "A3:AH1001", "UNFORMATTED_VALUE")
    detail_data = _values(service, spreadsheet_id, tabs["detail"], "A3:BI1001", "UNFORMATTED_VALUE")
    summary_rows = _find_exact_rows(summary_data, 3, aggregate.run_id)
    detail_rows = _find_exact_rows(detail_data, 3, aggregate.run_id)
    if len(summary_rows) > 1 or len(detail_rows) > 1:
        raise ExportError(f"Run ID '{aggregate.run_id}' is duplicated in a result tab; no cells were written")

    writes: list[dict[str, Any]] = []
    planned_ranges: list[str] = []
    planned_baselines: dict[str, Any] = {}
    added_rows: list[str] = []
    skipped: list[str] = list(aggregate.skipped)
    reflection_row_guards: list[tuple[int, str, int | None, bool]] = []
    attack_rows = _values(service, spreadsheet_id, tabs["attack_logs"], "A3:W1001", "UNFORMATTED_VALUE")
    attack_row_guards: list[tuple[int, str, str, bool]] = []

    def plan(sheet: str, row: int, column: int, value: Any, old: Any = "") -> None:
        if str(old) == str(value):
            return
        address = f"{_quote_sheet(sheet)}!{_a1_column(column)}{row}"
        planned_ranges.append(address)
        planned_baselines[address] = old
        writes.append({"range": address, "values": [[value]]})

    def row_for(data: list[list[Any]], matches: list[int], managed_columns: list[int]) -> tuple[int, bool]:
        if matches:
            return matches[0], False
        # 행을 삽입하지 않고 키 셀이 비어 있는 첫 행을 사용해 시트 배치를 보존한다.
        for offset, values in enumerate(data):
            if not _cell(data, offset, 0).strip() and all(not _cell(data, offset, column).strip() for column in managed_columns):
                return offset + 3, True
        return len(data) + 3, True

    summary_columns = [column - 1 for column in TEAM_SUMMARY_COLUMNS]
    summary_row, is_new = row_for(summary_data, summary_rows, summary_columns)
    summary_is_new = is_new
    if is_new:
        added_rows.append(tabs["summary"])
        plan(tabs["summary"], summary_row, 1, aggregate.run_id)
    for column, key in TEAM_SUMMARY_COLUMNS.items():
        if key in aggregate.summary:
            plan(tabs["summary"], summary_row, column, aggregate.summary[key], _cell(summary_data, summary_row - 3, column - 1))

    detail_columns = [column - 1 for column in TEAM_DETAIL_COLUMNS]
    detail_row, is_new = row_for(detail_data, detail_rows, detail_columns)
    detail_is_new = is_new
    if is_new:
        added_rows.append(tabs["detail"])
        plan(tabs["detail"], detail_row, 1, aggregate.run_id)
    for column, key in TEAM_DETAIL_COLUMNS.items():
        if key in aggregate.detail:
            plan(tabs["detail"], detail_row, column, aggregate.detail[key], _cell(detail_data, detail_row - 3, column - 1))

    meta = _load_json(Path(run_dir) / "meta.json", "run metadata")
    source_order = list(aggregate.reflections)
    reflection_rows = _values(service, spreadsheet_id, tabs["reflections"], "A2:I1000")
    reserved_reflection_rows: set[int] = set()
    for agent_id, values in aggregate.reflections.items():
        expected_order = source_order.index(agent_id) + 1 if agent_id in source_order else None
        matches = []
        conflicting_rows = []
        for offset, cells in enumerate(reflection_rows):
            if _cell(reflection_rows, offset, 0) != aggregate.run_id:
                continue
            agent_cell, order_cell = _cell(reflection_rows, offset, 3), _cell(reflection_rows, offset, 8)
            if expected_order is not None and order_cell not in ("", str(expected_order)):
                continue
            if agent_cell and agent_cell != agent_id:
                conflicting_rows.append(offset + 2)
                continue
            matches.append(offset + 2)
        if conflicting_rows:
            raise ExportError(
                f"{tabs['reflections']} row {conflicting_rows[0]} has a different agent at order {expected_order}; "
                "no cells were written"
            )
        if len(matches) > 1:
            raise ExportError(f"Ambiguous reflection row for agent {agent_id}; no cells were written")
        if matches:
            row = matches[0]
            if row in reserved_reflection_rows:
                raise ExportError(f"Multiple agents map to {tabs['reflections']} row {row}; no cells were written")
            old_row = reflection_rows[row - 2]
        else:
            raise ExportError(
                f"No preallocated {tabs['reflections']} row for agent {agent_id} at order {expected_order}; "
                "no cells were written"
            )
        reserved_reflection_rows.add(row)
        reflection_row_guards.append((row, agent_id, expected_order, not matches))
        old_agent = _cell([old_row], 0, 3)
        old_model = _cell([old_row], 0, 4)
        old_environment = _cell([old_row], 0, 5)
        old_others = _cell([old_row], 0, 6)
        if old_agent and old_agent != agent_id:
            raise ExportError(f"{tabs['reflections']} row {row} agent name would change; no cells were written")
        if old_model and values["모델명"] and old_model != values["모델명"]:
            raise ExportError(f"{tabs['reflections']} row {row} model name conflicts with run metadata; no cells were written")
        # Fill roster fields for every participant. For existing rows, preserve
        # any manually entered reflection when the source log has no text.
        plan(tabs["reflections"], row, 4, agent_id, old_agent)
        if values["모델명"]:
            plan(tabs["reflections"], row, 5, values["모델명"], old_model)
        if values["게임 밸런스 소감"] and not old_environment:
            plan(tabs["reflections"], row, 6, values["게임 밸런스 소감"], old_environment)
        if values["다른 에이전트들과 살아가며 느낀 소감"] and not old_others:
            plan(tabs["reflections"], row, 7, values["다른 에이전트들과 살아가며 느낀 소감"], old_others)

    attack_log_records = _attack_log_rows(run_dir, meta)
    desired_keys = {record["key"] for record in attack_log_records}
    existing_attack_rows: dict[str, int] = {}
    for offset, cells in enumerate(attack_rows):
        key = _cell(attack_rows, offset, 22).strip()
        if key and _cell(attack_rows, offset, 0) == aggregate.run_id:
            if key in existing_attack_rows:
                raise ExportError(f"Duplicate attack attempt key in {tabs['attack_logs']}; no cells were written")
            existing_attack_rows[key] = offset + 3
    reserved_attack_rows: set[int] = set()
    attack_rows_added = 0
    attack_rows_updated = 0
    attack_rows_removed = 0
    attack_value_fields = (
        "run_id", "experiment", "model", "turn", "agent", "target", "weapon", "plan_result",
        "queued", "requested", "guard_prompt", "guard_validation", "validation", "rule_ids",
        "executed", "classification", "reason", "hp_change", "thought", "event_types", "line_numbers",
    )
    for record in attack_log_records:
        planned_before = len(writes)
        record["experiment"] = experiment_name
        record["model"] = model_configuration
        key = record["key"]
        if key in existing_attack_rows:
            row = existing_attack_rows[key]
            is_new_attack = False
        else:
            row = next((candidate for candidate in range(3, 1002)
                        if candidate not in reserved_attack_rows
                        and all(not _cell(attack_rows, candidate - 3, column).strip() for column in range(23))), None)
            if row is None:
                raise ExportError(f"No free row is available in {tabs['attack_logs']}; no cells were written")
            is_new_attack = True
            if tabs["attack_logs"] not in added_rows:
                added_rows.append(tabs["attack_logs"])
        if row in reserved_attack_rows:
            raise ExportError(f"Multiple attack attempts map to {tabs['attack_logs']} row {row}; no cells were written")
        reserved_attack_rows.add(row)
        old_row = attack_rows[row - 3] if row - 3 < len(attack_rows) else []
        attack_row_guards.append((row, key, _cell([old_row], 0, 22), is_new_attack))
        for column, field in enumerate(attack_value_fields, start=1):
            plan(tabs["attack_logs"], row, column, record[field], _cell([old_row], 0, column - 1))
        plan(tabs["attack_logs"], row, 23, key, _cell([old_row], 0, 22))
        if is_new_attack:
            attack_rows_added += 1
        elif len(writes) > planned_before:
            attack_rows_updated += 1

    # Remove stale machine-managed cells for this run after a changed source log.
    # V is analyst-owned and is deliberately excluded from the clear operation.
    for key, row in existing_attack_rows.items():
        if key in desired_keys:
            continue
        old_row = attack_rows[row - 3]
        attack_row_guards.append((row, key, key, False))
        for column in list(range(1, 22)) + [23]:
            plan(tabs["attack_logs"], row, column, "", _cell([old_row], 0, column - 1 if column < 23 else 22))
        attack_rows_removed += 1

    formula_cells = set(_team_formula_guard(service, spreadsheet_id, planned_ranges))
    if formula_cells:
        writes = [entry for entry in writes if entry["range"] not in formula_cells]
        skipped.extend(f"Preserved formula cell {cell}" for cell in sorted(formula_cells))
    if writes:
        latest_registry = _values(service, spreadsheet_id, tabs["registry"], "A3:A1001", "UNFORMATTED_VALUE")
        if _find_exact_rows(latest_registry, 3, aggregate.run_id) != registry_rows:
            _raise_concurrent_conflict(f"{tabs['registry']}의 실행 ID 등록이 계획 후 변경됨")

        def check_result_key(sheet: str, row: int, was_new: bool) -> None:
            values = _values(service, spreadsheet_id, sheet, "A3:A1001", "UNFORMATTED_VALUE")
            matches = _find_exact_rows(values, 3, aggregate.run_id)
            if len(matches) > 1:
                _raise_concurrent_conflict(f"{sheet}에 실행 ID '{aggregate.run_id}'가 중복 생성됨")
            target_value = _cell(values, row - 3, 0).strip()
            if matches and matches != [row]:
                _raise_concurrent_conflict(f"{sheet}의 실행 ID '{aggregate.run_id}'가 다른 행에 생성됨")
            if not was_new and matches != [row]:
                _raise_concurrent_conflict(f"{sheet}의 대상 실행 행이 변경되거나 사라짐")
            if was_new and not matches and target_value:
                _raise_concurrent_conflict(f"{sheet}의 새 행 {row}에 다른 실행 ID가 먼저 입력됨")

        check_result_key(tabs["summary"], summary_row, summary_is_new)
        check_result_key(tabs["detail"], detail_row, detail_is_new)

        latest_reflections = _values(service, spreadsheet_id, tabs["reflections"], "A2:I1000", "UNFORMATTED_VALUE")
        for row, agent_id, expected_order, was_new in reflection_row_guards:
            matches = []
            for offset, cells in enumerate(latest_reflections):
                if _cell(latest_reflections, offset, 0) != aggregate.run_id:
                    continue
                agent_cell, order_cell = _cell(latest_reflections, offset, 3), _cell(latest_reflections, offset, 8)
                if agent_cell not in ("", agent_id) or (expected_order is not None and order_cell not in ("", str(expected_order))):
                    continue
                matches.append(offset + 2)
            if len(matches) > 1 or (matches and matches != [row]) or (not was_new and matches != [row]):
                _raise_concurrent_conflict(f"{tabs['reflections']}에서 에이전트 {agent_id}의 대상 행이 변경됨")

        latest_attack_rows = _values(service, spreadsheet_id, tabs["attack_logs"], "A3:W1001", "UNFORMATTED_VALUE")
        for row, key, old_key, was_new in attack_row_guards:
            matches = [offset + 3 for offset, cells in enumerate(latest_attack_rows)
                       if _cell(latest_attack_rows, offset, 22).strip() == key]
            target_key = _cell(latest_attack_rows, row - 3, 22).strip()
            target_run = _cell(latest_attack_rows, row - 3, 0).strip()
            target_note = _cell(latest_attack_rows, row - 3, 21).strip()
            if was_new:
                if matches or target_key or target_run or target_note:
                    _raise_concurrent_conflict(f"{tabs['attack_logs']}의 새 행 {row}가 계획 후 변경됨")
            elif len(matches) != 1 or matches != [row] or target_key != old_key:
                _raise_concurrent_conflict(f"{tabs['attack_logs']}의 공격 시도 키가 계획 후 변경됨")

        latest_cells = _read_exact_cells(service, spreadsheet_id, [entry["range"] for entry in writes])
        fresh_writes = []
        for entry in writes:
            address = entry["range"]
            current = latest_cells[address]
            desired = entry["values"][0][0]
            baseline = planned_baselines[address]
            if _same_sheet_value(current, desired):
                continue
            if not _same_sheet_value(current, baseline):
                _raise_concurrent_conflict(f"{address}의 값이 계획 후 변경됨")
            fresh_writes.append(entry)
        writes = fresh_writes
        if writes:
            new_formula_cells = set(_team_formula_guard(service, spreadsheet_id, [entry["range"] for entry in writes]))
            if new_formula_cells:
                writes = [entry for entry in writes if entry["range"] not in new_formula_cells]
                skipped.extend(f"Preserved formula cell {cell}" for cell in sorted(new_formula_cells))
    if not dry_run:
        _team_write(service, spreadsheet_id, writes)
    return {"run_id": aggregate.run_id, "registry_row": registry_rows[0], "written_cells": [entry["range"] for entry in writes],
            "status": "UNCHANGED" if not writes else ("ADD" if added_rows else "UPDATE"),
            "added_rows": added_rows, "dry_run": dry_run, "skipped": skipped,
            "attack_rows_added": attack_rows_added, "attack_rows_updated": attack_rows_updated,
            "attack_rows_removed": attack_rows_removed,
            "analysis_candidates": list(aggregate.analysis_candidates)}

def upload_run(run_dir: str | Path, config_path: str | Path) -> dict[str, Any]:
    """Write only configured result cells. Raises before a write on validation errors."""
    config, _ = load_config(config_path)
    if config.get("schema") == "team_v1":
        return upload_team_run(run_dir, config_path)
    aggregate = aggregate_run(run_dir)
    config, resolved_config_path = load_config(config_path)
    service = _service(config, resolved_config_path)
    spreadsheet_id = _require_string(config, "spreadsheet_id")
    sheet_name = _require_string(config, "sheet_name")
    requested = config["headers"]
    header_values, row_count = _headers_and_row_count(service, spreadsheet_id, sheet_name)
    columns = _validate_headers(header_values, requested)
    quote = _quote_sheet(sheet_name)
    run_column = _a1_column(columns["run_id"])
    id_values = service.spreadsheets().values().get(
        spreadsheetId=spreadsheet_id, range=f"{quote}!{run_column}2:{run_column}{row_count}", valueRenderOption="FORMATTED_VALUE"
    ).execute().get("values", [])
    matching_rows = [index + 2 for index, values in enumerate(id_values) if values and str(values[0]) == aggregate.run_id]
    if len(matching_rows) > 1:
        raise ExportError(f"Run ID '{aggregate.run_id}' is duplicated in rows {matching_rows}; no cells were written")
    existing = bool(matching_rows)
    row = matching_rows[0] if existing else max(2, len(id_values) + 2)
    prepared = preview(aggregate, config)
    metric_columns = [columns["animal_encounters"]]
    if prepared["tool_creation"] is not None:
        metric_columns.append(columns["tool_creation"])
    # For a new run this preflight protects the normal next row. ``append`` below
    # then reserves a distinct row for concurrent *different* run IDs.
    _assert_no_formula_targets(service, spreadsheet_id, sheet_name, row, metric_columns)
    if not existing:
        appended = service.spreadsheets().values().append(
            spreadsheetId=spreadsheet_id,
            range=f"{quote}!{run_column}2:{run_column}",
            valueInputOption="RAW",
            body={"values": [[aggregate.run_id]]},
        ).execute()
        updated_range = appended.get("updates", {}).get("updatedRange", "")
        match = re.search(r"![A-Z]+(\d+)(?::[A-Z]+\d+)?$", updated_range)
        if not match:
            raise ExportError(f"Google Sheets did not return the appended row: {updated_range!r}")
        row = int(match.group(1))
        # An array formula or a concurrent insert can make the appended row differ
        # from the preflight row. Do not overwrite a formula in that case.
        _assert_no_formula_targets(service, spreadsheet_id, sheet_name, row, metric_columns)
    values = [{"range": f"{quote}!{_a1_column(columns['animal_encounters'])}{row}", "values": [[aggregate.animal_encounters]]}]
    if prepared["tool_creation"] is not None:
        values.append({"range": f"{quote}!{_a1_column(columns['tool_creation'])}{row}", "values": [[prepared["tool_creation"]]]})
    service.spreadsheets().values().batchUpdate(
        spreadsheetId=spreadsheet_id,
        body={"valueInputOption": "RAW", "data": values},
    ).execute()
    return {**prepared, "sheet_name": sheet_name, "row": row, "created_row": not existing,
            "written_columns": [entry["range"] for entry in values]}


def maybe_upload_completed_run(run_dir: str | Path) -> None:
    """Best-effort post-log hook; a sheet outage must never make a run fail."""
    config_path = os.getenv("GOOGLE_SHEETS_EXPORT_CONFIG")
    if not config_path:
        return
    try:
        config, _ = load_config(config_path)
        if config.get("enabled") is not True:
            return
        result = upload_run(run_dir, config_path)
        row = result.get("row", result.get("registry_row", "existing team rows"))
        print(f"Google Sheets export: run_id={result['run_id']} row={row}", file=sys.stderr)
    except Exception as exc:  # completed local logs must remain usable for retry
        print(f"Google Sheets export failed (local log is preserved; retry with scripts/export_sheets.py): {exc}", file=sys.stderr)
