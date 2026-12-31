import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from uuid import UUID, uuid4

import httpx
import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy.exc import DBAPIError
from starlette.types import Message

from nexus.api import app, resume_previews
from nexus.database import StorageError, database
from nexus.demo import WEEK_ID
from nexus.execution import Execution
from nexus.registry import Catalog
from nexus.revisions import Command, Document
from nexus.storage import Store


def request(path: str, body: Document | None = None, status: int = 200) -> httpx.Response:
    async def perform() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1/api/v1/") as c:
            return await c.request("POST" if body else "GET", path, json=body)

    response = asyncio.run(perform())
    assert response.status_code == status, response.text
    return response


def prepare(
    name: str = "morning",
    *,
    partial: bool = False,
    unavailable: str | None = None,
    day: str = "2026-01-06",
    disable_tasks: bool = False,
    dispatch: str = "manual",
) -> str:
    graph = json.loads(Path(f"examples/{name}.json").read_text(encoding="utf-8"))
    if disable_tasks:
        graph["nodes"][4].update(type="condition", config={"operator": "at_least", "count": 10})
        graph["edges"][4]["from"] = "waiting.yes"
    if partial:
        merge = next(node for node in graph["nodes"] if node["type"] == "merge")
        merge.update(version=2, config={"onCalendarError": "partial"})
    workflow = request(
        "workflows", dict(idempotency_key=uuid4().hex, name="Execution", graph=graph), 201
    ).json()
    version = request(
        f"workflows/{workflow['id']}/publish",
        dict(idempotency_key="publish", expected_revision=1),
        201,
    ).json()
    ref = {"dataset": WEEK_ID, "day": day}
    if unavailable:
        ref["unavailable"] = unavailable
    run = request(
        f"versions/{version['id']}/runs",
        dict(idempotency_key="start", input_refs=[ref], mode="dry_run", dispatch=dispatch),
        202,
    ).json()
    return f"runs/{run['run_id']}"


def command(path: str, action: str, key: str = "key") -> str:
    result = request(f"{path}/{action}", {"idempotency_key": key}).json()
    return str(result["status"])


def test_resume_after_last_event_id() -> None:
    path = prepare()
    assert command(path, "execute") == "succeeded"
    history = request(f"{path}/events").json()

    async def stream(cursor: str, after: int = 0) -> httpx.Response:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1/api/v1/"
        ) as client:
            return await client.get(
                f"{path}/events?after={after}",
                headers={"Accept": "text/event-stream", "Last-Event-ID": cursor},
            )

    for cursor, after in [(0, 0), (3, 1), (1, 4), (len(history), 0)]:
        response = asyncio.run(stream(str(cursor), after))
        assert response.headers["content-type"].startswith("text/event-stream")
        frames = response.text.strip().split("\n\n")
        assert frames.pop() == "event: end\ndata: complete"
        expected = history[max(cursor, after) :]
        assert [int(f.splitlines()[0][4:]) for f in frames] == [e["sequence"] for e in expected]
        assert [json.loads(f.splitlines()[1][6:]) for f in frames] == expected
    for invalid in ("-1", "2147483648", "invalid"):
        assert asyncio.run(stream(invalid)).status_code == 422


