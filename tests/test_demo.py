import json
import subprocess
import sys
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from nexus.demo import MONDAY, REFERENCE, FrozenClock, RecordedModel, run_demo, synthetic_day
from nexus.domain import Snapshot, SourceRef, preview

NOW = datetime.fromisoformat(REFERENCE)
TUESDAY = synthetic_day(NOW.date())


def cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "nexus", *args], capture_output=True, text=True, timeout=10
    )


def test_reference_cli_is_repeatable() -> None:
    first = cli("--json")
    second = cli("--at", REFERENCE, "--json")
    assert first.returncode == second.returncode == 0
    assert first.stdout == second.stdout
    data = json.loads(first.stdout)
    assert data["mode"] == "demo" and data["simulated"] is True
    assert data["dataset"] == "synthetic-2026-W02-v1"
    assert data["model"] == "recorded-titles-v1"
    assert data["as_of"] == NOW.isoformat()
    (task,) = data["tasks"]
    assert task["source_ref"] == {"source_id": "notes", "item_id": "A", "revision": 1}
    assert task["title"] == "Review the launch checklist"
    assert NOW - datetime.fromisoformat(task["waiting_since"]) == timedelta(hours=49)
    (event,) = data["meetings"]
    assert event["source_ref"] == {
        "source_id": "calendar",
        "item_id": "2026-01-06",
        "revision": 1,
    }
    assert event["starts_at"] == "2026-01-06T11:00:00+00:00"


def test_changes_with_input_at_same_instant() -> None:
    original = preview(TUESDAY, NOW, RecordedModel())
    changed = preview(replace(TUESDAY, notes=TUESDAY.notes[2:]), NOW, RecordedModel())
    assert original.tasks and not changed.tasks
    assert original.meetings == changed.meetings


def test_strict_boundary_and_event_window() -> None:
    at_limit = run_demo(FrozenClock(NOW + timedelta(hours=1)))
    assert [t.source_ref.item_id for t in at_limit.tasks] == ["A"]
    later = run_demo(FrozenClock(NOW + timedelta(hours=2)))
    assert [t.source_ref.item_id for t in later.tasks] == ["A", "B"]
    assert len(later.meetings) == 1
    assert not run_demo(FrozenClock(NOW + timedelta(hours=2, seconds=1))).meetings


def test_week() -> None:
    for index, ids in enumerate([[], ["A"], ["B", "D"], ["D"], [], ["E"], []]):
        now = NOW + timedelta(days=index - 1)
        assert now.date() == MONDAY + timedelta(days=index)
        day = run_demo(FrozenClock(now))
        assert [task.source_ref.item_id for task in day.tasks] == ids
        assert len(day.meetings) == int(index < 5)


def test_same_title_distinct_refs_oldest_five() -> None:
    notes = tuple(
        replace(
            TUESDAY.notes[0],
            source_ref=SourceRef("notes", str(i), 1),
            waiting_since=NOW - timedelta(hours=50 + i),
        )
        for i in range(6)
    )
    result = preview(Snapshot(notes, ()), NOW, RecordedModel())
    assert [task.source_ref.item_id for task in result.tasks] == ["5", "4", "3", "2", "1"]


def test_missing_recording_is_explicit() -> None:
    unknown = replace(TUESDAY.notes[0], text="new synthetic note")
    with pytest.raises(ValueError, match="No demo recording"):
        preview(Snapshot((unknown,), ()), NOW, RecordedModel())


def test_conflicting_duplicates_are_rejected() -> None:
    note = TUESDAY.notes[0]
    with pytest.raises(ValueError, match="Conflicting records"):
        preview(Snapshot((note, replace(note, status="done")), ()), NOW, RecordedModel())


def test_same_instant_different_offset() -> None:
    local = cli("--json", "--at", "2026-01-06T13:00:00+04:00")
    assert local.returncode == 0
    assert local.stdout == cli("--json").stdout


def test_human_output_shows_time_beyond_threshold() -> None:
    result = cli("--at", "2026-01-06T10:01Z")
    assert result.returncode == 0
    assert "48h 01m" in result.stdout


@pytest.mark.parametrize(
    "at",
    [
        "2026-01-06T09:00",
        "2026-01-12T00:00Z",
        "bad",
        "2026-01-06T09:00:00+00:60",
        "2026-01-06X09:00Z",
        "2026-01-06T09:00:00-24:00",
    ],
)
def test_invalid_time(at: str) -> None:
    result = cli("--at", at)
    assert result.returncode == 2
    assert "error:" in result.stderr and "Traceback" not in result.stderr
    assert not result.stdout
