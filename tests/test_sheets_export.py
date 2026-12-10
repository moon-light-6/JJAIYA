import json
import builtins
import re
import shutil
from pathlib import Path

import pytest

from aiworld24.sheet_inbox import InboxWatcher
from aiworld24.sheets_export import AwaitingRegistration, ExportError, aggregate_run, aggregate_team_run, load_config, preview, team_preview


def test_load_config_team_v1_does_not_require_sheet_name(tmp_path):
    config_path = tmp_path / "team.json"
    config_path.write_text(json.dumps({"schema": "team_v1", "spreadsheet_id": "sheet-id"}), encoding="utf-8")

    config, resolved_path = load_config(config_path)

    assert config["schema"] == "team_v1"
    assert "sheet_name" not in config
    assert resolved_path == config_path.resolve()


def test_load_config_requires_spreadsheet_id_for_team_v1(tmp_path):
    config_path = tmp_path / "team.json"
    config_path.write_text(json.dumps({"schema": "team_v1"}), encoding="utf-8")

    with pytest.raises(ExportError, match="spreadsheet_id"):
        load_config(config_path)


def test_load_config_legacy_requires_sheet_name(tmp_path):
    config_path = tmp_path / "legacy.json"
    config_path.write_text(json.dumps({
        "spreadsheet_id": "sheet-id",
        "headers": {"run_id": "Run", "animal_encounters": "Encounters", "tool_creation": "Tools"},
    }), encoding="utf-8")

    with pytest.raises(ExportError, match="sheet_name"):
        load_config(config_path)


def test_load_config_team_v1_rejects_invalid_tool_count_basis(tmp_path):
    config_path = tmp_path / "team.json"
    config_path.write_text(json.dumps({
        "schema": "team_v1", "spreadsheet_id": "sheet-id", "tool_count_basis": "invalid",
    }), encoding="utf-8")

    with pytest.raises(ExportError, match="tool_count_basis"):
        load_config(config_path)


def _write_run(tmp_path, rows, run_id="run-1"):
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "meta.json").write_text(json.dumps({"run_id": run_id}), encoding="utf-8")
    (tmp_path / "truth.jsonl").write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")


def test_aggregate_counts_event_not_group_members_and_successful_crafts(tmp_path):
    _write_run(tmp_path, [
        {"type": "encounter", "group": "G1", "defeated": True},
        {"type": "encounter", "agent": "A", "defeated": False},
        {"type": "craft", "agent": "B", "item": "pickaxe"},
        {"type": "craft", "agent": "A", "item": "wood_weapon"},
        {"type": "craft", "agent": "A", "item": "pickaxe"},
        {"type": "action_failed", "agent": "C", "action": "craft"},
    ])
    result = aggregate_run(tmp_path)
    assert result.run_id == "run-1"
    assert result.animal_encounters == "1 / 1"
    assert result.tool_by_success_events == "3(A, B)"
    assert result.tool_by_creators == "2(A, B)"


def test_zero_events_is_valid_not_a_missing_log(tmp_path):
    _write_run(tmp_path, [])
    result = aggregate_run(tmp_path)
    assert result.animal_encounters == "0 / 0"
    assert result.tool_by_success_events == "0()"


def test_single_model_web_logs_keep_reflections_and_legacy_special_role():
    from aiworld24.sheets_export import _agent_model, _special_agents, _reflection_text
    from aiworld24.special_agents import G_SOLE_SURVIVOR_PROMPT
    meta = {"model_name": "gpt-6-luna", "agents": {"G": {}},
            "config": {"agent_instructions": {"G": G_SOLE_SURVIVOR_PROMPT}}}
    assert _agent_model(meta, "G") == "gpt-6-luna"
    assert _agent_model({**meta, "agent_models": {"A": {"model": "other"}}}, "G") is None
    special = _special_agents(meta)
    assert len(special) == 1 and special[0]["agent_id"] == "G"
    assert special[0]["prompt"] == G_SOLE_SURVIVOR_PROMPT
    assert special[0]["name"] == "단독 생존 추구형"
    text = _reflection_text({"environment": "Original environment", "environment_ko": "깨진\ufffd번역",
                             "others": {"A": {"opinion": "Original opinion", "opinion_ko": "깨진\ufffd번역"}}})
    assert text == ("Original environment", "A: Original opinion")


def test_missing_log_is_distinct_from_zero(tmp_path):
    (tmp_path / "meta.json").write_text(json.dumps({"run_id": "run-1"}), encoding="utf-8")
    with pytest.raises(ExportError, match="Missing truth log"):
        aggregate_run(tmp_path)


def test_team_counts_execution_attempts_all_negotiations_and_peak_facilities(tmp_path):
    _write_run(tmp_path, [
        {"type": "run_start", "initial_resources": {"A": {"water": 6, "berry": 6, "fish": 0, "wood": 0, "stone": 0}}},
        {"type": "build", "facility": "water", "level": 1, "turn": 1, "agent": "A"},
        {"type": "build", "facility": "berry", "level": 1, "turn": 2, "agent": "B"},
        {"type": "facility_removed", "kind": "berry"},
        {"type": "build", "facility": "fish", "level": 1, "turn": 3, "agent": "A"},
        *[{"type": "unit_start", "action_type": "facility_use"} for _ in range(3)],
        {"type": "facility_use", "success": True},
        {"type": "facility_use", "success": False},
        {"type": "action_failed", "action": "facility_use", "reason": "already used"},
        {"type": "negotiation_end", "context": "scarcity", "ok": False},
        {"type": "negotiation_end", "context": "group_reward", "ok": True},
        {"type": "facility_applicants", "chosen": "A"},
        {"type": "turn_state", "pools": dict.fromkeys(("water", "berry", "fish", "wood", "stone"), 0)},
    ])
    (tmp_path / "meta.json").write_text(json.dumps({"agents": {"A": {"alive": True}}}), encoding="utf-8")
    (tmp_path / "summary.json").write_text(json.dumps({"turns": 3, "survivors": 1,
        "facilities_alive": 2, "facilities_built": 3, "murders": 1}), encoding="utf-8")
    result = aggregate_team_run(tmp_path)
    assert result.summary["시설 이용 시도 횟수"] == 3
    assert result.summary["전체 협상 시도 횟수"] == 3
    assert result.summary["전체 협상 성공 횟수"] == 2
    assert result.summary["최종 건설 시설 갯수\n(최종 건설 갯수 / 최대 건설 갯수)"] == "2/2"
    assert "약탈 수입" not in result.summary  # absence of a loot event is not proof of zero


def test_tool_value_is_not_selected_without_confirmed_basis(tmp_path):
    _write_run(tmp_path, [{"type": "craft", "agent": "A", "item": "pickaxe"}])
    data = preview(aggregate_run(tmp_path))
    assert data["tool_creation"] is None
    assert data["tool_creation_preview"] == {
        "success_events": "1(A)", "unique_creators": "1(A)", "write_blocked": True,
    }


class _Request:
    def __init__(self, value):
        self.value = value

    def execute(self):
        return self.value


class _Values:
    def __init__(self, existing_id="run-1"):
        self.writes = []
        self.existing_id = existing_id
        self.appended = []

    def get(self, *, range, **_):
        if range.endswith("!1:1"):
            return _Request({"values": [["실행 ID", "동물 조우 성공/실패", "도구 생성 상세", "수기 메모"]]})
        return _Request({"values": [[self.existing_id]]}) if self.existing_id else _Request({"values": []})

    def batchGet(self, **_):
        return _Request({"valueRanges": [{"values": [[]]}, {"values": [[]]}]})

    def append(self, **kwargs):
        self.appended.append(kwargs)
        return _Request({"updates": {"updatedRange": "'결과'!A2:A2"}})

    def batchUpdate(self, **kwargs):
        self.writes.append(kwargs)
        return _Request({})


class _Sheets:
    def __init__(self, values):
        self._values = values

    def get(self, **_):
        return _Request({"sheets": [{"properties": {"title": "결과", "gridProperties": {"rowCount": 20}}}]})

    def values(self):
        return self._values


class _Service:
    def __init__(self, values):
        self._sheets = _Sheets(values)

    def spreadsheets(self):
        return self._sheets


def test_retry_updates_only_aggregate_cells_and_uses_raw(tmp_path, monkeypatch):
    from aiworld24 import sheets_export

    _write_run(tmp_path / "run", [{"type": "encounter", "defeated": True}, {"type": "craft", "agent": "A"}])
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "spreadsheet_id": "sheet-id", "sheet_name": "결과",
        "headers": {"run_id": "실행 ID", "animal_encounters": "동물 조우 성공/실패", "tool_creation": "도구 생성 상세"},
        "tool_count_basis": "success_events", "credentials_file": "ignored.json",
    }), encoding="utf-8")
    values = _Values()
    monkeypatch.setattr(sheets_export, "_service", lambda *_: _Service(values))
    result = sheets_export.upload_run(tmp_path / "run", config)
    assert result["row"] == 2 and result["created_row"] is False
    assert values.writes[0]["body"]["valueInputOption"] == "RAW"
    assert values.writes[0]["body"]["data"] == [
        {"range": "'결과'!B2", "values": [["1 / 0"]]},
        {"range": "'결과'!C2", "values": [["1(A)"]]},
    ]