def test_disconnect_during_preview(monkeypatch: pytest.MonkeyPatch) -> None:
    version = request(prepare()).json()["workflow_version_id"]
    waiting = Event()
    resume = Event()
    current: list[UUID] = []
    advance = Execution.advance

    def pause(job: Execution, catalog: Catalog, *, timed: bool = False) -> Document:
        if not current:
            current.append(job.run_id)
        elif not waiting.is_set():
            waiting.set()
            assert resume.wait(10)
        return advance(job, catalog, timed=timed)

    async def disconnect() -> None:
        received = asyncio.Event()

        async def receive() -> Document:
            await received.wait()
            return {"type": "http.disconnect"}

        async def send(message: Message) -> None:
            if message.get("body", b"").startswith(b"id: 1\n"):
                received.set()

        async with asyncio.timeout(5):
            await app(
                {
                    "type": "http",
                    "method": "GET",
                    "path": f"/api/v1/runs/{current[0]}/events",
                    "headers": [(b"host", b"127.0.0.1"), (b"accept", b"text/event-stream")],
                    "query_string": b"",
                },
                receive,
                send,
            )
        assert received.is_set()

    monkeypatch.setattr(Execution, "advance", pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            request, f"versions/{version}/dry-run", {"idempotency_key": "detach"}, 202
        )
        try:
            assert waiting.wait(10)
            asyncio.run(disconnect())
            assert request(f"runs/{current[0]}").json()["status"] == "running"
        finally:
            resume.set()
        future.result()
    assert request(f"runs/{current[0]}").json()["status"] == "succeeded"
    events = request(f"runs/{current[0]}/events?after=1").json()
    assert [row["sequence"] for row in events] == list(range(2, 22))


def test_recover_interrupted_preview_and_legacy_replay() -> None:
    untouched = prepare()
    source = request(untouched).json()
    version = UUID(source["workflow_version_id"])
    with database().begin() as conn:
        store = Store(conn)
        receipt = store.once(
            f"preview:{version}",
            Command(idempotency_key="resume"),
            lambda: store.preview(version),
        )
        snapshot = source["snapshot"]
        del snapshot["model"]
        old = store._insert_run(version, "dry_run", "manual", source["input_refs"], snapshot)
        replay = store.replay(old["run_id"])
    path = f"runs/{receipt['run_id']}"
    assert command(path, "step") == "running"
    database().dispose()
    resume_previews()
    resume_previews()
    assert request(path).json()["status"] == "succeeded"
    assert len(request(f"{path}/steps").json()) == 9
    assert request(untouched).json()["status"] == "queued"
    assert command(f"runs/{replay['run_id']}", "execute") == "succeeded"


def test_preview_replay_and_history() -> None:
    original = request(prepare()).json()
    version = original["workflow_version_id"]
    workflow = request(f"versions/{version}").json()["workflow_id"]
    body = {"idempotency_key": "inspect"}
    preview = request(f"versions/{version}/dry-run", body, 202).json()["run_id"]
    assert request(f"versions/{version}/dry-run", body, 202).json()["run_id"] == preview
    path = f"runs/{preview}"
    assert request(path).json()["status"] == "succeeded"
    assert request(f"{path}/inbox").json() == []
    copy = request(f"{path}/replay", body, 202).json()["run_id"]
    assert request(f"{path}/replay", body, 202).json()["run_id"] == copy
    history = request(f"workflows/{workflow}/runs").json()
    assert [r["run_id"] for r in history] == [copy, preview, original["run_id"]]
    assert history[0]["dry_run"] and history[0]["replay_of"] == preview
    assert history[0]["status"] == "succeeded"
    assert request(f"runs/{copy}/inbox").json() == []
    assert len(request(f"runs/{copy}/steps").json()) == 9


def check_guard(revision: str, reason: str) -> None:
    script = ScriptDirectory.from_config(Config("alembic.ini")).get_revision(revision)
    assert script is not None
    with database().connect() as conn, Operations.context(MigrationContext.configure(conn)):
        with pytest.raises(DBAPIError, match=reason):
            script.module.downgrade()


def test_queued_fault_blocks_downgrade() -> None:
    path = prepare(unavailable="calendar")
    check_guard("0003", "Incompatible demo inputs")
    assert request(path).json()["status"] == "queued"


def test_blocked_terminal_cause() -> None:
    path = prepare(disable_tasks=True)
    assert command(path, "execute") == "failed"
    assert request(path).json()["error_code"] == "required_input_skipped"
    assert request(f"{path}/events").json()[-1]["error_code"] == "required_input_skipped"


