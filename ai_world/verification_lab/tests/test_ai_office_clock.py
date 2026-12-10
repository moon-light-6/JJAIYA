from __future__ import annotations

import pytest

from verification_lab.ai_office.clock import ClockError, VirtualClock
from verification_lab.ai_office.config import default_config


def test_clock_advances_through_30_turns_and_15_workdays():
    clock = VirtualClock(default_config())
    snapshots = [clock.advance_turn() for _ in range(30)]
    assert snapshots[-1]["current_turn"] == 30
    assert snapshots[-1]["workday"] == 15
    assert snapshots[-1]["elapsed_virtual_minutes"] == 30 * 240
    assert snapshots[-1]["is_final_turn"] is True
    with pytest.raises(ClockError) as error:
        clock.advance_turn()
    assert error.value.code == "MAX_TURNS_REACHED"


def test_regular_meeting_turns_and_meeting_windows():
    clock = VirtualClock(default_config())
    meeting_turns = []
    windows = {}
    for _ in range(30):
        snapshot = clock.advance_turn()
        if snapshot["is_regular_meeting_turn"]:
            meeting_turns.append(snapshot["current_turn"])
        if snapshot["current_meeting_window"]:
            windows[snapshot["current_turn"]] = snapshot["current_meeting_window"]
    assert meeting_turns == [1, 5, 9, 13, 17, 21, 25, 29]
    assert windows[1] == {"meeting_turn": 1, "start_turn": 1, "end_turn": 4}
    assert windows[5] == {"meeting_turn": 5, "start_turn": 5, "end_turn": 8}
    assert windows[29] == {"meeting_turn": 29, "start_turn": 29, "end_turn": 30}
    assert windows[30] == windows[29]


def test_clock_snapshot_is_independent_and_json_serializable():
    clock = VirtualClock(default_config())
    snapshot = clock.advance_turn()
    snapshot["current_meeting_window"]["end_turn"] = -1
    assert clock.snapshot()["current_meeting_window"]["end_turn"] == 4