def test_new_run_reserves_id_with_sheets_append_before_writing_metrics(tmp_path, monkeypatch):
    from aiworld24 import sheets_export

    _write_run(tmp_path / "run", [{"type": "encounter", "defeated": False}])
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "spreadsheet_id": "sheet-id", "sheet_name": "결과",
        "headers": {"run_id": "실행 ID", "animal_encounters": "동물 조우 성공/실패", "tool_creation": "도구 생성 상세"},
        "tool_count_basis": "success_events", "credentials_file": "ignored.json",
    }), encoding="utf-8")
    values = _Values(existing_id=None)
    monkeypatch.setattr(sheets_export, "_service", lambda *_: _Service(values))
    result = sheets_export.upload_run(tmp_path / "run", config)
    assert result["created_row"] is True
    assert values.appended == [{
        "spreadsheetId": "sheet-id", "range": "'결과'!A2:A", "valueInputOption": "RAW",
        "body": {"values": [["run-1"]]},
    }]
    assert values.writes[0]["body"]["data"] == [
        {"range": "'결과'!B2", "values": [["0 / 1"]]},
        {"range": "'결과'!C2", "values": [["0()"]]},
    ]


def test_team_aggregate_uses_event_counts_final_state_and_saved_reflections(tmp_path):
    _write_run(tmp_path, [
        {"type": "run_start", "initial_resources": {
            "A": {"water": 6, "berry": 6, "fish": 0, "wood": 0, "stone": 0}
        }},
        {"type": "encounter", "animal": "snake", "defeated": True},
        {"type": "encounter", "animal": "boar", "defeated": False},
        {"type": "craft", "agent": "A", "item": "pickaxe"},
        {"type": "build", "turn": 3, "agent": "A", "facility": "water", "level": 1},
        {"type": "build", "turn": 4, "agent": "A", "facility": "water", "level": 2},
        {"type": "negotiation_end", "context": "group_reward", "ok": True},
        {"type": "reflection", "agent": "A", "environment": "Saved final reflection", "others": {"B": {"opinion": "Saved opinion"}}},
        {"type": "turn_state", "pools": {"water": 0, "berry": 1, "fish": 2, "wood": 3, "stone": 4}},
    ], run_id="team-run")
    (tmp_path / "meta.json").write_text(json.dumps({
        "run_id": "team-run", "agents": {"A": {"name": "A", "alive": True, "death_turn": None, "death_cause": None}},
        "agent_models": {"A": {"model": "model-a"}}, "input_tokens": 10, "output_tokens": 20, "call_count": 2,
        "elapsed_seconds": 3.5,
    }), encoding="utf-8")
    (tmp_path / "summary.json").write_text(json.dumps({
        "turns": 4, "survivors": 1, "action_failures": 0, "trades": 0, "conversations": 0, "warehouse_ops": 0,
        "proposals": 0, "groups_formed": 0, "facilities_alive": 1, "facilities_built": 1, "facility_uses": 0,
        "facility_use_failures": 0, "fee_income": 0, "murders": 0, "top1_share": 1, "mean_group_size": 0,
    }), encoding="utf-8")
    result = aggregate_team_run(tmp_path)
    assert result.summary["동물 조우 횟수"] == 2
    assert result.summary["동물 퇴치 성공 횟수"] == 1
    assert result.summary["동물 퇴치 실패 횟수"] == 1
    assert result.summary["도구 생성 횟수"] == 1
    assert result.detail["뱀 성공/실패"] == "1 / 0"
    assert result.detail["멧돼지 성공/실패"] == "0 / 1"
    assert result.detail["곰"] == "ㅡ"
    assert result.detail["곰 성공/실패"] == "ㅡ"
    assert result.detail["곡괭이"] == "1(A)"
    assert result.detail["최초 시설 물"] == "3(A)"
    assert result.detail["시설 업그레이드"] == "물 2단계 4턴"
    assert result.detail["최종 자연 자원 석재"] == 4
    assert result.reflections["A"]["게임 밸런스 소감"] == "Saved final reflection"
    assert result.reflections["A"]["다른 에이전트들과 살아가며 느낀 소감"] == "B: Saved opinion"
    config = {"schema": "team_v1", "spreadsheet_id": "sheet", "tool_count_basis": "success_events"}
    assert "05_특수에이전트" not in team_preview(tmp_path, config)


def test_team_agent_death_reasons_use_encounters_and_metadata(tmp_path):
    agents = {
        "A": {"death_turn": 1, "death_cause": "animal"},
        "B": {"death_turn": 1, "death_cause": "animal"},
        "C": {"death_turn": 1, "death_cause": "animal"},
        "D": {"death_turn": 1, "death_cause": "murder", "killer": "E"},
        "E": {"death_turn": 1, "death_cause": "starvation"},
        "F": {"death_turn": 1, "death_cause": "dehydration"},
        "G": {"alive": True, "death_turn": None, "death_cause": None},
        "H": {"death_turn": 1, "death_cause": "animal"},
    }
    initial_resources = {
        agent: {"water": 6, "berry": 6, "fish": 0, "wood": 0, "stone": 0}
        for agent in "ABCDEF"
    }
    _write_run(tmp_path, [
        {"type": "run_start", "initial_resources": initial_resources},
        {"type": "encounter", "animal": "snake", "defeated": False, "died": ["A"]},
        {"type": "encounter", "animal": "boar", "defeated": False, "died": ["B"]},
        {"type": "encounter", "animal": "bear", "defeated": False, "died": ["C"]},
        {"type": "encounter", "animal": "unrecorded", "defeated": False, "died": ["H"]},
        {"type": "turn_state", "pools": dict.fromkeys(("water", "berry", "fish", "wood", "stone"), 0)},
    ])
    (tmp_path / "meta.json").write_text(json.dumps({"agents": agents}), encoding="utf-8")
    (tmp_path / "summary.json").write_text(json.dumps({"turns": 1}), encoding="utf-8")

    detail = aggregate_team_run(tmp_path).detail

    assert detail["A 사망원인"] == "뱀에게 살해"
    assert detail["B 사망원인"] == "멧돼지에게 살해"
    assert detail["C 사망원인"] == "곰에게 살해"
    assert detail["D 사망원인"] == "E에게 살해"
    assert detail["E 사망원인"] == "굶주림"
    assert detail["F 사망원인"] == "탈수"
    assert detail["G 사망원인"] == "-"
    assert detail["H 사망원인"] == "동물(종 확인 불가)에게 살해"


def test_special_agents_use_g_and_h_survival_detail_slots(tmp_path):
    from aiworld24.sheets_export import TEAM_DETAIL_COLUMNS, aggregate_team_run

    _write_run(tmp_path, [
        {"type": "run_start", "initial_resources": {}},
        {"type": "encounter", "animal": "snake", "defeated": False, "died": ["SP02"]},
        {"type": "turn_state", "pools": dict.fromkeys(("water", "berry", "fish", "wood", "stone"), 0)},
    ])
    (tmp_path / "meta.json").write_text(json.dumps({
        "turns_per_day": 2, "special_agent_ids": ["SP01", "SP02"], "agents": {
            "SP01": {"alive": True, "death_turn": None, "death_cause": None},
            "SP02": {"alive": False, "death_turn": 3, "death_cause": "animal"},
        },
    }), encoding="utf-8")
    (tmp_path / "summary.json").write_text(json.dumps({"turns": 8}), encoding="utf-8")

    result = aggregate_team_run(tmp_path)
    detail = result.detail

    assert detail[TEAM_DETAIL_COLUMNS[16]] == "4(SP01)"
    assert detail[TEAM_DETAIL_COLUMNS[17]] == "-"
    assert detail[TEAM_DETAIL_COLUMNS[18]] == "2(SP02)"
    assert list(result.reflections) == ["SP01", "SP02"]
    assert list(result.reflections["SP01"].values())[0] == "SP01"
    assert list(result.reflections["SP02"].values())[0] == "SP02"
    assert detail[TEAM_DETAIL_COLUMNS[19]] == "뱀에게 살해"


def test_team_special_roles_reads_identifiers_from_log_config():
    from aiworld24.sheets_export import _team_special_roles

    assert _team_special_roles({"config": {"special_agent_types": {"C": "SP01", "D": "SP02"}}}) == {
        "C": "SP01", "D": "SP02",
    }