def test_reference_and_event_cursor() -> None:
    path = prepare()
    assert command(path, "step") == command(path, "step") == "running"
    assert len(request(f"{path}/steps").json()) == 1
    database().dispose()
    assert command(path, "execute") == "succeeded"
    steps = request(f"{path}/steps").json()
    assert len(steps) == 9
    assert all(s["output_ref"] and len(s["input_digest"]) == 64 for s in steps)
    brief = next(s["output"] for s in steps if s["node_id"] == "brief")
    assert [task["source_ref"]["item_id"] for task in brief["tasks"]] == ["A"]
    assert brief["events"][0]["starts_at"] == "2026-01-06T11:00:00Z"
    assert steps[-1]["output"]["item_id"].startswith("dry-run/")
    events = request(f"{path}/events").json()
    assert [e["sequence"] for e in events] == list(range(1, 13))
    assert [e["status"] for e in events if e["kind"] == "run"] == ["queued", "running", "succeeded"]
    assert request(f"{path}/events?after=3").json() == events[3:]
    assert command(path, "execute") == command(path, "execute", "new") == "succeeded"
    assert request(f"{path}/events").json() == events

    assert request(f"{path}/steps").json() == steps
    request(f"{path}/cancel", {"idempotency_key": "late"}, 409)


@pytest.mark.parametrize(
    ("partial", "source", "expected"),
    [(False, "calendar", "failed"), (True, "calendar", "partial"), (True, "notes", "failed")],
)
def test_source_failure(partial: bool, source: str, expected: str) -> None:
    path = prepare(partial=partial, unavailable=source)
    assert command(path, "execute") == expected
    run = request(path).json()
    records = {row["node_id"]: row for row in request(f"{path}/steps").json()}
    assert records[source]["status"] == "failed"
    assert records[source]["output"] is None
    if expected == "partial":
        assert run["warnings"] == ["calendar:calendar_unavailable"]
        assert records["join"]["status"] == "partial"
        assert records["brief"]["output"]["tasks"]
        assert records["brief"]["output"]["events"] == []
    else:
        assert run["error_code"] == f"{source}_unavailable"
        assert records["join"]["status"] == records["save"]["status"] == "blocked"


def test_empty_source_is_success() -> None:
    path = prepare(day="2026-01-11", partial=True)
    assert command(path, "execute") == "succeeded"
    assert request(path).json()["warnings"] == []
    calendar = next(s for s in request(f"{path}/steps").json() if s["node_id"] == "calendar")
    assert calendar["output"] == [] and calendar["status"] == "succeeded"


@pytest.mark.parametrize("started", [True, False])
def test_cancel_is_terminal(started: bool) -> None:
    path = prepare()
    if started:
        assert command(path, "step") == "running"
    assert command(path, "cancel") == "cancelled"
    assert command(path, "execute") == command(path, "step", "again") == "cancelled"
    assert command(path, "cancel", "again") == "cancelled"
    assert len(request(f"{path}/steps").json()) == int(started)
    events = request(f"{path}/events").json()
    assert [e["status"] for e in events].count("cancelled") == 1
    assert events[-1]["status"] == "cancelled"


def test_concurrent_execution_and_scope() -> None:
    path = prepare("branch")
    gate = Barrier(2, timeout=10)

    def start(key: str) -> str:
        gate.wait()
        return command(path, "execute", key)

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(start, ["one", "two"])) == ["succeeded", "succeeded"]
    steps = request(f"{path}/steps").json()
    assert len({row["node_id"] for row in steps}) == len(steps) == 8
    assert [s["node_id"] for s in steps if s["status"] == "skipped"] == ["few"]
    with database().begin() as conn:
        job = Execution(Store(conn, uuid4()), UUID(path.split("/")[1]))
        for getter in (job.steps, job.cancel):
            with pytest.raises(StorageError) as error:
                getter()
            assert error.value.status == 404
        with pytest.raises(StorageError):
            job.events(0)
