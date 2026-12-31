import json
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from nexus.database import StorageError, database
from nexus.execution import Execution
from nexus.revisions import Document
from nexus.schedules import Planner
from nexus.storage import Store
from nexus.worker import deliver

from .test_execution import check_guard, command, request
from .test_queue import pending
from .test_sources import connect
from .test_storage import call, create, publish


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    now = ["2026-01-06T08:30:00Z"]
    monkeypatch.setenv("NEXUS_QUEUE", "1")
    monkeypatch.setattr(Planner, "clock", lambda self: datetime.fromisoformat(now[0]))
    yield now
    with database().begin() as conn:
        conn.execute(text("UPDATE schedules SET enabled=false WHERE enabled"))
        for run in conn.scalars(
            text("""SELECT run_id FROM occurrences JOIN runs
            USING (workspace_id,run_id) WHERE status IN ('queued','running','retry_wait')""")
        ):
            Execution(Store(conn), run).cancel()


def version(sources: tuple[str, str] | None = None) -> Document:
    graph = json.loads(Path("examples/daily.json").read_text())
    if sources:
        graph["nodes"][1].update(version=3, config={"sourceRef": sources[0]})
        graph["nodes"][2].update(version=2, config={"sourceRef": sources[1]})
        graph["nodes"][3].update(version=2)
    draft = call("workflows", "POST", 201, idempotency_key=uuid4().hex, graph=graph, name="Daily")
    return publish(draft["id"], 1)


def new(**overrides: object) -> Document:
    data: Document = dict(
        enabled=True, timezone="UTC", local_time="09:00", idempotency_key=uuid4().hex
    )
    data.update(overrides)
    if "version_id" not in data:
        data["version_id"] = version()["id"]
    return call("schedules", "POST", 201, **data)


def update(row: Document, status: int = 200, **changes: object) -> Document:
    return call(
        f"schedules/{row['id']}",
        "PATCH",
        status,
        idempotency_key=uuid4().hex,
        expected_revision=row["revision"],
        **changes,
    )


def tick() -> bool:
    with database().begin() as conn:
        return Planner(Store(conn)).tick()


def history(schedule: Document) -> list[Document]:
    rows: list[Document] = request(f"schedules/{schedule['id']}/history").json()
    return rows


