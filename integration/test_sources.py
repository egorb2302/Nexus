import json
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from nexus import local_files
from nexus.database import StorageError, database
from nexus.delivery import finish
from nexus.sources import Sources
from nexus.storage import Store
from nexus.worker import deliver

from .test_execution import command, request
from .test_queue import pending, take


@pytest.fixture
def files(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    sample = Path("examples/sources")
    data = {
        "review.md": (sample / "notes/review.md").read_text(),
        "team.json": (sample / "calendar.json").read_text(),
    }
    monkeypatch.setenv("NEXUS_QUEUE", "1")
    monkeypatch.setenv(
        "NEXUS_SOURCE_FILES", '{"note":"review.md","events":"team.json","absent":"missing.md"}'
    )

    def read(name: str) -> str:
        if name not in data:
            raise OSError("private file detail")
        return data[name]

    monkeypatch.setattr(local_files, "read_file", read)
    return data


def connect(kind: str, alias: str) -> str:
    row = request(
        "sources", dict(idempotency_key=uuid4().hex, kind=kind, files=[alias]), 201
    ).json()
    assert row["freshness"] == "fresh" and row["revision"] == 1
    assert "files" not in row and "binding" not in row
    return str(row["id"])


def publish(
    notes: str, calendar: str, *, partial: bool = False, status: int = 201, max_items: int = 20
) -> str:
    graph = json.loads(Path("examples/morning.json").read_text())
    for node in graph["nodes"]:
        if node["type"] == "extract_tasks":
            node["config"]["maxItems"] = max_items
        if node["type"] in {"read_notes", "read_calendar"}:
            ref = notes if node["type"] == "read_notes" else calendar
            node.update(version=2, config={"sourceRef": ref})
        if partial and node["type"] == "merge":
            node.update(version=2, config={"onCalendarError": "partial"})
    draft = request(
        "workflows", dict(name="Local", graph=graph, idempotency_key=uuid4().hex), 201
    ).json()
    result = request(
        f"workflows/{draft['id']}/publish",
        dict(expected_revision=1, idempotency_key="publish"),
        status,
    ).json()
    return f"versions/{result.get('id')}/runs"


def start(path: str, *, dispatch: str = "manual", status: int = 202) -> str:
    result = request(
        path,
        dict(
            mode="dry_run",
            idempotency_key=uuid4().hex,
            dispatch=dispatch,
            input_refs=[{"dataset": "connected", "day": "2026-01-06"}],
        ),
        status,
    ).json()
    return f"runs/{result.get('run_id')}"


def test_selection_and_grants(files: dict[str, str]) -> None:
    assert "review.md" not in request("source-options").text
    for alias in ("absent", "unknown", "events", "../review.md"):
        response = request(
            "sources", dict(idempotency_key=uuid4().hex, kind="notes", files=["note", alias]), 422
        )
        assert "private" not in response.text and "review.md" not in response.text
    notes = connect("notes", "note")
    publish(notes, notes, status=403)
    with database().begin() as conn:
        with pytest.raises(StorageError) as error:
            Sources(Store(conn, uuid4())).items(UUID(notes))
        assert error.value.status == 404


@pytest.mark.parametrize("max_items", [1, 2])
def test_context_keeps_complete_notes(files: dict[str, str], max_items: int) -> None:
    files["review.md"] += "a" * 1600
    files["missing.md"] = files["review.md"].replace("Check the prototype", "First")
    notes = request(
        "sources", dict(idempotency_key=uuid4().hex, kind="notes", files=["note", "absent"]), 201
    ).json()["id"]
    path = start(publish(notes, connect("calendar", "events"), max_items=max_items))
    assert command(path, "execute") == "partial"
    step = request(f"{path}/steps").json()[3]
    assert step["usage"]["model_calls"] == 1
    assert step["warnings"] == ["extract:model_context_limit"]
    assert [t["source_ref"]["item_id"] for t in step["output"]] == ["absent", "note"][:max_items]


def test_revisions_and_provenance(files: dict[str, str]) -> None:
    notes = connect("notes", "note")
    events = connect("calendar", "events")
    path = publish(notes, events)
    old = start(path)
    files["review.md"] = files["review.md"].replace("Check the prototype", "New task")
    current = start(path)
    assert request(f"sources/{notes}").json()["revision"] == 2
    for run, revision, title in [(old, 1, "Check the prototype"), (current, 2, "New task")]:
        assert command(run, "execute") == "succeeded"
        snapshot = request(run).json()["snapshot"]
        assert snapshot["sources"]["notes"]["revision"] == revision
        assert title not in str(snapshot)
        brief = request(f"{run}/steps").json()[-2]["output"]
        assert brief["tasks"][0]["title"] == title
        assert brief["tasks"][0]["source_ref"] == {
            "source_id": notes,
            "item_id": "note",
            "revision": revision,
        }
        assert len(brief["events"]) == 1
        assert brief["events"][0]["source_ref"]["source_id"] == events
    with database().begin() as conn:
        conn.execute(
            text("""UPDATE sources SET last_success_at=now()-interval '25 hours'
                             WHERE id=:id"""),
            {"id": UUID(notes)},
        )
    assert request(f"sources/{notes}").json()["freshness"] == "stale"
    refreshed = request(f"sources/{notes}/refresh", {"idempotency_key": "refresh"}).json()
    assert refreshed["freshness"] == "fresh" and refreshed["revision"] == 2


def test_empty_and_failed_calendar(files: dict[str, str]) -> None:
    notes = connect("notes", "note")
    calendar = connect("calendar", "events")
    path = publish(notes, calendar)
    info = f"sources/{calendar}"
    files["team.json"] = "[]"
    empty = start(path)
    assert command(empty, "execute") == "succeeded"
    assert request(f"{info}/items").json() == []
    last = request(info).json()
    del files["team.json"]
    failed = start(path)
    assert command(failed, "execute") == "failed"
    fault = request(info).json()
    assert fault["freshness"] == "error" and fault["error_code"] == "file_unavailable"
    assert fault["last_success_at"] == last["last_success_at"]
    assert request(failed).json()["snapshot"]["sources"]["calendar"]["revision"] is None
    request(f"{info}/items", status=409)
    partial = start(publish(notes, calendar, partial=True))
    assert command(partial, "execute") == "partial"
    assert request(partial).json()["warnings"] == ["calendar:calendar_unavailable"]
    files["team.json"] = "[]"
    assert command(start(path), "execute") == "succeeded"
    assert request(info).json()["revision"] == last["revision"]


def test_revoke_fences_pending_and_purges_history(files: dict[str, str]) -> None:
    notes = connect("notes", "note")
    calendar = connect("calendar", "events")
    path = publish(notes, calendar)
    completed = start(path, dispatch="background")
    for _ in range(9):
        deliver(str(pending(completed)))
    assert len(request(f"{completed}/inbox").json()) == 1
    active = start(path, dispatch="background")
    for _ in range(8):
        deliver(str(pending(active)))
    delivery = pending(active)
    attempt = take(delivery)
    queued = start(path)
    info = f"sources/{notes}"
    assert request(f"{info}/revoke", {"idempotency_key": "stop"}).json()["freshness"] == "revoked"
    with database().begin() as conn:
        assert not finish(Store(conn), attempt, attempt.work.evaluate())
        assert not conn.scalar(
            text("SELECT count(*) FROM source_revisions WHERE source_id=:id"), {"id": UUID(notes)}
        )
        for run in (active, completed):
            args = {"id": UUID(run.split("/")[1])}
            assert not conn.scalar(text("SELECT count(*) FROM demo_inbox WHERE run_id=:id"), args)
            assert not conn.scalar(
                text("""SELECT count(*) FROM step_runs
                           WHERE run_id=:id AND (output IS NOT NULL OR narrative IS NOT NULL)"""),
                args,
            )
    deliver(str(delivery))
    for run in (active, queued):
        assert request(f"{run}/events").json()[-1]["status"] == "cancelled"
    for endpoint in (completed, f"{completed}/inbox", f"{completed}/steps", f"{info}/items"):
        request(endpoint, status=403)
    request(f"{info}/refresh", {"idempotency_key": "retry"}, 403)
    start(path, status=403)
    publish(notes, calendar, status=403)
    assert request(f"sources/{calendar}/items").json()


def test_replayed_source_commands_after_revoke(files: dict[str, str]) -> None:
    create = dict(kind="notes", files=["note"], idempotency_key=uuid4().hex)
    source = request("sources", create, 201).json()["id"]
    info = f"sources/{source}"
    refresh = {"idempotency_key": "check"}
    request(f"{info}/refresh", refresh)
    request(f"{info}/revoke", {"idempotency_key": "revoke"})
    request(f"{info}/refresh", refresh, 403)
    request("sources", create, 403)


@pytest.mark.parametrize(
    "catalog", ['{"events":"team.json"}', '{"events":"team.json","note":"other.md"}']
)
def test_changed_selection(
    files: dict[str, str], monkeypatch: pytest.MonkeyPatch, catalog: str
) -> None:
    notes = connect("notes", "note")
    calendar = connect("calendar", "events")
    path = publish(notes, calendar)
    active = start(path, dispatch="background")
    for _ in range(8):
        deliver(str(pending(active)))
    attempt = take(pending(active))
    queued = start(path, dispatch="background")
    monkeypatch.setenv("NEXUS_SOURCE_FILES", catalog)
    request(f"sources/{notes}/refresh", {"idempotency_key": "disabled"}, 403)
    state = request(f"sources/{notes}").json()
    assert state["freshness"] == "disabled" and state["error_code"] == "selection_changed"
    assert state["access_checked_at"] > state["last_success_at"]
    assert (
        next(row for row in request("sources").json() if row["id"] == notes)["freshness"]
        == "disabled"
    )
    request(f"{active}/steps", status=403)
    request(f"sources/{notes}/items", status=403)
    start(path, status=403)
    with database().begin() as conn:
        assert not finish(Store(conn), attempt, attempt.work.evaluate())
    deliver(str(pending(queued)))
    for run in (active, queued):
        assert request(f"{run}/events").json()[-1]["status"] == "cancelled"
