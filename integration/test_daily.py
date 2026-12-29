import json
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from nexus.api import app
from nexus.database import StorageError, database
from nexus.demo import WEEK_ID
from nexus.inbox import detail, feed
from nexus.revisions import Document
from nexus.storage import Store
from nexus.worker import deliver

from .test_execution import command, prepare, request
from .test_queue import pending
from .test_sources import connect


def daily(
    *,
    scenario: str = "normal",
    day: str = "2026-01-06",
    missing: str | None = None,
    background: bool = False,
    sources: tuple[str, str] | None = None,
) -> str:
    graph = json.loads(Path("examples/daily.json").read_text())
    ref = {"dataset": WEEK_ID, "day": day}
    if missing:
        ref["unavailable"] = missing
    if sources:
        ref["dataset"] = "connected"
        nodes = {n["id"]: n for n in graph["nodes"]}
        nodes["notes"].update(version=3, config={"sourceRef": sources[0]})
        nodes["calendar"].update(version=2, config={"sourceRef": sources[1]})
        nodes["extract"]["version"] = 2
    draft = request(
        "workflows", dict(idempotency_key=uuid4().hex, name="Daily", graph=graph), 201
    ).json()
    version = request(
        f"workflows/{draft['id']}/publish", dict(idempotency_key="v1", expected_revision=1), 201
    ).json()
    path = f"versions/{version['id']}/runs"
    body: Document = dict(
        idempotency_key="once",
        input_refs=[ref],
        mode="local",
        dispatch="background" if background else "manual",
        model={"scenario": scenario},
    )
    receipt = request(path, body, 202).json()
    assert request(path, body, 202).json() == receipt
    request(path, {**body, "mode": "dry_run"}, 409)
    return f"runs/{receipt['run_id']}"


def item(path: str) -> str:
    return f"inbox/{path.split('/')[1]}/save"


def linked(url: str) -> Document:
    assert url.startswith("/api/v1/inbox/")
    result: Document = request(url.removeprefix("/api/v1/")).json()
    return result


@pytest.mark.parametrize("scenario", ["normal", "unavailable", "invalid"])
def test_reference_tuesday(scenario: str) -> None:
    path = daily(scenario=scenario)
    state = "succeeded" if scenario == "normal" else "partial"
    assert command(path, "execute") == command(path, "execute", "again") == state
    inbox = request("inbox?limit=1").json()
    assert len(inbox) == 1 and inbox[0]["run_id"] == path.split("/")[1]
    row = linked(inbox[0]["url"])
    assert row["simulated"] and row["status"] == state
    assert row["item_id"] == f"local/{row['run_id']}/save"
    assert len(request(f"{path}/inbox").json()) == 1
    (task,) = row["brief"]["tasks"]
    (meeting,) = row["brief"]["events"]
    assert task["source_ref"]["item_id"] == "A" and task["waiting_seconds"] == 49 * 3600
    assert linked(task["source_url"])["text"].startswith("Waiting on my review")
    assert meeting["starts_at"] == "2026-01-06T11:00:00Z"
    assert linked(meeting["source_url"])["title"] == "Design review"
    assert bool(row["warnings"]) == (state == "partial")
    if scenario == "unavailable":
        assert row["narrative"] is None and len(row["warnings"]) == 2
    else:
        assert row["narrative"]
    request(f"{item(path)}/tasks/1", status=404)
    request(f"{item(path)}/events/-1", status=404)
    request(f"{item(path)}/notes/0", status=422)
    request("inbox?limit=101", status=422)


@pytest.mark.parametrize(
    "fixture",
    [
        "INSERT INTO run_inputs VALUES ('local')",
        """INSERT INTO workflows VALUES ('{"nodes":[{"type":"read_notes","version":3}]}')""",
        """INSERT INTO versions VALUES ('{"nodes":[{"type":"extract_tasks","version":2}]}')""",
        """INSERT INTO versions VALUES ('{"nodes":[{"type":"compose_brief","version":2}]}')""",
        """INSERT INTO source_revisions VALUES ('[{"due_at":"2026-01-06T09:00:00Z"}]')""",
    ],
)
def test_each_downgrade_guard(fixture: str) -> None:
    script = ScriptDirectory.from_config(Config("alembic.ini")).get_revision("0007")
    assert script is not None
    with database().connect() as conn, Operations.context(MigrationContext.configure(conn)):
        conn.exec_driver_sql("CREATE TEMP TABLE run_inputs(mode text)")
        conn.exec_driver_sql("CREATE TEMP TABLE workflows(graph jsonb)")
        conn.exec_driver_sql("CREATE TEMP TABLE versions(graph jsonb)")
        conn.exec_driver_sql("CREATE TEMP TABLE source_revisions(items jsonb)")
        conn.exec_driver_sql(fixture)
        with pytest.raises(DBAPIError, match="Cannot remove daily brief support"):
            script.module.downgrade()