def test_api_and_version_pin(clock: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    first = version()
    body = dict(
        version_id=first["id"], timezone="UTC", local_time="09:00", idempotency_key=uuid4().hex
    )
    disabled = call("schedules", "POST", 201, **body)
    assert not disabled["enabled"] and disabled["next_at"] is None
    assert disabled["weekdays"] == [1, 2, 3, 4, 5]
    assert call("schedules", "POST", 201, **body) == disabled
    assert (
        call("schedules", "POST", 409, **(body | {"idempotency_key": uuid4().hex}))["code"]
        == "schedule_exists"
    )
    with monkeypatch.context() as patch:
        patch.delenv("NEXUS_QUEUE")
        assert update(disabled, 503, enabled=True)["code"] == "queue_disabled"
    data: Document = dict(idempotency_key="enable", expected_revision=1, enabled=True)
    path = f"schedules/{disabled['id']}"
    row = call(path, "PATCH", **data)
    assert call(path, "PATCH", **data) == row
    assert call(path, "PATCH", 409, **(data | {"enabled": False}))["code"] == "key_conflict"
    assert update(disabled, 409, enabled=False)["code"] == "revision_conflict"
    assert update(row, 409, version_id=version()["id"])["code"] == "wrong_workflow"
    update(row, 422, catch_up=None)
    update(row, 422, weekdays=[2, 2])
    update(row, 422, local_time="24:00")
    update(row, 422, timezone="Unknown/Zone")
    assert call(path) == row and row in request("schedules").json()
    with database().connect() as conn:
        other = Planner(Store(conn, uuid4()))
        assert not other.listings()
        with pytest.raises(StorageError) as error:
            other.history(UUID(row["id"]), 20, 0)
        assert error.value.status == 404
    workflow = first["workflow_id"]
    graph = call(f"workflows/{workflow}/draft")["graph"]
    graph["nodes"][4]["config"]["hours"] = 46
    call(
        f"workflows/{workflow}/draft",
        "PUT",
        expected_revision=1,
        idempotency_key="save",
        graph=graph,
    )
    second = publish(workflow, 2, "next")
    clock[0] = "2026-01-06T09:00:02Z"
    assert tick()
    assert history(row)[0]["version_id"] == first["id"]
    clock[0] = "2026-01-06T08:59:59Z"
    row = update(row, version_id=second["id"])
    clock[0] = "2026-01-06T09:00:02Z"
    assert tick() and not tick()
    assert len(history(row)) == 1
    with database().connect() as conn:
        assert not conn.scalar(
            text("SELECT count(*) FROM run_inputs WHERE workflow_version_id=:id"),
            {"id": UUID(second["id"])},
        )
    clock[0] = "2026-01-07T09:00:00Z"
    assert tick()
    assert [r["version_id"] for r in history(row)] == [second["id"], first["id"]]
    check_guard("0008", "Cannot remove schedules")


def test_seven_scheduled_briefs_without_external_effects(clock: list[str]) -> None:
    clock[0] = "2026-01-05T08:30:00Z"
    schedule = new(weekdays=list(range(1, 8)))
    tasks = [[], ["A"], ["B", "D"], ["D"], [], ["E"], []]
    ids = set()
    for day, expected in enumerate(tasks, start=5):
        date = f"2026-01-{day:02d}"
        clock[0] = f"{date}T09:00:02Z"
        assert tick()
        assert not tick()
        occurrence = history(schedule)[0]
        assert occurrence["reason"] == "scheduled"
        run = occurrence["run_id"]
        ids.add(run)
        path = f"runs/{run}"
        for _ in range(9):
            message = str(pending(path))
            deliver(message)
            deliver(message)
        assert call(path)["status"] == "succeeded"
        assert len(request(f"{path}/attempts").json()) == 9
        usage = call(f"{path}/usage")["totals"]
        assert usage["provider_calls"] == usage["cost_estimate_micros"] == 0
        (saved,) = request(f"{path}/inbox").json()
        key = f"inbox/{run}/{saved['node_id']}"
        brief = call(key)["brief"]
        assert brief["as_of"] == f"{date}T09:00:00Z"
        assert [item["source_ref"]["item_id"] for item in brief["tasks"]] == expected
        assert len(brief["events"]) == int(day < 10)
        assert request(f"{key}/approvals").json() == []
    assert len(history(schedule)) == len(ids) == 7


def test_sample_inbox_is_explicit_and_idempotent(clock: list[str]) -> None:
    published = version()
    route = f"versions/{published['id']}/sample-inbox"
    data = {"idempotency_key": "sample"}
    receipt = request(route, data, 202).json()
    assert request(route, data, 202).json() == receipt
    request(route, {**data, "day": "2026-01-07"}, 409)
    invalid: list[Document] = [
        {"day": "2026-01-12"},
        {"model": {"profile": "live"}},
        {"day": "2026-01-04"},
    ]
    for extra in invalid:
        request(route, {**data, **extra}, 422)
    run = receipt["run_id"]
    assert receipt["mode"] == "local"
    (saved,) = request(f"runs/{run}/inbox").json()
    assert saved["brief"]["as_of"] == "2026-01-06T09:00:00Z"
    assert request(f"inbox/{run}/save/approvals").json() == []
    copy = request(f"runs/{run}/replay", data, 202).json()
    assert request(f"runs/{copy['run_id']}/inbox").json() == []
    assert request(f"runs/{run}/inbox").json() == [saved]


def test_two_planners_and_rollback(clock: list[str]) -> None:
    schedule = new()
    clock[0] = "2026-01-06T09:00:02Z"
    with database().connect() as conn:
        assert Planner(Store(conn)).tick()
        conn.rollback()
    assert not history(schedule)
    gate = Barrier(2, timeout=10)

    def race(_: int) -> bool:
        with database().begin() as conn:
            gate.wait()
            return Planner(Store(conn)).tick()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(race, [1, 2])) == [False, True]
    (entry,) = history(schedule)
    assert entry["reason"] == "scheduled" and entry["run_status"] == "queued"
    run = f"runs/{entry['run_id']}"
    snapshot = call(run)["snapshot"]
    assert snapshot["trigger"]["occurrence_key"] == entry["occurrence_key"]
    assert snapshot["trigger"]["kind"] == "schedule"
    update(schedule, enabled=False)
    for _ in range(9):
        deliver(str(pending(run)))
    assert history(schedule)[0]["run_status"] == "succeeded"
    (saved,) = request(f"{run}/inbox").json()
    assert saved["brief"]["as_of"] == "2026-01-06T09:00:00Z"
    assert len(saved["brief"]["tasks"]) == len(saved["brief"]["events"]) == 1