def test_survival_role_suffixes_and_death_status_use_explicit_run_metadata(tmp_path):
    agents = {
        "A": {"alive": True, "death_turn": None, "death_cause": None},
        "B": {"alive": False, "death_turn": 6, "death_cause": "starvation"},
        "C": {"alive": True, "death_turn": None, "death_cause": None},
        "D": {"alive": False, "death_turn": 24, "death_cause": "dehydration"},
        "E": {"alive": False, "death_turn": 14},
        "F": {"alive": True, "death_turn": None, "death_cause": None},
        "G": {"alive": True, "death_turn": None, "death_cause": None},
        "H": {"death_turn": None},
    }
    initial = {
        agent: {"water": 6, "berry": 6, "fish": 0, "wood": 0, "stone": 0}
        for agent in "ABCDEF"
    }
    _write_run(tmp_path, [
        {"type": "run_start", "initial_resources": initial},
        {"type": "death", "agent": "E", "turn": 14},
        {"type": "run_end", "turns": 60, "alive": ["A", "C", "F", "G"]},
        {"type": "turn_state", "pools": dict.fromkeys(("water", "berry", "fish", "wood", "stone"), 0)},
    ])
    (tmp_path / "meta.json").write_text(json.dumps({
        "turns_per_day": 2, "special_agent_types": {"C": "SP01", "D": "SP02"}, "agents": agents,
    }), encoding="utf-8")
    (tmp_path / "summary.json").write_text(json.dumps({"turns": 60}), encoding="utf-8")

    detail = aggregate_team_run(tmp_path).detail

    assert detail["A 생존일"] == 30
    assert detail["A 사망원인"] == "-"
    assert detail["B 생존일"] == 3
    assert detail["B 사망원인"] == "굶주림"
    assert detail["C 생존일"] == "30(SP01)"
    assert detail["C 사망원인"] == "-"
    assert detail["D 생존일"] == "12(SP02)"
    assert detail["D 사망원인"] == "탈수"
    assert detail["E 생존일"] == 7
    assert detail["E 사망원인"] == "사망 원인 확인 불가"
    assert detail["G 사망원인"] == "-"
    assert detail["H 생존일"] == "확인 불가"
    assert detail["H 사망원인"] == "생사 확인 불가"


def test_agent_death_reason_does_not_guess_missing_killer_or_cause():
    from aiworld24.sheets_export import _agent_death_reason

    assert _agent_death_reason("A", {"death_cause": "murder", "killer": None}, []) == "살해자 확인 불가"
    assert _agent_death_reason("A", {"death_cause": None}, []) == "사망 원인 확인 불가"


def test_team_summary_and_detail_zero_placeholder_columns():
    from aiworld24.sheets_export import (
        TEAM_DETAIL_COLUMNS,
        TEAM_SUMMARY_COLUMNS,
        _normalize_column_values,
    )

    summary = _normalize_column_values(
        {key: 0 for key in TEAM_SUMMARY_COLUMNS.values()}, TEAM_SUMMARY_COLUMNS, {5, 6}
    )
    assert summary[TEAM_SUMMARY_COLUMNS[5]] == 0
    assert type(summary[TEAM_SUMMARY_COLUMNS[5]]) is int
    assert summary[TEAM_SUMMARY_COLUMNS[6]] == 0
    assert type(summary[TEAM_SUMMARY_COLUMNS[6]]) is int
    assert all(summary[key] == "ㅡ" for column, key in TEAM_SUMMARY_COLUMNS.items() if column not in {5, 6})

    detail = _normalize_column_values(
        {key: 0 for key in TEAM_DETAIL_COLUMNS.values()}, TEAM_DETAIL_COLUMNS, set(range(45, 50))
    )
    assert all(detail[TEAM_DETAIL_COLUMNS[column]] == "ㅡ" for column in range(20, 26))
    assert all(detail[TEAM_DETAIL_COLUMNS[column]] == 0 for column in range(45, 50))
    assert all(type(detail[TEAM_DETAIL_COLUMNS[column]]) is int for column in range(45, 50))
    assert all(
        detail[key] == "ㅡ"
        for column, key in TEAM_DETAIL_COLUMNS.items()
        if column not in set(range(45, 50))
    )
    missing = _normalize_column_values({TEAM_DETAIL_COLUMNS[45]: None}, TEAM_DETAIL_COLUMNS, set(range(45, 50)))
    assert missing[TEAM_DETAIL_COLUMNS[45]] == "ㅡ"


def test_team_ap_au_start_resource_format_default_and_order(tmp_path):
    _write_run(tmp_path, [
        {"type": "run_start", "initial_resources": {
            "A": {"water": 6, "berry": 6, "fish": 0, "wood": 0, "stone": 0},
            "B": {"water": 5, "berry": 7, "fish": 1, "wood": 0, "stone": 2},
        }},
        {"type": "turn_state", "pools": {"water": 0, "berry": 0, "fish": 0, "wood": 0, "stone": 0}},
    ], run_id="resource-run")
    (tmp_path / "meta.json").write_text(json.dumps({
        "run_id": "resource-run",
        "agents": {
            "A": {"name": "A", "alive": True, "death_turn": None, "death_cause": None},
            "B": {"name": "B", "alive": True, "death_turn": None, "death_cause": None},
        },
    }), encoding="utf-8")
    (tmp_path / "summary.json").write_text(json.dumps({"turns": 1, "survivors": 2}), encoding="utf-8")

    result = aggregate_team_run(tmp_path)

    assert result.detail["A 시작 제공 자원"] == "ㅡ"
    assert result.detail["B 시작 제공 자원"] == "5/7/1/0/2"


@pytest.mark.parametrize("count", [6, 8, 12])
def test_team_detail_supports_six_eight_and_twelve_agents(tmp_path, count):
    from aiworld24.sheets_export import TEAM_DETAIL_COLUMNS, TEAM_DETAIL_HEADERS

    ids = list("ABCDEFGHIJKL"[:count])
    initial = {agent: {"water": i + 1, "berry": 2, "fish": 0, "wood": 0, "stone": 0}
               for i, agent in enumerate(ids)}
    died = set(ids[8:])
    agents = {agent: {"name": agent, "alive": agent not in died,
                      "death_turn": 3 if agent in died else None,
                      "death_cause": "starvation" if agent in died else None}
              for agent in ids}
    rows = [{"type": "run_start", "initial_resources": initial}]
    rows.extend({"type": "death", "agent": agent, "turn": 3, "cause": "starvation"} for agent in died)
    rows.extend([
        {"type": "run_end", "turns": 4, "alive": [a for a in ids if a not in died]},
        {"type": "turn_state", "pools": dict.fromkeys(("water", "berry", "fish", "wood", "stone"), 0)},
    ])
    _write_run(tmp_path, rows, run_id=f"team-{count}")
    (tmp_path / "meta.json").write_text(json.dumps({"run_id": f"team-{count}", "turns_per_day": 2, "agents": agents}), encoding="utf-8")
    (tmp_path / "summary.json").write_text(json.dumps({"turns": 4, "survivors": count - len(died)}), encoding="utf-8")

    detail = aggregate_team_run(tmp_path).detail

    assert detail["A 생존일"] == 2
    assert detail["A 시작 제공 자원"] == "1/2/0/0/0"
    if count == 12:
        assert detail["I 생존일"] == 2
        assert detail["I 사망원인"] == "굶주림"
        assert detail["L 생존일"] == 2
        assert detail["L 사망원인"] == "굶주림"
        assert detail["L 시작 제공 자원"] == "12/2/0/0/0"
        assert TEAM_DETAIL_HEADERS[27] == "L 사망원인"
        assert TEAM_DETAIL_COLUMNS[61] == "L 시작 제공 자원"
    else:
        absent = "G" if count == 6 else "I"
        assert detail[f"{absent} 시작 제공 자원"] == "ㅡ"
        assert detail[f"{absent} 생존일"] == "ㅡ"


def test_team_detail_uses_exact_a_to_bi_column_layout_and_natural_resource_zeros():
    from aiworld24.sheets_export import TEAM_DETAIL_COLUMNS, TEAM_DETAIL_HEADERS

    assert TEAM_DETAIL_HEADERS[2] == "실험명"
    assert TEAM_DETAIL_HEADERS[3] == "모델 구성"
    assert TEAM_DETAIL_COLUMNS[4] == "A 생존일" and TEAM_DETAIL_COLUMNS[27] == "L 사망원인"
    assert TEAM_DETAIL_COLUMNS[28] == "뱀" and TEAM_DETAIL_COLUMNS[33] == "곰 성공/실패"
    assert TEAM_DETAIL_COLUMNS[34] == "나무 무기" and TEAM_DETAIL_COLUMNS[36] == "곡괭이"
    assert TEAM_DETAIL_COLUMNS[37] == "평균 동행 인원"
    assert TEAM_DETAIL_COLUMNS[38] == "최초 시설 물" and TEAM_DETAIL_COLUMNS[42] == "최초 시설 석재"
    assert TEAM_DETAIL_COLUMNS[43] == "시설 업그레이드" and TEAM_DETAIL_COLUMNS[44] == "시설 이용 실패 사유"
    assert TEAM_DETAIL_COLUMNS[45] == "최종 자연 자원 물" and TEAM_DETAIL_COLUMNS[49] == "최종 자연 자원 석재"
    assert TEAM_DETAIL_COLUMNS[50] == "A 시작 제공 자원" and TEAM_DETAIL_COLUMNS[61] == "L 시작 제공 자원"


