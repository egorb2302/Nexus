import json
from pathlib import Path

import pytest

from nexus import local_files as files
from nexus.revisions import digest

SAMPLES = Path("examples/sources")


@pytest.mark.parametrize(
    "name",
    [
        "../private.md",
        "/home/personal.md",
        r"C:\notes.md",
        "a/../b.md",
        ".hidden.md",
        "notes.txt",
        "a//b.md",
    ],
)
def test_invalid_catalog(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setenv("NEXUS_SOURCE_FILES", json.dumps({"chosen": name}))
    with pytest.raises(files.SourceFault, match="invalid_source_configuration"):
        files.allowed()


def test_selection_precedes_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_SOURCE_FILES", '{"a":"a.md","b":"b.md","team":"calendar.json"}')
    calls = []

    def read(path: str) -> str:
        calls.append(path)
        return (SAMPLES / "notes/review.md").read_text(encoding="utf-8")

    monkeypatch.setattr(files, "read_file", read)
    for choices in [["a", "private"], ["team"], ["a", "a"]]:
        with pytest.raises(files.SourceFault):
            files.select(choices, "notes")
    selection = files.select(["b"], "notes")
    with pytest.raises(files.SourceFault):
        files.collect(selection, digest({"b": "a.md"}))
    assert not calls
    assert files.collect(selection, digest(selection))[0]["waiting_since"] == "2026-01-04T08:00:00Z"
    assert calls == ["b.md"]


def test_normalized_events() -> None:
    calendar = files.events("a.json", (SAMPLES / "calendar.json").read_text())
    single = files.events("a.ics", (SAMPLES / "meeting.ics").read_text())
    assert single == calendar[:1]
    assert calendar[0]["starts_at"] == "2026-01-06T11:00:00Z"
    assert files.events("a.json", "[]") == []


@pytest.mark.parametrize(
    "field",
    [
        "RRULE:FREQ=DAILY",
        "RECURRENCE-ID:20260106T110000Z",
        "EXDATE:20260106T110000Z",
        "RDATE:20260107T110000Z",
    ],
)
def test_unsupported_recurrence(field: str) -> None:
    data = (SAMPLES / "meeting.ics").read_text().replace("END:VEVENT", field + "\nEND:VEVENT")
    with pytest.raises(files.SourceFault, match="unsupported_recurrence"):
        files.events("a.ics", data)


@pytest.mark.parametrize(
    "value",
    [
        "2026-01-06",
        "2026-01-06T11:00:00",
        "2026-01-06T12:00:00+04:65",
        "2026-01-32T11:00:00Z",
        "2026-02-29T11:00:00Z",
    ],
)
def test_invalid_dates(value: str) -> None:
    with pytest.raises(ValueError):
        files.instant(value)


def test_duplicate_ids_and_keys_fail() -> None:
    event = '{"id":"e","title":"A","starts_at":"2026-01-06T11:00:00Z"}'
    for raw in [f"[{event},{event}]", "[" + event.replace('"id":', '"id":"f","id":') + "]"]:
        with pytest.raises(files.SourceFault):
            files.events("a.json", raw)