def test_policy_patch_races_tick(clock: list[str]) -> None:
    schedule = new()
    clock[0] = "2026-01-06T09:00:02Z"
    gate = Barrier(2, timeout=10)

    def patch() -> None:
        gate.wait()
        assert not update(schedule, catch_up=False)["catch_up"]

    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(patch)
        gate.wait()
        tick()
        task.result()
    tick()
    assert not tick()
    (event,) = history(schedule)
    assert event["reason"] == "scheduled" and event["run_id"]


@pytest.mark.parametrize(
    ("at", "catch_up", "why"),
    [
        ("2026-01-09T11:00:00Z", True, "catch_up"),
        ("2026-01-09T11:00:01Z", True, "too_late"),
        ("2026-01-09T09:01:00Z", False, "catch_up_disabled"),
        ("2026-01-09T09:00:03Z", False, "scheduled"),
    ],
)
def test_sleep(clock: list[str], at: str, catch_up: bool, why: str) -> None:
    row = new(catch_up=catch_up)
    clock[0] = at
    assert tick() and not tick()
    rows = history(row)
    assert [r["reason"] for r in rows] == [why, "superseded", "superseded", "superseded"]
    assert sum(bool(r["run_id"]) for r in rows) == int(why in {"scheduled", "catch_up"})
    assert call(f"schedules/{row['id']}")["next_day"] == "2026-01-12"


@pytest.mark.parametrize(
    ("at", "enabled", "expected"),
    [
        ("09:00:02", False, "scheduled"),
        ("10:30:00", False, "catch_up_disabled"),
        ("10:30:00", True, "catch_up"),
    ],
)
def test_policy_edit_keeps_pending_slot(
    clock: list[str], at: str, enabled: bool, expected: str
) -> None:
    row = new(catch_up=not enabled)
    clock[0] = f"2026-01-06T{at}Z"
    changed = update(row, catch_up=enabled, local_time="09:00")
    assert changed["next_at"] == row["next_at"]
    assert not history(row)
    assert tick() and not tick()
    (event,) = history(row)
    assert event["reason"] == expected
    assert bool(event["run_id"]) == (expected != "catch_up_disabled")


def test_resume_never_replays_paused_slots(clock: list[str]) -> None:
    row = new()
    paused = update(row, enabled=False)
    clock[0] = "2026-01-07T09:30:00Z"
    assert not tick()
    resumed = update(paused, enabled=True)
    assert resumed["next_day"] == "2026-01-08"
    assert not tick()
    assert [r["reason"] for r in history(row)] == ["paused", "paused"]
    assert not any(r["run_id"] for r in history(row))


@pytest.mark.parametrize(
    ("start", "clock_time", "at", "again"),
    [
        ("2026-11-01T04:30:00Z", "01:30", "2026-11-01T05:30:00Z", "2026-11-01T06:30:00Z"),
        ("2026-03-08T05:30:00Z", "02:30", "2026-03-08T07:00:00Z", "2026-03-08T07:30:00Z"),
    ],
)
def test_dst(clock: list[str], start: str, clock_time: str, at: str, again: str) -> None:
    clock[0] = start
    row = new(timezone="America/New_York", local_time=clock_time, weekdays=[7])
    assert row["next_at"] == at
    clock[0] = at
    assert tick()
    clock[0] = again
    assert not tick()
    (event,) = history(row)
    assert event["scheduled_at"] == at and clock_time in event["occurrence_key"]