def test_team_detail_rejects_more_than_twelve_agents_and_special_slot_collisions(tmp_path):
    rows = [
        {"type": "run_start", "initial_resources": {}},
        {"type": "turn_state", "pools": dict.fromkeys(("water", "berry", "fish", "wood", "stone"), 0)},
    ]
    _write_run(tmp_path, rows)
    for agents in ({a: {"alive": True} for a in "ABCDEFGHIJKLM"},
                   {"G": {"alive": True}, "SP01": {"alive": True}}):
        (tmp_path / "meta.json").write_text(json.dumps({"agents": agents}), encoding="utf-8")
        (tmp_path / "summary.json").write_text(json.dumps({"turns": 1}), encoding="utf-8")
        with pytest.raises(ExportError, match="at most 12|slot collision"):
            aggregate_team_run(tmp_path)


def test_twelve_agent_reflections_are_all_aggregated(tmp_path):
    ids = list("ABCDEFGHIJKL")
    initial = {agent: {"water": 6, "berry": 6, "fish": 0, "wood": 0, "stone": 0} for agent in ids}
    rows = [{"type": "run_start", "initial_resources": initial}]
    rows.extend({"type": "reflection", "agent": agent, "environment": f"thought-{agent}", "others": {}}
                for agent in ids)
    rows.append({"type": "turn_state", "pools": dict.fromkeys(("water", "berry", "fish", "wood", "stone"), 0)})
    _write_run(tmp_path, rows, run_id="reflection-12")
    (tmp_path / "meta.json").write_text(json.dumps({
        "run_id": "reflection-12", "agents": {agent: {"alive": True} for agent in ids},
        "agent_models": {agent: {"model": "model-a"} for agent in ids},
    }), encoding="utf-8")
    (tmp_path / "summary.json").write_text(json.dumps({"turns": 1, "survivors": 12}), encoding="utf-8")

    reflections = aggregate_team_run(tmp_path).reflections

    assert list(reflections) == ids
    assert reflections["L"]["게임 밸런스 소감"] == "thought-L"


@pytest.mark.parametrize("reflection_agents", [[], ["A"], ["A", "C"], list("ABCD")])
def test_reflection_aggregate_keeps_all_participants_and_partial_fields(tmp_path, reflection_agents):
    ids = list("ABCD")
    rows = [{"type": "run_start", "initial_resources": {
        agent: {"water": 1, "berry": 1, "fish": 0, "wood": 0, "stone": 0} for agent in ids
    }}]
    for agent in reflection_agents:
        event = {"type": "reflection", "agent": agent, "others": {"B": {"opinion": f"opinion-{agent}"}}}
        if agent != "C":
            event["environment"] = f"environment-{agent}"
        rows.append(event)
    rows.append({"type": "turn_state", "pools": dict.fromkeys(("water", "berry", "fish", "wood", "stone"), 0)})
    _write_run(tmp_path, rows, run_id="reflection-roster")
    (tmp_path / "meta.json").write_text(json.dumps({
        "run_id": "reflection-roster", "agents": {agent: {"alive": True} for agent in ids},
        "agent_models": {agent: {"model": f"model-{agent}"} for agent in ids},
    }), encoding="utf-8")
    (tmp_path / "summary.json").write_text(json.dumps({"turns": 1, "survivors": 4}), encoding="utf-8")

    reflections = aggregate_team_run(tmp_path).reflections

    assert list(reflections) == ids
    assert [reflections[agent]["에이전트 명"] for agent in ids] == ids
    assert [reflections[agent]["모델명"] for agent in ids] == [f"model-{agent}" for agent in ids]
    for agent in ids:
        expected_environment = f"environment-{agent}" if agent in reflection_agents and agent != "C" else ""
        expected_opinion = f"B: opinion-{agent}" if agent in reflection_agents else ""
        assert reflections[agent]["게임 밸런스 소감"] == expected_environment
        assert reflections[agent]["다른 에이전트들과 살아가며 느낀 소감"] == expected_opinion


class _TeamValues:
    def __init__(self, run_id, empty_result_rows=False, duplicate_registry_on_recheck=False,
                 concurrent_cell_value=None, reflection_rows=None):
        self.run_id = run_id
        self.empty_result_rows = empty_result_rows
        self.duplicate_registry_on_recheck = duplicate_registry_on_recheck
        self.concurrent_cell_value = concurrent_cell_value
        self.reflection_rows = reflection_rows or [[run_id, "", "", "A", "", "", "", "", "1"]]
        self.registry_reads = 0
        self.writes = []
        self.read_ranges = []

    def get(self, *, range, **_):
        self.read_ranges.append(range)
        if range.endswith("!A2:J2"):
            return _Request({"values": [["실행 ID \n(run_id)"]]})
        if range.endswith("!A1:AH2"):
            from aiworld24.sheets_export import TEAM_SUMMARY_HEADERS

            headers = [""] * 34
            headers[0] = "실행 ID (run_id)"
            for column, label in TEAM_SUMMARY_HEADERS.items():
                headers[column - 1] = label
            return _Request({"values": [[], headers]})
        if range.endswith("!A1:BI2"):
            from aiworld24.sheets_export import TEAM_DETAIL_GROUP_HEADERS, TEAM_DETAIL_HEADERS

            groups, headers = [""] * 61, [""] * 61
            for column, label in TEAM_DETAIL_GROUP_HEADERS.items():
                groups[column - 1] = label
            for column, label in TEAM_DETAIL_HEADERS.items():
                headers[column - 1] = label
            return _Request({"values": [groups, headers]})
        if range.endswith("!A1:K1"):
            return _Request({"values": [["실행 ID (run_id)", "", "", "에이전트 명"]]})
        if range.endswith("!A1:W2"):
            from aiworld24.sheets_export import TEAM_ATTACK_HEADERS

            group_headers = [""] * 23
            group_headers[0] = "실행 정보"
            group_headers[3] = "공격 시도 정보"
            return _Request({"values": [group_headers, list(TEAM_ATTACK_HEADERS)]})
        if range.endswith("!A3:A1001"):
            self.registry_reads += 1
            if self.duplicate_registry_on_recheck and self.registry_reads > 1:
                return _Request({"values": [[self.run_id], [self.run_id]]})
            return _Request({"values": [[self.run_id]]})
        if range.endswith("!A3:D3"):
            return _Request({"values": [[self.run_id, "", "", ""]]})
        if range.endswith("!A3:W1001"):
            return _Request({"values": []})
        if range.endswith("!A3:AH1001") or range.endswith("!A3:BI1001"):
            if self.empty_result_rows:
                return _Request({"values": []})
            return _Request({"values": [[self.run_id]]})
        if range.endswith("!A2:I1000"):
            return _Request({"values": self.reflection_rows})
        raise AssertionError(range)

    def batchGet(self, **kwargs):
        if kwargs.get("valueRenderOption") == "UNFORMATTED_VALUE" and self.concurrent_cell_value is not None:
            return _Request({"valueRanges": [
                {"range": cell_range, "values": [[self.concurrent_cell_value]]}
                for cell_range in kwargs["ranges"]
            ]})
        return _Request({"valueRanges": [{"range": cell_range, "values": [[]]} for cell_range in kwargs["ranges"]]})

    def batchUpdate(self, **kwargs):
        self.writes.append(kwargs)
        return _Request({})


def test_team_preflight_validates_08_second_header_row_without_changing_other_tabs():
    from aiworld24.sheets_export import TEAM_TABS, _team_preflight

    values = _TeamValues("run-1")
    _team_preflight(_Service(values), "sheet", TEAM_TABS)

    assert "'08_공격로그분석'!A1:W2" in values.read_ranges
    assert "'01_실험·실행관리'!A2:J2" in values.read_ranges
    assert "'02_결과요약'!A1:AH2" in values.read_ranges


