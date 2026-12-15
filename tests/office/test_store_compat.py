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
    # 서버가 다시 뜨면 작업 중이던 실행은 이어하기 대기(interrupted)로 바뀌고, 멈춘 단계가 재개 지점이 된다
    # (merge/office-error-fixes의 recover_stale_runs). 저장된 작업·재시도 기록은 그대로 남아야 한다.
    assert resumed_response.json()["status"] == "interrupted"
    assert resumed_response.json()["resume_status"] == "researching"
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
    # 이어하기 모델(merge/office-error-fixes)의 기본 단계는 planning이다.
    assert run.current_stage == "planning"
    assert run.current_task is None
    assert run.resume_status is None
    assert run.completed_tasks == []
    assert run.retry_counts == {}
    assert run.mock_fault_released is False
    assert run.mock_fault_injection_count == 0
    assert run.request.mock_fault_test is False


def test_stored_verification_issue_artifact_survives_startup_and_save(tmp_path):
    payload = OfficeRun(request=OfficeRequest.model_validate(request_payload()),
                        run_id='older-issue', status='completed').model_dump(mode='json')
    payload['verification'] = {'issues': [{'code': 'old', 'detail': '이전 검증 기록',
                                             'artifact': 'findings'}], 'details': {}}
    root = tmp_path / 'office'
    store = insert_stored_state(root, payload)
    client = TestClient(create_app(root=root))
    response = client.get('/api/office/runs/older-issue')
    assert response.status_code == 200
    assert response.json()['verification']['issues'][0]['artifact'] == 'findings'
    store.save(store.get('older-issue'))
    with sqlite3.connect(store.path) as connection:
        saved = json.loads(connection.execute('SELECT state FROM runs WHERE id=?', ('older-issue',)).fetchone()[0])
    assert saved['verification']['issues'][0]['artifact'] == 'findings'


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


def test_rows_saved_with_null_current_stage_load_and_recover_on_startup(tmp_path):
    """feat/front 서버가 current_stage를 null로 저장한 실행도 읽히고, 서버 시작 복구가 멈추지 않는다."""
    store_root = tmp_path / "office"
    rows = []
    for run_id, status in (("null-stage-waiting", "awaiting_plan_approval"), ("null-stage-active", "researching")):
        payload = OfficeRun(
            request=OfficeRequest.model_validate(request_payload()), run_id=run_id, status=status,
        ).model_dump(mode="json")
        payload["current_stage"] = None
        rows.append(payload)
    store = insert_stored_state(store_root, rows[0])
    with sqlite3.connect(store.path) as connection:
        connection.execute("INSERT INTO runs(id, state) VALUES (?, ?)", (rows[1]["run_id"], json.dumps(rows[1], ensure_ascii=False)))

    client = TestClient(create_app(root=store_root))
    waiting = client.get("/api/office/runs/null-stage-waiting").json()
    assert waiting["status"] == "awaiting_plan_approval"
    assert waiting["current_stage"] == "planning"
    active = client.get("/api/office/runs/null-stage-active").json()
    assert active["status"] == "interrupted"
    assert active["resume_status"] == "researching"

