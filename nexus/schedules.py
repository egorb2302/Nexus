import logging
import os
from datetime import UTC, date, datetime, timedelta
from threading import Event
from typing import Annotated
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from .contracts import Graph, Positive
from .database import StorageError, database
from .local_files import SourceFault
from .revisions import (
    ClockTime,
    Command,
    ConnectedRef,
    Document,
    ManualTrigger,
    StartRun,
    WeeklyRef,
    ZoneName,
)
from .sources import Sources, connected
from .storage import Store
from .wallclock import Slot, following, upcoming, zone

type VersionId = Annotated[str, Field(pattern=r"^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$")]
type Weekdays = Annotated[
    list[Annotated[int, Field(ge=1, le=7)]], Field(min_length=1, max_length=7)
]


class ScheduleCommand(Command):
    weekdays: Weekdays | None = None

    @field_validator("weekdays")
    @classmethod
    def validate_days(cls, value: list[int] | None) -> list[int]:
        if not value or len(set(value)) != len(value):
            raise ValueError("Select distinct weekdays")
        return sorted(value)


class CreateSchedule(ScheduleCommand):
    version_id: VersionId
    timezone: ZoneName
    local_time: ClockTime
    enabled: bool = False
    catch_up: bool = True


class EditSchedule(ScheduleCommand):
    expected_revision: Positive
    version_id: VersionId | None = None
    timezone: ZoneName | None = None
    local_time: ClockTime | None = None
    enabled: bool | None = None
    catch_up: bool | None = None

    @field_validator("version_id", "timezone", "local_time", "enabled", "catch_up")
    @classmethod
    def reject_null(cls, value: str | bool | None) -> str | bool:
        if value is None:
            raise ValueError("Omit unchanged fields")
        return value


class Schedule(BaseModel):
    id: UUID
    workflow_id: UUID
    version_id: UUID
    trigger_id: str
    revision: int
    enabled: bool
    catch_up: bool
    timezone: str
    local_time: str
    weekdays: list[int]
    next_at: AwareDatetime | None
    next_day: date | None


class Occurrence(BaseModel):
    occurrence_key: str
    version_id: UUID
    scheduled_at: AwareDatetime
    recorded_at: AwareDatetime
    reason: str
    run_id: UUID | None
    run_status: str | None


def visible(row: Document) -> Document:
    view = {k: row[k] for k in Schedule.model_fields}
    if not view["enabled"]:
        view.update(next_day=None, next_at=None)
    return view


def next_slot(row: Document, now: datetime) -> Slot:
    return upcoming(now, row["local_time"], zone(row["timezone"]), row["weekdays"])


def check_version(store: Store, version: UUID, *, active: bool) -> tuple[UUID, str]:
    data = store.version(version)
    graph = Graph.model_validate(data["graph"])
    root = next((n.id for n in graph.nodes if n.type == "schedule"), None)
    if root is None:
        raise StorageError(422, "wrong_trigger", "A schedule root is required")
    if active:
        if os.getenv("NEXUS_QUEUE") != "1":
            raise StorageError(503, "queue_disabled", "Start Nexus with compose.queue.yaml")
        Sources(store).validate(graph)
    return data["workflow_id"], root