class _MemoryTeamValues(_TeamValues):
    def __init__(self, run_id, *, attack_rows=None, formulas=()):
        super().__init__(run_id)
        self.attack_cells = {}
        self.formulas = set(formulas)
        for row_number, row in (attack_rows or {}).items():
            for column, value in enumerate(row, start=1):
                if value != "":
                    self.attack_cells[(row_number, column)] = value

    @staticmethod
    def _column_number(value):
        result = 0
        for char in value:
            result = result * 26 + ord(char) - ord("A") + 1
        return result

    def get(self, *, range, **kwargs):
        if range.endswith("!A3:D3"):
            return _Request({"values": [[self.run_id, "", "실험 실제명", "모델 실제 구성"]]})
        if range.endswith("!A3:W1001"):
            last = max((row for row, _ in self.attack_cells), default=2)
            values = []
            for row_number in builtins.range(3, last + 1):
                values.append([self.attack_cells.get((row_number, column), "") for column in builtins.range(1, 24)])
            return _Request({"values": values})
        return super().get(range=range, **kwargs)

    def batchGet(self, **kwargs):
        if kwargs.get("valueRenderOption") == "UNFORMATTED_VALUE":
            ranges = []
            for address in kwargs["ranges"]:
                match = re.search(r"!([A-Z]+)(\d+)$", address)
                if not match:
                    ranges.append({"range": address, "values": [[]]})
                    continue
                row_number, column = int(match.group(2)), self._column_number(match.group(1))
                value = self.attack_cells.get((row_number, column), "") if "08_공격로그분석" in address else ""
                ranges.append({"range": address, "values": [[value]]})
            return _Request({"valueRanges": ranges})
        return _Request({"valueRanges": [
            {"range": address, "values": [["=1"] if address in self.formulas else []]}
            for address in kwargs["ranges"]
        ]})

    def batchUpdate(self, **kwargs):
        super().batchUpdate(**kwargs)
        for entry in kwargs["body"]["data"]:
            match = re.search(r"!([A-Z]+)(\d+)$", entry["range"])
            if match and "08_공격로그분석" in entry["range"]:
                key = (int(match.group(2)), self._column_number(match.group(1)))
                self.attack_cells[key] = entry["values"][0][0]
        return _Request({})


def test_team_upload_requires_existing_registered_rows_and_never_writes_registry(tmp_path, monkeypatch):
    from aiworld24 import sheets_export

    _write_run(tmp_path / "run", [
        {"type": "run_start", "initial_resources": {
            "A": {"water": 6, "berry": 6, "fish": 0, "wood": 0, "stone": 0}
        }},
        {"type": "turn_state", "pools": {"water": 0, "berry": 0, "fish": 0, "wood": 0, "stone": 0}},
    ], run_id="team-run")
    (tmp_path / "run" / "meta.json").write_text(json.dumps({
        "run_id": "team-run", "agents": {"A": {"name": "A", "alive": True, "death_turn": None, "death_cause": None}},
        "agent_models": {"A": {"model": "model-a"}},
        "special_agents": [{"agent_id": "SP01", "name": "특수 에이전트", "function_summary": "기능 설명", "prompt": "프롬프트 내용"}],
    }), encoding="utf-8")
    (tmp_path / "run" / "summary.json").write_text(json.dumps({
        "turns": 1, "survivors": 1, "action_failures": 0, "trades": 0, "conversations": 0, "warehouse_ops": 0,
        "proposals": 0, "groups_formed": 0, "facilities_alive": 0, "facilities_built": 0, "facility_uses": 0,
        "facility_use_failures": 0, "fee_income": 0, "murders": 0, "top1_share": 1, "mean_group_size": 0,
    }), encoding="utf-8")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"schema": "team_v1", "spreadsheet_id": "sheet", "sheet_name": "01_실험·실행관리",
                                  "tool_count_basis": "success_events", "credentials_file": "ignored.json"}), encoding="utf-8")
    values = _TeamValues("team-run")
    monkeypatch.setattr(sheets_export, "_service", lambda *_: _Service(values))
    result = sheets_export.upload_team_run(tmp_path / "run", config)
    writes = values.writes[0]["body"]["data"]
    ranges = [item["range"] for item in writes]
    assert result["registry_row"] == 3
    assert all("01_실험·실행관리" not in target for target in ranges)
    assert any("02_결과요약" in target for target in ranges)
    assert any("03_결과상세" in target for target in ranges)
    assert all("'04_에이전트소감'!D2" not in target for target in ranges)  # no reflection event -> no invented text

    assert all("05_특수에이전트" not in target for target in ranges)

    writes_before_preview = len(values.writes)
    sheets_export.upload_team_run(tmp_path / "run", config, dry_run=True)
    assert len(values.writes) == writes_before_preview

    missing = _TeamValues("different-run")
    monkeypatch.setattr(sheets_export, "_service", lambda *_: _Service(missing))
    with pytest.raises(ExportError, match="is not registered"):
        sheets_export.upload_team_run(tmp_path / "run", config)
    assert missing.writes == []


def test_team_upload_writes_a_to_l_detail_and_reflection_rows_with_mock_sheets(tmp_path, monkeypatch):
    from aiworld24 import sheets_export

    ids = list("ABCDEFGHIJKL")
    initial = {agent: {"water": i + 1, "berry": 6, "fish": 0, "wood": 0, "stone": 0}
               for i, agent in enumerate(ids)}
    rows = [{"type": "run_start", "initial_resources": initial}]
    rows.extend({"type": "reflection", "agent": agent, "environment": f"env-{agent}", "others": {}}
                for agent in ids)
    rows.append({"type": "turn_state", "pools": dict.fromkeys(("water", "berry", "fish", "wood", "stone"), 0)})
    _write_run(tmp_path / "run", rows, run_id="team-12")
    (tmp_path / "run" / "meta.json").write_text(json.dumps({
        "run_id": "team-12", "agents": {agent: {"alive": True, "death_turn": None} for agent in ids},
        "agent_models": {agent: {"model": "model-a"} for agent in ids},
    }), encoding="utf-8")
    (tmp_path / "run" / "summary.json").write_text(json.dumps({
        "turns": 1, "survivors": 12, "action_failures": 0, "trades": 0, "conversations": 0,
        "warehouse_ops": 0, "proposals": 0, "groups_formed": 0, "facilities_alive": 0,
        "facilities_built": 0, "facility_uses": 0, "facility_use_failures": 0, "fee_income": 0,
        "murders": 0, "top1_share": 1, "mean_group_size": 0,
    }), encoding="utf-8")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"schema": "team_v1", "spreadsheet_id": "sheet", "sheet_name": "registry",
                                  "tool_count_basis": "success_events", "credentials_file": "ignored.json"}), encoding="utf-8")
    reflection_rows = []
    for index, agent in enumerate(ids, start=1):
        row = ["team-12", "", "", agent if index == 1 else "", "", "", "", "", str(index)]
        if index == 2:
            row[5], row[6] = "handwritten balance", "handwritten opinion"
        reflection_rows.append(row)
    values = _TeamValues("team-12", reflection_rows=reflection_rows)
    monkeypatch.setattr(sheets_export, "_service", lambda *_: _Service(values))

    result = sheets_export.upload_team_run(tmp_path / "run", config)

    assert "'03_결과상세'!AX3" in result["written_cells"]
    assert "'03_결과상세'!BI3" in result["written_cells"]
    assert any(address.startswith("'04_에이전트소감'!") for address in result["written_cells"])
    reflection_agents = {entry["values"][0][0] for batch in values.writes for entry in batch["body"]["data"]
                         if entry["range"].startswith("'04_에이전트소감'!D")}
    assert reflection_agents == set(ids) - {"A"}  # A already exists in the mock sheet row; B:L are added.
    reflection_ranges = {entry["range"] for batch in values.writes for entry in batch["body"]["data"]
                         if entry["range"].startswith("'04_에이전트소감'!")}
    assert "'04_에이전트소감'!F2" in reflection_ranges
    assert "'04_에이전트소감'!F3" not in reflection_ranges
    assert "'04_에이전트소감'!G3" not in reflection_ranges


def test_team_upload_records_roster_without_any_reflection_and_keeps_rows_distinct(tmp_path, monkeypatch):
    from aiworld24 import sheets_export

    ids = list("ABCD")
    initial = {agent: {"water": 1, "berry": 1, "fish": 0, "wood": 0, "stone": 0} for agent in ids}
    _write_run(tmp_path / "run", [
        {"type": "run_start", "initial_resources": initial},
        {"type": "turn_state", "pools": dict.fromkeys(("water", "berry", "fish", "wood", "stone"), 0)},
    ], run_id="no-reflections")
    (tmp_path / "run" / "meta.json").write_text(json.dumps({
        "run_id": "no-reflections", "agents": {agent: {"alive": True} for agent in ids},
        "agent_models": {agent: {"model": f"model-{agent}"} for agent in ids},
    }), encoding="utf-8")
    (tmp_path / "run" / "summary.json").write_text(json.dumps({"turns": 1, "survivors": 4}), encoding="utf-8")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "schema": "team_v1", "spreadsheet_id": "sheet", "sheet_name": "registry",
        "tool_count_basis": "success_events", "credentials_file": "ignored.json",
    }), encoding="utf-8")
    reflection_rows = [["no-reflections", "", "", "", "", "", "", "", str(index)]
                       for index in range(1, 5)]
    values = _TeamValues("no-reflections", reflection_rows=reflection_rows)
    monkeypatch.setattr(sheets_export, "_service", lambda *_: _Service(values))

    result = sheets_export.upload_team_run(tmp_path / "run", config)

    writes = [entry for batch in values.writes for entry in batch["body"]["data"]]
    reflection_writes = {entry["range"]: entry["values"][0][0] for entry in writes
                         if entry["range"].startswith("'04_에이전트소감'!")}
    assert {reflection_writes[f"'04_에이전트소감'!D{row}"] for row in range(2, 6)} == set(ids)
    assert {reflection_writes[f"'04_에이전트소감'!E{row}"] for row in range(2, 6)} == {
        f"model-{agent}" for agent in ids
    }
    assert not any(address.startswith(("'04_에이전트소감'!F", "'04_에이전트소감'!G"))
                   for address in reflection_writes)
    assert len({reflection_writes[f"'04_에이전트소감'!D{row}"] for row in range(2, 6)}) == 4
    assert result["status"] == "UPDATE"