def test_manual_override_and_local_calendar(files: dict[str, str]) -> None:
    files["review.md"] = files["review.md"].replace(
        "status:", "due_at: 2026-01-06T22:00:00Z\nstatus:"
    )
    files["team.json"] = json.dumps(
        [
            dict(id="early", title="Early", starts_at="2026-01-05T21:00:00Z"),
            dict(id="late", title="Late", starts_at="2026-01-06T20:00:00Z"),
        ]
    )
    item = version((connect("notes", "note"), connect("calendar", "events")))
    row = new(version_id=item["id"])
    body = dict(
        mode="local",
        input_refs=[dict(dataset="connected", day="2026-01-06")],
        trigger=dict(timezone="Asia/Dubai", local_time="13:00"),
        idempotency_key="test",
    )
    receipt = call(f"versions/{item['id']}/runs", "POST", 202, **body)
    run = receipt["run_id"]
    assert command(f"runs/{run}", "execute") == "succeeded"
    detail = call(f"inbox/{run}/save")
    assert detail["trigger"]["kind"] == "manual" and not history(row)
    facts = detail["brief"]
    assert facts["as_of"] == "2026-01-06T09:00:00Z"
    assert [e["title"] for e in facts["events"]] == ["Early"]
    assert facts["tasks"][0]["due_state"] == "upcoming"


@pytest.mark.parametrize(
    ("day", "titles"),
    [("2009-10-31", ["Repeated"]), ("2009-11-01", ["First", "Second"])],
)
def test_split_calendar_day(files: dict[str, str], day: str, titles: list[str]) -> None:
    files["review.md"] = (
        files["review.md"]
        .replace("2026-01-04", "2009-10-25")
        .replace("status:", "due_at: 2009-11-01T03:30:00Z\nstatus:")
    )
    files["team.json"] = json.dumps(
        [
            dict(id="a", title="First", starts_at="2009-11-01T03:00:00Z"),
            dict(id="b", title="Repeated", starts_at="2009-11-01T03:30:00Z"),
            dict(id="c", title="Second", starts_at="2009-11-01T04:30:00Z"),
        ]
    )
    item = version((connect("notes", "note"), connect("calendar", "events")))
    receipt = call(
        f"versions/{item['id']}/runs",
        "POST",
        202,
        mode="local",
        input_refs=[dict(dataset="connected", day=day)],
        idempotency_key="fold",
        trigger=dict(timezone="America/Goose_Bay", local_time="09:00"),
    )
    run = receipt["run_id"]
    assert command(f"runs/{run}", "execute") == "succeeded"
    facts = call(f"inbox/{run}/save")["brief"]
    assert [event["title"] for event in facts["events"]] == titles
    expected = "today" if day == "2009-10-31" else "overdue"
    assert facts["tasks"][0]["due_state"] == expected


def test_denied_source_and_manual_graph(clock: list[str], files: dict[str, str]) -> None:
    manual = publish(create()["id"], 1)
    result = call(
        "schedules",
        "POST",
        422,
        idempotency_key=uuid4().hex,
        version_id=manual["id"],
        local_time="09:00",
        timezone="UTC",
    )
    assert result["code"] == "wrong_trigger"
    notes = connect("notes", "note")
    row = new(version_id=version((notes, connect("calendar", "events")))["id"])
    call(f"sources/{notes}/revoke", "POST", idempotency_key="stop")
    clock[0] = "2026-01-06T09:00:00Z"
    assert tick()
    (event,) = history(row)
    assert not event["run_id"] and event["reason"] == "source_denied"
    assert not update(row, enabled=False)["enabled"]
