from pathlib import Path

from scripts import sheets_sync
from scripts import sheets_login


def test_reconcile_dry_run_only_scans_local_log_folders_and_never_writes(tmp_path, monkeypatch, capsys):
    logs = tmp_path / "logs"
    (logs / "local-run").mkdir(parents=True)
    (logs / "another-local-run").mkdir()
    calls = []

    monkeypatch.setattr(sheets_sync, "_validate_run", lambda folder: folder.name)
    monkeypatch.setattr(sheets_sync, "load_config", lambda _path: ({"schema": "team_v1"}, Path("config.json")))

    def preview(folder, _config, *, dry_run=False):
        calls.append((folder.name, dry_run))
        return {"status": "UNCHANGED", "written_cells": [], "skipped": []}

    monkeypatch.setattr(sheets_sync, "upload_team_run", preview)
    result = sheets_sync.main(["reconcile", "--dry-run", "--logs-dir", str(logs)])

    assert result == 0
    assert calls == [("another-local-run", True), ("local-run", True)]
    assert "Google 스프레드시트에는 기록하지 않았습니다." in capsys.readouterr().out


def test_push_uses_only_named_local_run_and_calls_write_path_only_after_confirmation(
    tmp_path, monkeypatch, capsys
):
    logs = tmp_path / "logs"
    (logs / "wanted-run").mkdir(parents=True)
    (logs / "other-run").mkdir()
    calls = []

    monkeypatch.setattr(sheets_sync, "_validate_run", lambda folder: folder.name)
    monkeypatch.setattr(sheets_sync, "load_config", lambda _path: ({"schema": "team_v1"}, Path("config.json")))

    def sync(folder, _config, *, dry_run=False):
        calls.append((folder.name, dry_run))
        return {"status": "UPDATE", "written_cells": ["'02'!E3"], "skipped": []}

    monkeypatch.setattr(sheets_sync, "upload_team_run", sync)
    monkeypatch.setattr("builtins.input", lambda _prompt: "yes")
    result = sheets_sync.main(["push", "wanted-run", "--logs-dir", str(logs)])

    assert result == 0
    assert calls == [("wanted-run", False)]
    assert "갱신: 1" in capsys.readouterr().out


def test_sync_cli_defaults_to_project_root_config_and_logs(tmp_path, monkeypatch, capsys):
    project = tmp_path / "project"
    (project / "logs" / "local-run").mkdir(parents=True)
    config_paths = []
    calls = []
    monkeypatch.setattr(sheets_sync, "PROJECT_ROOT", project)
    monkeypatch.setattr(sheets_sync, "_validate_run", lambda folder: folder.name)

    def load_config(path):
        config_paths.append(path)
        return {"schema": "team_v1"}, path

    monkeypatch.setattr(sheets_sync, "load_config", load_config)
    monkeypatch.setattr(sheets_sync, "upload_team_run", lambda folder, config, *, dry_run=False: (
        calls.append((folder, config, dry_run)) or {"status": "UNCHANGED", "written_cells": [], "skipped": []}
    ))

    assert sheets_sync.main(["reconcile", "--dry-run"]) == 0
    expected_config = (project / "google_sheets.export.json").resolve()
    assert config_paths == [expected_config]
    assert calls == [(project / "logs" / "local-run", expected_config, True)]
    capsys.readouterr()


def test_sync_cli_resolves_relative_config_and_logs_overrides_from_working_directory(tmp_path, monkeypatch, capsys):
    (tmp_path / "custom-logs" / "run-a").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sheets_sync, "_validate_run", lambda folder: folder.name)
    config_paths = []
    calls = []
    monkeypatch.setattr(sheets_sync, "load_config", lambda path: (config_paths.append(path) or {"schema": "team_v1"}, path))
    monkeypatch.setattr(sheets_sync, "upload_team_run", lambda folder, config, *, dry_run=False: (
        calls.append((folder, config, dry_run)) or {"status": "UNCHANGED", "written_cells": [], "skipped": []}
    ))

    assert sheets_sync.main([
        "push", "run-a", "--dry-run", "--logs-dir", "custom-logs", "--config", "private/config.json"
    ]) == 0
    assert config_paths == [(tmp_path / "private" / "config.json").resolve()]
    assert calls == [((tmp_path / "custom-logs" / "run-a").resolve(), config_paths[0], True)]
    capsys.readouterr()


def test_oauth_login_defaults_to_project_root_config(tmp_path, monkeypatch):
    project = tmp_path / "project"
    monkeypatch.setattr(sheets_login, "PROJECT_ROOT", project)
    monkeypatch.setattr("sys.argv", ["sheets_login.py"])
    config_paths = []
    monkeypatch.setattr(sheets_login, "login_desktop_oauth", lambda path: config_paths.append(path) or project / ".token")

    sheets_login.main()

    assert config_paths == [(project / "google_sheets.export.json").resolve()]