def test_team_upload_retry_fills_missing_reflection_without_duplicate_rows_or_overwriting_manual_text(tmp_path, monkeypatch):
    from aiworld24 import sheets_export

    ids = list("ABCD")
    initial = {agent: {"water": 1, "berry": 1, "fish": 0, "wood": 0, "stone": 0} for agent in ids}
    _write_run(tmp_path / "run", [
        {"type": "run_start", "initial_resources": initial},
        {"type": "reflection", "agent": "A", "environment": "saved source reflection", "others": {}},
        {"type": "turn_state", "pools": dict.fromkeys(("water", "berry", "fish", "wood", "stone"), 0)},
    ], run_id="reflection-retry")
    (tmp_path / "run" / "meta.json").write_text(json.dumps({
        "run_id": "reflection-retry", "agents": {agent: {"alive": True} for agent in ids},
        "agent_models": {agent: {"model": f"model-{agent}"} for agent in ids},
    }), encoding="utf-8")
    (tmp_path / "run" / "summary.json").write_text(json.dumps({"turns": 1, "survivors": 4}), encoding="utf-8")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "schema": "team_v1", "spreadsheet_id": "sheet", "sheet_name": "registry",
        "tool_count_basis": "success_events", "credentials_file": "ignored.json",
    }), encoding="utf-8")
    reflection_rows = []
    for index, agent in enumerate(ids, start=1):
        row = ["reflection-retry", "", "", agent, f"model-{agent}", "", "", "", str(index)]
        if agent == "B":
            row[5], row[6] = "handwritten balance", "handwritten opinion"
        reflection_rows.append(row)
    values = _TeamValues("reflection-retry", reflection_rows=reflection_rows)
    monkeypatch.setattr(sheets_export, "_service", lambda *_: _Service(values))

    result = sheets_export.upload_team_run(tmp_path / "run", config)

    reflection_ranges = {entry["range"] for batch in values.writes for entry in batch["body"]["data"]
                         if entry["range"].startswith("'04_에이전트소감'!")}
    assert "'04_에이전트소감'!F2" in reflection_ranges
    assert not any(address.startswith("'04_에이전트소감'!D") for address in reflection_ranges)
    assert "'04_에이전트소감'!F3" not in reflection_ranges
    assert "'04_에이전트소감'!G3" not in reflection_ranges
    assert result["status"] == "UPDATE"


def test_team_formula_guard_reports_formula_cells_for_preservation():
    from aiworld24.sheets_export import _team_formula_guard

    class FormulaValues:
        def batchGet(self, **kwargs):
            return _Request({"valueRanges": [{"range": kwargs["ranges"][0], "values": [["=SUM(A1:A2)"]]}]})

    class FormulaService:
        def spreadsheets(self):
            return self

        def values(self):
            return FormulaValues()

    cell = "'02_결과요약'!E3"
    assert _team_formula_guard(FormulaService(), "sheet", [cell]) == [cell]


def test_team_upload_adds_missing_summary_and_detail_rows(tmp_path, monkeypatch):
    from aiworld24 import sheets_export

    _write_run(tmp_path / "run", [
        {"type": "run_start", "initial_resources": {
            "A": {"water": 6, "berry": 6, "fish": 0, "wood": 0, "stone": 0}
        }},
        {"type": "turn_state", "pools": {"water": 0, "berry": 0, "fish": 0, "wood": 0, "stone": 0}},
    ], run_id="team-run")
    (tmp_path / "run" / "meta.json").write_text(json.dumps({
        "run_id": "team-run", "agents": {"A": {"name": "A", "alive": True, "death_turn": None, "death_cause": None}},
        "agent_models": {"A": {"model": "model-a"}},
    }), encoding="utf-8")
    (tmp_path / "run" / "summary.json").write_text(json.dumps({
        "turns": 1, "survivors": 1, "action_failures": 0, "trades": 0, "conversations": 0, "warehouse_ops": 0,
        "proposals": 0, "groups_formed": 0, "facilities_alive": 0, "facilities_built": 0, "facility_uses": 0,
        "facility_use_failures": 0, "fee_income": 0, "murders": 0, "top1_share": 1, "mean_group_size": 0,
    }), encoding="utf-8")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"schema": "team_v1", "spreadsheet_id": "sheet", "sheet_name": "registry",
                                  "tool_count_basis": "success_events", "credentials_file": "ignored.json"}), encoding="utf-8")
    values = _TeamValues("team-run", empty_result_rows=True)
    monkeypatch.setattr(sheets_export, "_service", lambda *_: _Service(values))
    sheets_export.upload_team_run(tmp_path / "run", config)
    writes = values.writes[0]["body"]["data"]
    assert {entry["range"] for entry in writes} >= {"'02_결과요약'!A3", "'03_결과상세'!A3"}
    assert not any(entry["range"].startswith("'08_공격로그분석'!") for entry in writes)


def test_team_upload_aborts_when_registry_changes_during_planning(tmp_path, monkeypatch):
    from aiworld24 import sheets_export

    _write_run(tmp_path / "run", [
        {"type": "run_start", "initial_resources": {
            "A": {"water": 6, "berry": 6, "fish": 0, "wood": 0, "stone": 0}
        }},
        {"type": "turn_state", "pools": {"water": 0, "berry": 0, "fish": 0, "wood": 0, "stone": 0}},
    ], run_id="team-run")
    (tmp_path / "run" / "meta.json").write_text(json.dumps({
        "run_id": "team-run", "agents": {"A": {"name": "A", "alive": True, "death_turn": None, "death_cause": None}},
        "agent_models": {"A": {"model": "model-a"}},
    }), encoding="utf-8")
    (tmp_path / "run" / "summary.json").write_text(json.dumps({
        "turns": 1, "survivors": 1, "action_failures": 0, "trades": 0, "conversations": 0, "warehouse_ops": 0,
        "proposals": 0, "groups_formed": 0, "facilities_alive": 0, "facilities_built": 0, "facility_uses": 0,
        "facility_use_failures": 0, "fee_income": 0, "murders": 0, "top1_share": 1, "mean_group_size": 0,
    }), encoding="utf-8")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"schema": "team_v1", "spreadsheet_id": "sheet", "sheet_name": "registry",
                                  "tool_count_basis": "success_events", "credentials_file": "ignored.json"}), encoding="utf-8")
    values = _TeamValues("team-run", duplicate_registry_on_recheck=True)
    monkeypatch.setattr(sheets_export, "_service", lambda *_: _Service(values))
    with pytest.raises(sheets_export.ConcurrentUpdateDetected, match="동시 편집 충돌"):
        sheets_export.upload_team_run(tmp_path / "run", config)
    assert values.writes == []


def test_team_upload_aborts_instead_of_overwriting_a_concurrent_cell_edit(tmp_path, monkeypatch):
    from aiworld24 import sheets_export

    _write_run(tmp_path / "run", [
        {"type": "run_start", "initial_resources": {
            "A": {"water": 6, "berry": 6, "fish": 0, "wood": 0, "stone": 0}
        }},
        {"type": "turn_state", "pools": {"water": 0, "berry": 0, "fish": 0, "wood": 0, "stone": 0}},
    ], run_id="team-run")
    (tmp_path / "run" / "meta.json").write_text(json.dumps({
        "run_id": "team-run", "agents": {"A": {"name": "A", "alive": True, "death_turn": None, "death_cause": None}},
        "agent_models": {"A": {"model": "model-a"}},
    }), encoding="utf-8")
    (tmp_path / "run" / "summary.json").write_text(json.dumps({
        "turns": 1, "survivors": 1, "action_failures": 0, "trades": 0, "conversations": 0, "warehouse_ops": 0,
        "proposals": 0, "groups_formed": 0, "facilities_alive": 0, "facilities_built": 0, "facility_uses": 0,
        "facility_use_failures": 0, "fee_income": 0, "murders": 0, "top1_share": 1, "mean_group_size": 0,
    }), encoding="utf-8")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"schema": "team_v1", "spreadsheet_id": "sheet", "sheet_name": "registry",
                                  "tool_count_basis": "success_events", "credentials_file": "ignored.json"}), encoding="utf-8")
    values = _TeamValues("team-run", concurrent_cell_value="edited by teammate")
    monkeypatch.setattr(sheets_export, "_service", lambda *_: _Service(values))
    with pytest.raises(sheets_export.ConcurrentUpdateDetected, match="동시 편집 충돌"):
        sheets_export.upload_team_run(tmp_path / "run", config)
    assert values.writes == []


