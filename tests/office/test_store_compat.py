import json
import sqlite3

from fastapi.testclient import TestClient

from sai_research_office.api import create_app
from sai_research_office.models import OfficeRequest, OfficeRun
from sai_research_office.store import RunStore


def request_payload():
    return OfficeRequest(
        request="기존 실행 데이터 호환성 확인",
        targets=[{
            "company": "테스트 기업",
            "corp_code": "12345678",
            "fiscal_year": 2025,
            "scope": "consolidated",
            "rcept_no": "20260101000000",
        }],
    ).model_dump(mode="json")


def insert_stored_state(root, payload):
    store = RunStore(root)
    with sqlite3.connect(store.path) as connection:
        connection.execute(
            "INSERT INTO runs(id, state) VALUES (?, ?)",
            (payload["run_id"], json.dumps(payload, ensure_ascii=False)),
        )
    return store


def assert_existing_data_preserved(before, after):
    if isinstance(before, dict):
        assert isinstance(after, dict)
        for key, value in before.items():
            assert key in after
            assert_existing_data_preserved(value, after[key])
    elif isinstance(before, list):
        assert isinstance(after, list)
        assert len(after) >= len(before)
        for old_item, new_item in zip(before, after):
            assert_existing_data_preserved(old_item, new_item)
    else:
        assert after == before


def test_legacy_rows_list_detail_resume_and_round_trip_without_losing_data(tmp_path):
    store_root = tmp_path / "office"
    terminal = OfficeRun(
        request=OfficeRequest.model_validate(request_payload()),
        run_id="legacy-terminal",
        status="completed",
    ).model_dump(mode="json")
    terminal.update({
        "current_stage": "writing",
        "current_task": None,
        "resume_status": None,
        "completed_tasks": ["task-1", "task-2"],
        "retry_counts": {"r1:report": 1},
        "mock_fault_released": False,
        "mock_fault_injection_count": 0,
        "future_metadata": {"source": "older-server", "keep": True},
    })
    terminal["request"]["mock_fault_test"] = True
    terminal["request"]["future_request_option"] = {"keep": "also"}

    resumable = OfficeRun(
        request=OfficeRequest.model_validate(request_payload()),
        run_id="legacy-resumable",
        status="researching",
    ).model_dump(mode="json")
    resumable.update({
        "current_stage": "researching",
        "current_task": {
            "actor": "C",
            "department": "재무 조사",
            "task_id": "task-resume-1",
            "work": "현금흐름 자료 확인",
        },
        "resume_status": "verifying",
        "completed_tasks": ["task-before-pause"],
        "retry_counts": {"r1:research": 2},
        "mock_fault_released": True,
        "mock_fault_injection_count": 1,
    })
    store = insert_stored_state(store_root, terminal)
    with sqlite3.connect(store.path) as connection:
        connection.execute(
            "INSERT INTO runs(id, state) VALUES (?, ?)",
            (resumable["run_id"], json.dumps(resumable, ensure_ascii=False)),
        )

    client = TestClient(create_app(root=store_root))
    listed = client.get("/api/office/runs")
    assert listed.status_code == 200
    assert {item["run_id"] for item in listed.json()} == {
        "legacy-terminal", "legacy-resumable"
    }

    terminal_response = client.get("/api/office/runs/legacy-terminal")
    assert terminal_response.status_code == 200
    assert terminal_response.json()["status"] == "completed"
    assert terminal_response.json()["request"]["mock_fault_test"] is True

    resumed_response = client.get("/api/office/runs/legacy-resumable")
    assert resumed_response.status_code == 200
    assert resumed_response.json()["resume_status"] == "verifying"
    assert resumed_response.json()["current_task"]["task_id"] == "task-resume-1"
    assert resumed_response.json()["retry_counts"] == {"r1:research": 2}

    with sqlite3.connect(store.path) as connection:
        before = json.loads(connection.execute(
            "SELECT state FROM runs WHERE id=?", ("legacy-terminal",)
        ).fetchone()[0])
    store.save(store.get("legacy-terminal"))
    with sqlite3.connect(store.path) as connection:
        after = json.loads(connection.execute(
            "SELECT state FROM runs WHERE id=?", ("legacy-terminal",)
        ).fetchone()[0])
    for key, value in before.items():
        if key != "updated_at":
            assert_existing_data_preserved(value, after[key])
    assert after["future_metadata"] == {"source": "older-server", "keep": True}
    assert after["request"]["future_request_option"] == {"keep": "also"}


def test_older_rows_without_resume_fields_use_safe_defaults(tmp_path):
    payload = OfficeRun(
        request=OfficeRequest.model_validate(request_payload()),
        run_id="old-format",
        status="awaiting_final_approval",
    ).model_dump(mode="json")
    for key in (
        "current_stage", "current_task", "resume_status", "completed_tasks",
        "retry_counts", "mock_fault_released", "mock_fault_injection_count",
    ):
        payload.pop(key, None)
    payload["request"].pop("mock_fault_test", None)
    store = insert_stored_state(tmp_path / "office", payload)

    run = store.get("old-format")
    assert run.current_stage is None
    assert run.current_task is None
    assert run.resume_status is None
    assert run.completed_tasks == []
    assert run.retry_counts == {}
    assert run.mock_fault_released is False
    assert run.mock_fault_injection_count == 0
    assert run.request.mock_fault_test is False


def test_new_rows_are_listed_and_loaded_through_the_api(tmp_path):
    store_root = tmp_path / "office"
    store = RunStore(store_root)
    store.create(OfficeRun(request=OfficeRequest.model_validate(request_payload())))
    client = TestClient(create_app(root=store_root))

    listed = client.get("/api/office/runs")
    assert listed.status_code == 200
    run_id = listed.json()[0]["run_id"]
    detail = client.get(f"/api/office/runs/{run_id}")
    assert detail.status_code == 200
    assert detail.json()["run_id"] == run_id
    assert detail.json()["request"]["request"] == "기존 실행 데이터 호환성 확인"
