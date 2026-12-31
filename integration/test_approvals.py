import asyncio
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from nexus import api, approvals
from nexus.api import app
from nexus.database import StorageError, database
from nexus.revisions import Document
from nexus.storage import Store

from .test_daily import daily, item
from .test_execution import command, prepare, request
from .test_sources import connect

PROPOSAL = dict(recipient="owner@example.test", text="Exact\ntext  ", idempotency_key="first")


def saved(sources: tuple[str, str] | None = None) -> str:
    path = daily(sources=sources)
    assert command(path, "execute") in {"partial", "succeeded"}
    return f"{item(path)}/approvals"


def decision(row: Document, name: str = "approve", status: int = 200) -> Document:
    body = dict(decision=name, payload_hash=row["payload_hash"], idempotency_key=name)
    result: Document = request(f"approvals/{row['id']}/decision", body, status).json()
    return result


def confirmation(row: Document, key: str = "once") -> Document:
    return dict(payload_hash=row["payload_hash"], idempotency_key=key)


def test_unfinished_sample_blocks_downgrade(monkeypatch: pytest.MonkeyPatch) -> None:
    version = request(prepare("daily")).json()["workflow_version_id"]
    with monkeypatch.context() as patch:
        patch.setattr(api, "finish_preview", lambda run: None)
        receipt = request(
            f"versions/{version}/sample-inbox", {"idempotency_key": "unfinished"}, 202
        ).json()
    run = f"runs/{receipt['run_id']}"
    assert request(run).json()["status"] == "queued"
    script = ScriptDirectory.from_config(Config("alembic.ini")).get_revision("0009")
    assert script is not None
    with database().connect() as conn, Operations.context(MigrationContext.configure(conn)):
        with pytest.raises(DBAPIError, match="Finish or cancel sample Inbox runs"):
            script.module.downgrade()
    api.resume_previews()
    assert request(run).json()["status"] == "succeeded"
    assert len(request(f"{run}/inbox").json()) == 1
    with database().connect() as conn, Operations.context(MigrationContext.configure(conn)):
        if not conn.scalar(text("SELECT EXISTS (SELECT FROM approval_events)")):
            script.module.downgrade()
            assert conn.scalar(text("SELECT to_regclass('approvals')")) is None
            conn.rollback()


def test_second_workflow_notes_only() -> None:
    version = request(prepare("brief")).json()["workflow_version_id"]
    receipt = request(
        f"versions/{version}/sample-inbox", {"idempotency_key": "notes-only"}, 202
    ).json()
    run = f"runs/{receipt['run_id']}"
    assert request(run).json()["status"] == "succeeded"
    assert len(request(f"{run}/steps").json()) == 4
    brief = request(item(run)).json()["brief"]
    assert brief["tasks"] and brief["events"] == []
    path = f"{item(run)}/approvals"
    row = request(path, PROPOSAL).json()
    assert decision(row, "reject")["status"] == "rejected"
    assert request(item(run)).json()["brief"] == brief


def test_edit_invalidates_approval_and_rejection_keeps_inbox() -> None:
    path = saved()
    original = request(path.removesuffix("/approvals")).json()
    assert request(path).json() == []
    first = request(path, PROPOSAL).json()
    assert first["text"] == PROPOSAL["text"] and first["status"] == "pending"
    assert datetime.fromisoformat(first["expires_at"]) - datetime.fromisoformat(
        first["created_at"]
    ) == timedelta(hours=24)
    assert request(path, PROPOSAL).json() == first
    request(path, {**PROPOSAL, "text": "edited"}, 409)
    assert decision(first)["status"] == "approved"
    edit = dict(
        PROPOSAL, recipient="new@example.test", previous_id=first["id"], idempotency_key="edit"
    )
    second = request(path, edit).json()
    assert second["changed_fields"] == ["recipient"] and second["revision"] == 2
    assert second["payload_hash"] != first["payload_hash"]
    assert decision(first)["status"] == "superseded"
    request(f"approvals/{first['id']}/simulate", confirmation(first), 409)
    request(path, {**edit, "idempotency_key": "stale"}, 409)
    decision({**second, "payload_hash": first["payload_hash"]}, "approve", 409)
    assert decision(second, "return")["status"] == "returned"
    third = request(
        path, dict(edit, text="Exact\ntext ", previous_id=second["id"], idempotency_key="three")
    ).json()
    assert third["changed_fields"] == ["text"]
    assert decision(third, "reject")["status"] == "rejected"
    decision(third, "approve", 409)
    request(f"approvals/{third['id']}/simulate", confirmation(third), 409)
    assert request(path.removesuffix("/approvals")).json() == original
    assert [r["revision"] for r in request(path).json()] == [3, 2, 1]