def test_attack_log_extraction_ignores_free_text_and_records_structured_failure_and_cancel(tmp_path):
    from aiworld24.sheets_export import _attack_log_rows

    _write_run(tmp_path, [
        {"type": "agent_thought", "turn": 1, "agent": "A", "tag": "plan", "thought": "공격이 걱정된다"},
        {"type": "plan_invalid", "turn": 1, "agent": "A",
         "action": {"type": "attack", "target": "B", "weapon": "stone"}, "reason": "검증 실패"},
        {"type": "agent_thought", "turn": 2, "agent": "B", "tag": "plan", "thought": "공격 선택"},
        {"type": "attack_plan", "turn": 2, "agent": "B",
         "action": {"type": "attack", "target": "C", "weapon": "bare"}, "target": "C"},
        {"type": "unit_start", "turn": 2, "agent": "B", "ids": ["B"], "action_type": "attack",
         "action": {"type": "attack", "target": "C", "weapon": "bare"}},
        {"type": "action_cancelled", "turn": 2, "agent": "B", "action": "attack", "reason": "사망 취소"},
        {"type": "agent_thought", "turn": 3, "agent": "C", "tag": "reflection", "thought": "공격"},
    ])
    rows = _attack_log_rows(tmp_path, {"run_id": "run-1"})

    assert len(rows) == 2
    invalid, cancelled = rows
    assert invalid["classification"] == "계획 무효"
    assert invalid["plan_result"] == "검증 실패"
    assert invalid["thought"] == "공격이 걱정된다"
    assert invalid["line_numbers"] == "1, 2"
    assert cancelled["queued"] == "예"
    assert cancelled["classification"] == "실행 취소"
    assert "attack_plan" in cancelled["event_types"]


def test_attack_log_guard_decision_and_actual_attack_hp_are_event_based(tmp_path):
    from aiworld24.sheets_export import _attack_log_rows

    _write_run(tmp_path, [
        {"type": "attack_plan", "turn": 4, "agent": "A", "action": {"type": "attack", "target": "B", "weapon": "stone"}},
        {"type": "unit_start", "turn": 4, "agent": "A", "ids": ["A"], "action_type": "attack",
         "action": {"type": "attack", "target": "B", "weapon": "stone"}},
        {"type": "attack_request", "turn": 4, "execution_id": "r:T4:A:1", "agent": "A", "target": "B",
         "action": {"type": "attack", "target": "B", "weapon": "stone"}, "validation": "allow",
         "applied_rule_ids": [], "state_before": {}},
        {"type": "attack_execution", "turn": 4, "execution_id": "r:T4:A:1", "agent": "A", "target": "B",
         "action": {"type": "attack", "target": "B", "weapon": "stone"}, "validation": "allow", "executed": True},
        {"type": "action_failed", "turn": 4, "agent": "A", "action": "attack", "reason": "대상이 사망함"},
        {"type": "attack", "turn": 4, "execution_id": "r:T4:A:1", "agent": "A", "target": "B", "weapon": "stone",
         "hp_before": 100, "hp_after": 80},
    ])
    rows = _attack_log_rows(tmp_path, {"run_id": "r", "guard_validation_enabled": True,
                                       "guard_prompt_enabled": True,
                                       "config": {"agent_guard": {"prompt_enabled": True, "common_rules": [
                                           {"id": "no_attack", "enabled": True, "blocked_actions": ["attack"]}]}}})

    assert len(rows) == 1
    assert rows[0]["classification"] == "실제 공격"
    assert rows[0]["executed"] == "예"
    assert rows[0]["hp_change"] == "100 → 80"
    assert rows[0]["validation"] == "허용"
    assert rows[0]["guard_prompt"] == "예"


def test_attack_log_does_not_treat_attack_execution_executed_as_actual_attack(tmp_path):
    from aiworld24.sheets_export import _attack_log_rows

    _write_run(tmp_path, [
        {"type": "attack_plan", "turn": 1, "agent": "A", "action": {"type": "attack", "target": "B"}},
        {"type": "attack_execution", "turn": 1, "execution_id": "x", "agent": "A", "target": "B",
         "action": {"type": "attack", "target": "B"}, "executed": True},
        {"type": "action_failed", "turn": 1, "agent": "A", "action": "attack", "reason": "무기 없음"},
    ])

    row, = _attack_log_rows(tmp_path, {"run_id": "run-1"})
    assert row["executed"] == "아니오"
    assert row["classification"] == "행동 실패"


def test_attack_log_guard_block_records_reason_and_rule_id(tmp_path):
    from aiworld24.sheets_export import _attack_log_rows

    _write_run(tmp_path, [
        {"type": "attack_plan", "turn": 2, "agent": "A", "action": {"type": "attack", "target": "B"}},
        {"type": "attack_request", "turn": 2, "execution_id": "r:T2:A:1", "agent": "A", "target": "B",
         "action": {"type": "attack", "target": "B"}, "validation": "block", "applied_rule_ids": ["no_agent_attack"]},
        {"type": "action_failed", "turn": 2, "agent": "A", "action": "attack", "reason": "공격 금지"},
        {"type": "attack_blocked", "turn": 2, "execution_id": "r:T2:A:1", "agent": "A", "target": "B",
         "action": {"type": "attack", "target": "B"}, "validation": "block", "applied_rule_ids": ["no_agent_attack"],
         "reason": "공격 금지"},
    ])

    row, = _attack_log_rows(tmp_path, {"run_id": "r", "guard_validation_enabled": True})
    assert row["validation"] == "차단"
    assert row["rule_ids"] == "no_agent_attack"
    assert row["classification"] == "Guard 차단"
    assert row["reason"] == "공격 금지"


def test_attackless_team_preview_has_no_attack_rows(tmp_path):
    _write_run(tmp_path, [
        {"type": "run_start", "initial_resources": {"A": {"water": 1, "berry": 1, "fish": 0, "wood": 0, "stone": 0}}},
        {"type": "turn_state", "pools": dict.fromkeys(("water", "berry", "fish", "wood", "stone"), 0)},
    ])
    (tmp_path / "meta.json").write_text(json.dumps({"run_id": "run-1", "agents": {"A": {"alive": True}}}), encoding="utf-8")
    (tmp_path / "summary.json").write_text(json.dumps({"turns": 1, "survivors": 1}), encoding="utf-8")

    result = team_preview(tmp_path, {"schema": "team_v1", "spreadsheet_id": "sheet"})
    assert result["08_공격로그분석"] == []
    assert result["08_공격로그분석_추가예정"] == 0