def test_delivery_once_and_workspace_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_QUEUE", "1")
    path = daily(background=True, scenario="unavailable")
    for _ in range(9):
        delivery = str(pending(path))
        deliver(delivery)
        deliver(delivery)
    assert request(item(path)).json()["status"] == "partial"
    assert len(request(f"{path}/inbox").json()) == 1
    with database().connect() as conn:
        other = Store(conn, uuid4())
        assert not feed(other, 20, 0)
        with pytest.raises(StorageError) as error:
            detail(other, UUID(path.split("/")[1]), "save")
        assert error.value.status == 404
    demo = prepare("daily", dispatch="background")
    for _ in range(9):
        deliver(str(pending(demo)))
    assert request(f"{demo}/inbox").json()
    request(item(demo), status=404)
    assert request("inbox?limit=1").json()[0]["run_id"] == path.split("/")[1]


def test_empty_partial_and_required() -> None:
    empty = daily(day="2026-01-11")
    assert command(empty, "execute") == "succeeded"
    row = request(item(empty)).json()
    assert not row["brief"]["events"] and not row["warnings"]
    assert all(s["status"] == "empty" for s in row["sources"])
    partial = daily(missing="calendar")
    assert command(partial, "execute") == "partial"
    row = request(item(partial)).json()
    assert row["warnings"] == ["calendar:calendar_unavailable"]
    assert row["brief"]["tasks"] and not row["brief"]["events"]
    assert request("inbox?limit=1&offset=1").json()[0]["run_id"] == empty.split("/")[1]
    failed = daily(missing="notes")
    assert command(failed, "execute") == "failed"
    request(item(failed), status=404)


def test_delete_is_local_and_replay_safe() -> None:
    path = daily()
    assert command(path, "execute") == "succeeded"
    link = item(path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        for _ in range(2):
            assert client.delete(f"/api/v1/{link}").status_code == 204
    assert command(path, "execute", "new") == "succeeded"
    request(link, status=404)
    request(f"{link}/tasks/0", status=404)
    assert not request(f"{path}/inbox").json()
    assert request(f"{path}/steps").json()[-2]["output"]["tasks"]


def test_pinned_sources_and_removal(files: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    data = files
    data["review.md"] = data["review.md"].replace(
        "status:", "due_at: 2026-01-06T11:30:00+03:00\nstatus:"
    )
    notes, calendar = connect("notes", "note"), connect("calendar", "events")
    previous = request(f"sources/{calendar}").json()["last_success_at"]
    del data["team.json"]
    path = daily(sources=(notes, calendar), scenario="unavailable")
    data["review.md"] = data["review.md"].replace("Check the prototype", "New title")
    request(f"sources/{notes}/refresh", {"idempotency_key": "new"})
    assert command(path, "execute") == "partial"
    row = request(item(path)).json()
    (task,) = row["brief"]["tasks"]
    assert task["due_at"] == "2026-01-06T08:30:00Z" and task["due_state"] == "overdue"
    assert task["title"] == "Check the prototype"
    assert "Check the prototype" in linked(task["source_url"])["text"]
    info = next(s for s in row["sources"] if s["kind"] == "calendar")
    assert info["error_code"] == "file_unavailable" and info["source_id"] == calendar
    assert info["last_success_at"].replace("+00:00", "Z") == previous
    url = task["source_url"].removeprefix("/api/v1/")
    with monkeypatch.context() as patch:
        patch.setenv("NEXUS_SOURCE_FILES", "{}")
        assert row["run_id"] not in request("inbox").text
        request(item(path), status=403)
        request(url, status=403)
    request(f"sources/{notes}/revoke", {"idempotency_key": "revoke"})
    request(url, status=403)
    assert row["run_id"] not in request("inbox").text
    with database().connect() as conn:
        assert not conn.scalar(
            text("SELECT count(*) FROM local_inbox WHERE run_id=:run"), {"run": UUID(row["run_id"])}
        )