@pytest.mark.parametrize("approved", [True, False])
def test_expiration_and_new_revision(approved: bool) -> None:
    path = saved()
    row = request(path, PROPOSAL).json()
    if approved:
        decision(row)
    with database().begin() as conn:
        conn.execute(
            text("UPDATE approvals SET expires_at=clock_timestamp() WHERE id=:id"),
            {"id": UUID(row["id"])},
        )
    if approved:
        request(f"approvals/{row['id']}/simulate", confirmation(row), 409)
    else:
        decision(row, "approve", 409)
    assert request(path).json()[0]["status"] == "expired"
    renewed = request(path, dict(PROPOSAL, previous_id=row["id"], idempotency_key="renew")).json()
    assert renewed["status"] == "pending" and renewed["payload_hash"] != row["payload_hash"]


def test_single_effect_across_racing_commands() -> None:
    path = saved()
    row = decision(request(path, PROPOSAL).json())
    target = f"approvals/{row['id']}/simulate"
    request(target, dict(confirmation(row), payload_hash="0" * 64), 409)

    async def race() -> list[httpx.Response]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1/api/v1/") as c:
            return list(
                await asyncio.gather(
                    *(c.post(target, json=confirmation(row, key)) for key in ["one", "two"])
                )
            )

    results = asyncio.run(race())
    assert sorted(r.status_code for r in results) == [200, 409]
    key = "one" if results[0].status_code == 200 else "two"
    receipt = request(target, confirmation(row, key)).json()
    assert receipt == request(path).json()[0]
    assert receipt["status"] == "simulated" and receipt["simulated_at"]
    with database().connect() as conn:
        events = conn.scalars(
            text("""SELECT status FROM approval_events
                                     WHERE approval_id=:id ORDER BY recorded_at"""),
            {"id": UUID(row["id"])},
        )
        assert list(events) == ["pending", "approved", "simulated"]
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.delete("/api/v1/" + path.removesuffix("/approvals")).status_code == 204
    request(target, confirmation(row, key), 404)
    request(path, PROPOSAL, 404)


def test_source_access_checked_again_and_payload_purged(
    files: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    notes = connect("notes", "note")
    path = saved((notes, connect("calendar", "events")))
    first = request(path, PROPOSAL).json()
    row = decision(
        request(path, dict(PROPOSAL, previous_id=first["id"], idempotency_key="next")).json()
    )
    target = f"approvals/{row['id']}/simulate"
    with monkeypatch.context() as patch:
        patch.setenv("NEXUS_SOURCE_FILES", "{}")
        request(path, status=403)
        request(target, confirmation(row), 403)
        decision(row, "approve", 403)
    request(f"sources/{notes}/revoke", {"idempotency_key": "revoke"})
    request(path, PROPOSAL, 404)
    decision(row, "approve", 404)
    request(target, confirmation(row), 404)
    with database().connect() as conn:
        assert not conn.scalar(
            text("SELECT 1 FROM approvals WHERE run_id=:run"), {"run": UUID(row["run_id"])}
        )
        receipts = conn.scalars(
            text("""SELECT response FROM commands
            WHERE operation IN (:create,:decision)"""),
            {"create": f"proposal:{row['run_id']}:save", "decision": f"decision:{row['id']}"},
        )
        assert [set(r) for r in receipts] == [{"id"}] * 3


def test_owner_pin_and_downgrade_guard() -> None:
    path = saved()
    row = decision(request(path, PROPOSAL).json())
    script = ScriptDirectory.from_config(Config("alembic.ini")).get_revision("0009")
    assert script is not None
    with database().connect() as conn, Operations.context(MigrationContext.configure(conn)):
        with pytest.raises(StorageError) as error:
            approvals.history(Store(conn, uuid4()), UUID(row["run_id"]), "save")
        assert error.value.status == 404
        conn.execute(text("UPDATE simulation_grants SET grant_id=gen_random_uuid()"))
        with pytest.raises(StorageError) as error:
            approvals.simulate(
                Store(conn),
                UUID(row["id"]),
                approvals.Confirmation.model_validate(confirmation(row)),
            )
        assert error.value.status == 409
        history = approvals.history(Store(conn), UUID(row["run_id"]), "save")
        assert history[0]["status"] == "expired"
        conn.execute(text("DELETE FROM simulation_grants"))
        with pytest.raises(StorageError) as error:
            approvals.history(Store(conn), UUID(row["run_id"]), "save")
        assert error.value.status == 403
        conn.rollback()
        with pytest.raises(DBAPIError, match="Cannot remove approval history"):
            script.module.downgrade()


def test_invalid_proposals_and_dry_run() -> None:
    path = prepare("daily")
    assert command(path, "execute") == "succeeded"
    target = f"{item(path)}/approvals"
    request(target, PROPOSAL, 404)
    for fields in (
        {"text": "  "},
        {"recipient": "a\nb"},
        {"text": "a\x00"},
        {"version_id": str(uuid4())},
    ):
        request(target, {**PROPOSAL, **fields}, 422)