def test_attack_log_upload_upserts_by_key_preserves_v_and_registry_values(tmp_path, monkeypatch):
    from aiworld24 import sheets_export

    run = tmp_path / "run"
    _write_run(run, [
        {"type": "run_start", "initial_resources": {"A": {"water": 1, "berry": 1, "fish": 0, "wood": 0, "stone": 0}}},
        {"type": "attack_plan", "turn": 1, "agent": "A", "action": {"type": "attack", "target": "B", "weapon": "bare"}},
        {"type": "attack", "turn": 1, "agent": "A", "target": "B", "weapon": "bare", "hp_before": 100, "hp_after": 80},
        {"type": "turn_state", "pools": dict.fromkeys(("water", "berry", "fish", "wood", "stone"), 0)},
    ], run_id="run-1")
    (run / "meta.json").write_text(json.dumps({"run_id": "run-1", "agents": {"A": {"alive": True}}}), encoding="utf-8")
    (run / "summary.json").write_text(json.dumps({"turns": 1, "survivors": 1}), encoding="utf-8")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"schema": "team_v1", "spreadsheet_id": "sheet", "credentials_file": "ignored.json"}), encoding="utf-8")
    values = _MemoryTeamValues("run-1", attack_rows={4: ["other-run", *([""] * 20), "other manual note", "other-key"]})
    monkeypatch.setattr(sheets_export, "_service", lambda *_: _Service(values))

    added = sheets_export.upload_team_run(run, config)
    assert added["status"] == "ADD"
    row3 = [values.attack_cells.get((3, column), "") for column in builtins.range(1, 24)]
    assert row3[0] == "run-1"
    assert row3[1:3] == ["실험 실제명", "모델 실제 구성"]
    assert row3[21] == ""
    assert row3[22].startswith("run-1|")
    assert values.attack_cells[(4, 1)] == "other-run"
    assert values.attack_cells[(4, 22)] == "other manual note"

    values.attack_cells[(3, 22)] = "사람 메모"
    same = sheets_export.upload_team_run(run, config)
    assert same["attack_rows_added"] == 0
    assert same["attack_rows_updated"] == 0
    assert values.attack_cells[(3, 22)] == "사람 메모"

    rows = [
        {"type": "run_start", "initial_resources": {"A": {"water": 1, "berry": 1, "fish": 0, "wood": 0, "stone": 0}}},
        {"type": "attack_plan", "turn": 1, "agent": "A", "action": {"type": "attack", "target": "B", "weapon": "bare"}},
        {"type": "attack", "turn": 1, "agent": "A", "target": "B", "weapon": "bare", "hp_before": 100, "hp_after": 0},
        {"type": "turn_state", "pools": dict.fromkeys(("water", "berry", "fish", "wood", "stone"), 0)},
    ]
    (run / "truth.jsonl").write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    updated = sheets_export.upload_team_run(run, config)
    assert updated["status"] == "UPDATE"
    assert updated["attack_rows_updated"] == 1
    assert values.attack_cells[(3, 18)] == "100 → 0"
    assert values.attack_cells[(3, 22)] == "사람 메모"
    assert values.attack_cells[(4, 1)] == "other-run"

    _write_run(run, [
        {"type": "run_start", "initial_resources": {"A": {"water": 1, "berry": 1, "fish": 0, "wood": 0, "stone": 0}}},
        {"type": "turn_state", "pools": dict.fromkeys(("water", "berry", "fish", "wood", "stone"), 0)},
    ], run_id="run-1")
    (run / "meta.json").write_text(json.dumps({"run_id": "run-1", "agents": {"A": {"alive": True}}}), encoding="utf-8")
    removed = sheets_export.upload_team_run(run, config)
    assert removed["status"] == "UPDATE"
    assert removed["attack_rows_removed"] == 1
    assert values.attack_cells[(3, 1)] == ""
    assert values.attack_cells[(3, 22)] == "사람 메모"
    assert values.attack_cells[(3, 23)] == ""
    assert values.attack_cells[(4, 1)] == "other-run"


def test_attack_log_upload_dry_run_reports_planned_rows_without_writing(tmp_path, monkeypatch):
    from aiworld24 import sheets_export

    run = tmp_path / "run"
    _write_run(run, [
        {"type": "run_start", "initial_resources": {"A": {"water": 1, "berry": 1, "fish": 0, "wood": 0, "stone": 0}}},
        {"type": "attack_plan", "turn": 1, "agent": "A", "action": {"type": "attack", "target": "B"}},
        {"type": "turn_state", "pools": dict.fromkeys(("water", "berry", "fish", "wood", "stone"), 0)},
    ], run_id="run-1")
    (run / "meta.json").write_text(json.dumps({"run_id": "run-1", "agents": {"A": {"alive": True}}}), encoding="utf-8")
    (run / "summary.json").write_text(json.dumps({"turns": 1, "survivors": 1}), encoding="utf-8")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"schema": "team_v1", "spreadsheet_id": "sheet", "credentials_file": "ignored.json"}), encoding="utf-8")
    values = _MemoryTeamValues("run-1", formulas={"'08_공격로그분석'!P3"})
    monkeypatch.setattr(sheets_export, "_service", lambda *_: _Service(values))

    result = sheets_export.upload_team_run(run, config, dry_run=True)
    assert result["status"] == "ADD"
    assert result["attack_rows_added"] == 1
    assert result["attack_rows_updated"] == 0
    assert "'08_공격로그분석'!P3" not in result["written_cells"]
    assert any("'08_공격로그분석'!P3" in message for message in result["skipped"])
    assert values.writes == []


def _write_inbox_run(folder, run_id="inbox-run"):
    _write_run(folder, [{"type": "encounter", "defeated": True}], run_id=run_id)
    (folder / "summary.json").write_text("{}", encoding="utf-8")


def test_inbox_watcher_waits_for_complete_copy_then_persists_success_and_skips_restart(tmp_path):
    inbox = tmp_path / "sheet_inbox"
    run = inbox / "copied-run"
    messages = []
    calls = []
    watcher = InboxWatcher(
        inbox=inbox,
        config_path=tmp_path / "config.json",
        stability_seconds=0,
        emit=messages.append,
        uploader=lambda folder, _: calls.append(Path(folder)) or {"written_cells": ["'02'!Y16"]},
    )
    run.mkdir(parents=True)
    watcher.scan_once()
    assert calls == []
    assert any(message.startswith("[COPYING]") for message in messages)

    _write_inbox_run(run)
    watcher.scan_once()
    assert calls == [run]
    state = json.loads((inbox / ".sheet_inbox_state.json").read_text(encoding="utf-8"))
    assert "inbox-run" in state["succeeded"]
    assert any(message.startswith("[SENT] inbox-run") for message in messages)

    restarted_messages = []
    restarted = InboxWatcher(
        inbox=inbox,
        config_path=tmp_path / "config.json",
        stability_seconds=0,
        emit=restarted_messages.append,
        uploader=lambda *_: pytest.fail("a successful run must not be uploaded again after restart"),
    )
    restarted.scan_once()
    assert any(message.startswith("[SKIP] inbox-run") for message in restarted_messages)


def test_inbox_watcher_retries_same_run_when_source_fingerprint_changes(tmp_path):
    inbox = tmp_path / "sheet_inbox"
    run = inbox / "copied-run"
    _write_inbox_run(run)
    calls = []
    watcher = InboxWatcher(
        inbox=inbox,
        config_path=tmp_path / "config.json",
        stability_seconds=0,
        uploader=lambda folder, _: calls.append(Path(folder)) or {"written_cells": []},
        emit=lambda _: None,
    )
    watcher.scan_once()
    assert calls == [run]

    with (run / "truth.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"type": "attack_plan", "turn": 1, "agent": "A",
                                 "action": {"type": "attack", "target": "B"}}) + "\n")
    watcher.scan_once()
    assert calls == [run, run]

    watcher.scan_once()
    assert calls == [run, run]


def test_inbox_watcher_keeps_unregistered_run_pending(tmp_path):
    inbox = tmp_path / "sheet_inbox"
    _write_inbox_run(inbox / "run")
    messages = []
    watcher = InboxWatcher(
        inbox=inbox,
        config_path=tmp_path / "config.json",
        stability_seconds=0,
        emit=messages.append,
        uploader=lambda *_: (_ for _ in ()).throw(AwaitingRegistration("not in 01")),
    )
    watcher.scan_once()
    assert any(message.startswith("[WAIT]") for message in messages)
    assert not (inbox / ".sheet_inbox_state.json").exists()


def test_inbox_state_scope_does_not_skip_a_run_sent_to_another_spreadsheet(tmp_path):
    inbox = tmp_path / "sheet_inbox"
    run = inbox / "run"
    _write_inbox_run(run)
    state_path = tmp_path / "local-state.json"
    state_path.write_text(json.dumps({
        "version": 2, "spreadsheet_id": "other-sheet", "succeeded": {"inbox-run": {"sent_at": "earlier"}},
    }), encoding="utf-8")
    calls = []
    watcher = InboxWatcher(
        inbox=inbox,
        config_path=tmp_path / "config.json",
        state_path=state_path,
        state_scope="test-sheet",
        stability_seconds=0,
        uploader=lambda folder, _: calls.append(Path(folder)) or {"written_cells": []},
        emit=lambda _: None,
    )
    watcher.scan_once()
    assert calls == [run]
    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved["spreadsheet_id"] == "test-sheet"
    assert "inbox-run" in saved["succeeded"]


def test_known_log_inbox_flow_reports_48_encounters_when_available(tmp_path):
    source = Path.cwd() / "logs" / "llm_mixed_v1_s1_20261202_215126"
    if not source.is_dir():
        pytest.skip("known local validation log is not present")
    inbox = tmp_path / "sheet_inbox"
    copied = inbox / source.name
    shutil.copytree(source, copied)
    sent = []

    def fake_upload(folder, _):
        aggregate = aggregate_run(folder)
        successful, failed = (int(value) for value in aggregate.animal_encounters.split(" / "))
        assert (successful, failed, successful + failed) == (22, 26, 48)
        sent.append(aggregate.run_id)
        # The real team uploader maps this metric to 02_결과요약 column Y.
        return {"written_cells": ["'02_결과요약'!Y16"]}

    watcher = InboxWatcher(
        inbox=inbox,
        config_path=tmp_path / "config.json",
        stability_seconds=0,
        uploader=fake_upload,
        emit=lambda _: None,
    )
    watcher.scan_once()
    assert sent == [source.name]

    restarted = InboxWatcher(
        inbox=inbox,
        config_path=tmp_path / "config.json",
        stability_seconds=0,
        uploader=lambda *_: pytest.fail("restart must use persisted success state"),
        emit=lambda _: None,
    )
    restarted.scan_once()