class Planner:
    def __init__(self, store: Store, now: datetime | None = None):
        self.store = store
        self.fixed = now
        self.scope = {"space": store.workspace}

    def clock(self) -> datetime:
        if self.fixed is not None:
            return self.fixed.astimezone(UTC)
        value = self.store.conn.scalar(text("SELECT clock_timestamp()"))
        assert isinstance(value, datetime)
        return value

    def get(self, schedule: UUID, *, lock: bool = False) -> Document:
        sql = "SELECT * FROM schedules WHERE workspace_id=:space AND id=:id"
        return self.store.one(sql + (" FOR UPDATE" if lock else ""), id=schedule)

    def listings(self) -> list[Document]:
        rows = self.store.conn.execute(
            text("SELECT * FROM schedules WHERE workspace_id=:space ORDER BY id"), self.scope
        )
        return [visible(dict(row)) for row in rows.mappings()]

    def history(self, schedule: UUID, limit: int, offset: int) -> list[Document]:
        self.get(schedule)
        rows = self.store.conn.execute(
            text("""SELECT o.occurrence_key, o.version_id, o.scheduled_at, o.recorded_at,
                           o.reason, o.run_id, r.status AS run_status FROM occurrences o
                    LEFT JOIN runs r USING (workspace_id,run_id)
                    WHERE o.workspace_id=:space AND o.schedule_id=:id
                    ORDER BY o.scheduled_at DESC, o.occurrence_key DESC
                    LIMIT :take OFFSET :skip"""),
            {**self.scope, "id": schedule, "take": limit, "skip": offset},
        )
        return [dict(row) for row in rows.mappings()]

    def create(self, body: CreateSchedule) -> Document:
        version = UUID(body.version_id)
        workflow, trigger = check_version(self.store, version, active=body.enabled)
        settings = body.model_dump(exclude={"idempotency_key"})
        settings["weekdays"] = body.weekdays or [1, 2, 3, 4, 5]
        slot = next_slot(settings, self.clock())
        result = (
            self.store.conn.execute(
                text("""INSERT INTO schedules(workspace_id,id,workflow_id,version_id,trigger_id,
                           enabled,catch_up,timezone,local_time,weekdays,next_day,next_at)
                    VALUES (:space,:id,:workflow,:version,:trigger,:enabled,:catch_up,
                            :timezone,:local_time,:weekdays,:day,:at)
                    ON CONFLICT (workspace_id,workflow_id,trigger_id) DO NOTHING RETURNING *"""),
                {
                    **self.scope,
                    **settings,
                    "id": uuid4(),
                    "workflow": workflow,
                    "version": version,
                    "trigger": trigger,
                    "day": slot.day,
                    "at": slot.at,
                },
            )
            .mappings()
            .one_or_none()
        )
        if result is None:
            raise StorageError(409, "schedule_exists", "Edit the schedule for this trigger")
        return visible(dict(result))

    def edit(self, schedule: UUID, body: EditSchedule) -> Document:
        row = self.get(schedule, lock=True)
        if row["revision"] != body.expected_revision:
            raise StorageError(409, "revision_conflict", "Reload the schedule")
        changes = body.model_dump(
            exclude_unset=True, exclude={"idempotency_key", "expected_revision"}
        )
        if not changes or None in changes.values():
            raise StorageError(422, "invalid_patch", "Supply non-null schedule changes")
        if "version_id" in changes:
            changes["version_id"] = UUID(changes["version_id"])
        updated = {**row, **changes}
        if updated == row:
            return visible(row)
        if updated["enabled"] or "version_id" in changes:
            identity = check_version(self.store, updated["version_id"], active=updated["enabled"])
            if identity != (row["workflow_id"], row["trigger_id"]):
                raise StorageError(409, "wrong_workflow", "Keep the workflow and trigger identity")
        if any(updated[k] != row[k] for k in changes if k != "catch_up"):
            now = self.clock()
            slot = next_slot(updated, now)
            reason = "paused" if not row["enabled"] or not updated["enabled"] else "reconfigured"
            self.process(row, now, reason)
            updated.update(next_day=slot.day, next_at=slot.at)
        result = self.store.one(
            """UPDATE schedules SET revision=revision+1, version_id=:version_id,
                   enabled=:enabled, catch_up=:catch_up, timezone=:timezone, local_time=:local_time,
                   weekdays=:weekdays, next_day=:next_day, next_at=:next_at
               WHERE workspace_id=:space AND id=:id RETURNING *""",
            **updated,
        )
        return visible(result)

    def tick(self) -> bool:
        now = self.clock()
        selected = (
            self.store.conn.execute(
                text("""SELECT * FROM schedules
                    WHERE workspace_id=:space AND enabled AND next_at<=:at
                    ORDER BY next_at,id LIMIT 1 FOR UPDATE SKIP LOCKED"""),
                {**self.scope, "at": now},
            )
            .mappings()
            .one_or_none()
        )
        if selected is None:
            return False
        row = dict(selected)
        slot = self.process(row, now)
        self.store.conn.execute(
            text("""UPDATE schedules SET next_day=:day,next_at=:at
                    WHERE workspace_id=:space AND id=:id"""),
            {**self.scope, "id": row["id"], "day": slot.day, "at": slot.at},
        )
        return True

    def process(self, row: Document, now: datetime, skip: str | None = None) -> Slot:
        tz = zone(row["timezone"])
        current = following(row["next_day"], row["local_time"], tz, row["weekdays"])
        while current.at <= now:
            after = following(
                current.day + timedelta(days=1), row["local_time"], tz, row["weekdays"]
            )
            lag = now - current.at
            reason = skip
            if reason is None:
                if after.at <= now:
                    reason = "superseded"
                elif lag > timedelta(hours=2):
                    reason = "too_late"
                elif lag >= timedelta(minutes=1) and not row["catch_up"]:
                    reason = "catch_up_disabled"
            self.record(row, current, reason, lag)
            current = after
        return current

    def record(self, row: Document, slot: Slot, reason: str | None, lag: timedelta) -> None:
        params = {
            **self.scope,
            "workflow": row["workflow_id"],
            "trigger": row["trigger_id"],
            "key": slot.key,
            "schedule": row["id"],
            "version": row["version_id"],
            "at": slot.at,
        }
        claimed = self.store.conn.scalar(
            text("""INSERT INTO occurrences(workspace_id,workflow_id,trigger_id,occurrence_key,
                          schedule_id,version_id,scheduled_at,reason)
                   VALUES (:space,:workflow,:trigger,:key,:schedule,:version,:at,:reason)
                   ON CONFLICT DO NOTHING RETURNING true"""),
            {**params, "reason": reason or "pending"},
        )
        if reason or not claimed:
            return
        run = None
        try:
            with self.store.conn.begin_nested():
                run = self.launch(row, slot)
            reason = "catch_up" if lag >= timedelta(minutes=1) else "scheduled"
        except StorageError as error:
            reason = error.code
        except SourceFault:
            reason = "source_denied"
        self.store.conn.execute(
            text("""UPDATE occurrences SET run_id=:run,reason=:reason
                 WHERE workspace_id=:space AND workflow_id=:workflow AND trigger_id=:trigger
                 AND occurrence_key=:key"""),
            {**params, "reason": reason, "run": run},
        )

    def launch(self, row: Document, slot: Slot) -> UUID:
        version = self.store.version(row["version_id"])
        graph = Graph.model_validate(version["graph"])
        day = slot.day.isoformat()
        ref = (
            ConnectedRef(dataset="connected", day=day)
            if connected(graph)
            else WeeklyRef(dataset="synthetic-weekly-v1", day=day)
        )
        body = StartRun(
            idempotency_key=row["id"].hex,
            dispatch="background",
            mode="local" if any(n.type == "inbox" for n in graph.nodes) else "dry_run",
            input_refs=[ref],
            trigger=ManualTrigger(timezone=row["timezone"], local_time=row["local_time"]),
        )
        receipt = self.store.start(
            row["version_id"],
            body,
            automatic={
                "kind": "schedule",
                "schedule_id": str(row["id"]),
                "occurrence_key": slot.key,
            },
        )
        result: UUID = receipt["run_id"]
        return result


def poll(stop: Event) -> None:
    while not stop.is_set():
        try:
            with database().begin() as conn:
                advanced = Planner(Store(conn)).tick()
        except SQLAlchemyError, StorageError:
            logging.warning("Schedule scan unavailable. Retrying.")
            advanced = False
        if not advanced:
            stop.wait(2)
