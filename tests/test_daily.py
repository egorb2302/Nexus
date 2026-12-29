from datetime import datetime

import pytest

from nexus.contracts import Node
from nexus.engine import handle
from nexus.inbox import timing
from nexus.local_files import SourceFault, note
from nexus.revisions import Document


def task(item: str, since: str, due: str | None = None) -> Document:
    return {
        "title": "Review",
        "status": "waiting",
        "waiting_since": since,
        "due_at": due,
        "source_ref": {"source_id": "notes", "item_id": item, "revision": 1},
    }


def test_exact_threshold() -> None:
    node = Node(id="waiting", type="filter_waiting", version=1, config={"hours": 48})
    older = task("A", "2026-01-04T08:59:59Z")
    exact = task("B", "2026-01-04T12:00:00+03:00")
    recent = task("C", "2026-01-04T09:00:01Z")
    _, rows = handle(node, {"tasks": [older, exact, recent]}, {"day": "2026-01-06"}, "test")
    assert rows == [older]


def test_rank_before_limit_and_respect_identity() -> None:
    node = Node(id="brief", type="compose_brief", version=2, config={"limit": 3})
    since = "2026-01-01T10:00:00Z"
    first = task("first", since, "2026-01-06T09:00:00+03:00")
    same_title = task("second", since, "2026-01-06T08:00:00Z")
    oldest = task("third", "2025-12-31T10:00:00Z")
    rows = [task("last", since), oldest, first, first, same_title]
    _, brief = handle(node, {"tasks": rows}, {"day": "2026-01-06"}, "test")
    assert brief["tasks"] == [first, same_title, oldest]


@pytest.mark.parametrize(
    ("due", "state"),
    [
        ("2026-01-06T08:59:59Z", "overdue"),
        ("2026-01-06T09:00:00Z", "today"),
        ("2026-01-06T23:59:59Z", "today"),
        ("2026-01-07T00:00:00Z", "upcoming"),
        (None, None),
    ],
)
def test_deadline_states(due: str | None, state: str | None) -> None:
    now = datetime.fromisoformat("2026-01-06T09:00:00Z")
    assert timing(task("A", "2026-01-04T08:00:00Z", due), now) == {
        "waiting_seconds": 49 * 3600,
        "due_state": state,
    }


@pytest.mark.parametrize(
    "line", ["due_at: 2026-01-01", "due_at: tomorrow", "status: done", "owner: me"]
)
def test_deadline_validation(line: str) -> None:
    raw = f"---\nstatus: waiting\nwaiting_since: 2026-01-02T09:00:00Z\n{line}\n---\nReview"
    with pytest.raises((ValueError, SourceFault)):
        note("A", raw)
