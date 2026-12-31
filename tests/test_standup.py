from datetime import datetime

from nexus.engine import standup
from nexus.local_files import note
from nexus.registry import catalog
from nexus.revisions import Document, digest


def test_published_n12_note_schemas_are_unchanged() -> None:
    schemas = catalog().data_types
    frozen = {key: schemas[key] for key in ("NoteList", "DatedNoteList")}
    assert digest(frozen) == "9c5563e92e9e544b9224954e7ad1718fe428a7c245eb211fee85927492bdb3df"


def test_standup_filters_individual_facts_and_uses_a_rolling_day() -> None:
    def fact(title: str, since: str = "2026-01-01T10:00:00Z", done: str = "") -> Document:
        fields = "status: done" if done else "status: waiting"
        if done:
            title = f"Done: {done} {title}"
        item = note(title, f"---\n{fields}\nwaiting_since: {since}\n---\n# {title}\nBody")
        return {**item, "source_ref": {"source_id": "notes", "item_id": title, "revision": 1}}

    notes = [
        fact("#"),
        fact("Plan:"),
        fact("Future", since="2026-01-06T09:00:01Z"),
        fact("Old", done="2026-01-05T09:00:00Z"),
        fact("Later", done="2026-01-06T09:00:01Z"),
        fact("Blocker: Review"),
        fact("Signed", done="2026-01-06T11:00:00+02:00"),
        fact("Undated", done="unknown"),
        fact("Plan: Ship"),
    ]
    facts = standup(notes + notes, datetime.fromisoformat("2026-01-06T09:00:00Z"))
    assert [item["title"] for item in facts] == ["Signed", "Review", "Ship"]
