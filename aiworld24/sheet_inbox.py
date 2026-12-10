"""A single-PC inbox watcher for completed AI World run logs.

The watcher never changes an inbox run folder.  It records only successful
uploads in a small local state file, so a restart does not resend a completed
run ID.  All Google access remains in :mod:`aiworld24.sheets_export`.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .sheets_export import (
    AuthenticationRequired,
    AwaitingRegistration,
    ExportError,
    aggregate_run,
    upload_run,
)


REQUIRED_LOG_FILES = ("meta.json", "truth.jsonl", "summary.json")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _http_status(error: BaseException) -> int | None:
    response = getattr(error, "resp", None)
    status = getattr(response, "status", None)
    return status if isinstance(status, int) else None


@dataclass
class InboxWatcher:
    """Poll direct child run folders and send each successful run at most once."""

    inbox: Path
    config_path: Path
    poll_seconds: float = 5.0
    stability_seconds: float = 10.0
    state_path: Path | None = None
    state_scope: str | None = None
    uploader: Callable[[str | Path, str | Path], dict[str, Any]] = upload_run
    emit: Callable[[str], None] = print
    clock: Callable[[], float] = time.monotonic
    _observed: dict[Path, tuple[tuple[tuple[str, int, int], ...], float]] = field(default_factory=dict, init=False)
    _reported: set[tuple[str, str]] = field(default_factory=set, init=False)
    _state: dict[str, Any] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        self.inbox = Path(self.inbox)
        self.config_path = Path(self.config_path)
        if self.poll_seconds <= 0:
            raise ValueError("poll_seconds must be greater than zero")
        if self.stability_seconds < 0:
            raise ValueError("stability_seconds cannot be negative")
        if self.state_path is None:
            self.state_path = self.inbox / ".sheet_inbox_state.json"
        else:
            self.state_path = Path(self.state_path)
        self.inbox.mkdir(parents=True, exist_ok=True)
        self._state = self._load_state()

    def _load_state(self) -> dict[str, Any]:
        if not self.state_path.is_file():
            return {"version": 2, "spreadsheet_id": self.state_scope, "succeeded": {}}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            succeeded = data.get("succeeded") if isinstance(data, dict) else None
            if not isinstance(succeeded, dict):
                raise ValueError("missing succeeded mapping")
            recorded_scope = data.get("spreadsheet_id")
            if self.state_scope and recorded_scope != self.state_scope:
                raise ValueError(
                    f"state belongs to spreadsheet {recorded_scope!r}, not {self.state_scope!r}"
                )
            return {"version": 2, "spreadsheet_id": self.state_scope, "succeeded": succeeded}
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self.emit(f"[WARN] Cannot read inbox state {self.state_path}: {exc}; no runs are treated as sent.")
            return {"version": 2, "spreadsheet_id": self.state_scope, "succeeded": {}}

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        temporary.write_text(json.dumps(self._state, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.state_path)

    @staticmethod
    def _fingerprint(folder: Path) -> tuple[tuple[str, int, int], ...] | None:
        entries: list[tuple[str, int, int]] = []
        for name in REQUIRED_LOG_FILES:
            path = folder / name
            if not path.is_file():
                return None
            stat = path.stat()
            entries.append((name, stat.st_size, stat.st_mtime_ns))
        return tuple(entries)

    def _say_once(self, kind: str, key: str, message: str) -> None:
        marker = (kind, key)
        if marker not in self._reported:
            self._reported.add(marker)
            self.emit(message)

    def _ready(self, folder: Path) -> bool:
        fingerprint = self._fingerprint(folder)
        if fingerprint is None:
            missing = [name for name in REQUIRED_LOG_FILES if not (folder / name).is_file()]
            self._say_once("copying", str(folder), f"[COPYING] {folder.name}: waiting for {', '.join(missing)}")
            return False
        now = self.clock()
        prior = self._observed.get(folder)
        if prior is None or prior[0] != fingerprint:
            self._observed[folder] = (fingerprint, now)
            self._reported.discard(("copying", str(folder)))
            if self.stability_seconds > 0:
                self.emit(f"[COPYING] {folder.name}: files changed; waiting {self.stability_seconds:g}s for copy to finish")
                return False
        stable_since = self._observed[folder][1]
        if now - stable_since < self.stability_seconds:
            return False
        return True

    def _mark_succeeded(self, run_id: str, folder: Path,
                        fingerprint: tuple[tuple[str, int, int], ...] | None = None) -> None:
        record = {"folder": str(folder.resolve()), "sent_at": _utc_now()}
        if fingerprint is not None:
            record["fingerprint"] = [list(entry) for entry in fingerprint]
        self._state["succeeded"][run_id] = record
        self._save_state()

    def scan_once(self) -> None:
        """Inspect every direct child directory once; safe to call from tests."""
        try:
            folders = sorted((path for path in self.inbox.iterdir() if path.is_dir()), key=lambda path: path.name)
        except OSError as exc:
            self.emit(f"[RETRY] Cannot inspect inbox {self.inbox}: {exc}")
            return
        for folder in folders:
            try:
                if not self._ready(folder):
                    continue
                aggregate = aggregate_run(folder)
                run_id = aggregate.run_id
                fingerprint = self._fingerprint(folder)
                succeeded = self._state["succeeded"].get(run_id)
                if succeeded is not None:
                    prior_fingerprint = succeeded.get("fingerprint") if isinstance(succeeded, dict) else None
                    current_fingerprint = [list(entry) for entry in fingerprint] if fingerprint is not None else None
                    if prior_fingerprint is None or prior_fingerprint == current_fingerprint:
                        self._say_once("skip", run_id, f"[SKIP] {run_id}: already sent successfully; preserving inbox folder")
                        continue
                    self._say_once("changed", run_id, f"[UPDATE] {run_id}: source log files changed; syncing the existing run again")
                result = self.uploader(folder, self.config_path)
                self._mark_succeeded(run_id, folder, fingerprint)
                count = len(result.get("written_cells", [])) if isinstance(result, dict) else 0
                self.emit(f"[SENT] {run_id}: updated {count} configured result cells")
            except AwaitingRegistration as exc:
                self._say_once("wait", folder.name, f"[WAIT] {folder.name}: {exc}; will check again")
            except AuthenticationRequired as exc:
                self._say_once("auth", folder.name, f"[AUTH] {folder.name}: {exc}")
            except ExportError as exc:
                self._say_once("failed", folder.name, f"[FAILED] {folder.name}: {exc}")
            except OSError as exc:
                self._say_once("retry", folder.name, f"[RETRY] {folder.name}: {exc}; will retry")
            except Exception as exc:  # Network/API errors must not lose the local logs.
                status = _http_status(exc)
                if status in (401, 403):
                    self._say_once("auth", folder.name, f"[AUTH] {folder.name}: Google rejected credentials ({status}); run sheets_login.py after fixing access")
                else:
                    self._say_once("retry", folder.name, f"[RETRY] {folder.name}: {exc}; will retry")

    def run_forever(self) -> None:
        self.emit(f"[WATCH] Watching {self.inbox} every {self.poll_seconds:g}s; Ctrl+C stops the watcher")
        try:
            while True:
                self.scan_once()
                time.sleep(self.poll_seconds)
        except KeyboardInterrupt:
            self.emit("[STOP] Sheet inbox watcher stopped")
