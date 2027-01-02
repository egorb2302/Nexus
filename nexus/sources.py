from datetime import date, datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb
from sqlalchemy import text

from .contracts import Graph
from .database import StorageError
from .local_files import SourceFault, collect, select
from .revisions import ConnectSource, Document, StartRun, WeeklyRef, capture, digest, weekly
from .wallclock import resolve, zone

if TYPE_CHECKING:
    from .storage import Store


def connected(graph: Graph) -> dict[str, tuple[UUID, str]]:
    readers = [n for n in graph.nodes if n.type in {"read_calendar", "read_notes"}]
    refs = {n.id: (UUID(str(n.config["sourceRef"])), n.type[5:]) for n in readers if n.version >= 2}
    if refs and len(refs) != len(readers):
        raise StorageError(422, "mixed_sources", "Use one reader generation per graph")
    return refs


def unavailable() -> StorageError:
    return StorageError(403, "source_denied", "Source access is unavailable")


def in_day(stamp: str, day: date, timezone: str) -> bool:
    instant = datetime.fromisoformat(stamp)
    if abs((instant.date() - day).days) > 1:
        return False
    return instant.astimezone(zone(timezone)).date() == day


def permitted(row: Document) -> bool:
    if row["revoked_at"]:
        return False
    try:
        return digest(select(row["files"], row["kind"])) == str(row["binding"])
    except SourceFault:
        return False


class Sources:
    def __init__(self, store: Store):
        self.store = store
        self.conn = store.conn
        self.space = store.workspace

    def info(self, source: UUID, *, lock: bool = False) -> Document:
        sql = """SELECT id, kind, files, binding, revision, checked_at, last_success_at,
                        clock_timestamp() AS access_checked_at, error_code, revoked_at, CASE
                        WHEN revoked_at IS NOT NULL THEN 'revoked'
                        WHEN error_code IS NOT NULL THEN 'error'
                        WHEN last_success_at < clock_timestamp()-interval '24 hours' THEN 'stale'
                        ELSE 'fresh' END AS freshness
                 FROM sources WHERE workspace_id=:space AND id=:id"""
        row = self.store.one(sql + (" FOR UPDATE" if lock else ""), id=source)
        if not row["revoked_at"] and not permitted(row):
            row.update(freshness="disabled", error_code="selection_changed")
        return row

    def summaries(self) -> list[Document]:
        ids = self.conn.scalars(
            text("SELECT id FROM sources WHERE workspace_id=:space ORDER BY checked_at DESC"),
            {"space": self.space},
        )
        return [self.info(source) for source in ids]

    def grant(self, source: UUID, expected: str | None = None) -> Document:
        row = self.info(source, lock=True)
        if row["freshness"] in {"disabled", "revoked"} or (expected and row["kind"] != expected):
            raise unavailable()
        return row

    def connect(self, body: ConnectSource) -> Document:
        paths = select(body.files, body.kind)
        source = uuid4()
        self.conn.execute(
            text("""INSERT INTO sources(workspace_id, id, kind, files, binding)
                    VALUES (:space, :id, :kind, :files, :binding)"""),
            {
                "space": self.space,
                "id": source,
                "kind": body.kind,
                "files": Jsonb(sorted(paths)),
                "binding": digest(paths),
            },
        )
        return self.refresh(source, initial=True)

    def refresh(self, source: UUID, *, initial: bool = False) -> Document:
        row = self.grant(source)
        paths = select(row["files"], row["kind"])
        params = {"space": self.space, "id": source}
        try:
            records = collect(paths, row["binding"])
        except SourceFault as error:
            if initial or str(error) == "selection_changed":
                raise
            self.conn.execute(
                text("""UPDATE sources SET error_code=:error, checked_at=clock_timestamp()
                        WHERE workspace_id=:space AND id=:id"""),
                {**params, "error": str(error)},
            )
        else:
            fingerprint = digest({"items": records})
            number = row["revision"]
            previous = self.conn.scalar(
                text("""SELECT digest FROM source_revisions WHERE workspace_id=:space
                        AND source_id=:id AND revision=:rev"""),
                {**params, "rev": number},
            )
            if fingerprint != previous:
                number += 1
                items = [
                    {
                        **item,
                        "source_ref": {
                            "source_id": str(source),
                            "item_id": item["item_id"],
                            "revision": number,
                        },
                    }
                    for item in records
                ]
                for item in items:
                    del item["item_id"]
                self.conn.execute(
                    text("""INSERT INTO source_revisions
                            (workspace_id, source_id, revision, digest, items)
                            VALUES (:space, :id, :revision, :digest, :items)"""),
                    {**params, "revision": number, "digest": fingerprint, "items": Jsonb(items)},
                )
            self.conn.execute(
                text("""UPDATE sources SET revision=:revision, error_code=NULL,
                        checked_at=statement_timestamp(), last_success_at=statement_timestamp()
                        WHERE workspace_id=:space AND id=:id"""),
                {**params, "revision": number},
            )
        return self.info(source)

    def items(self, source: UUID) -> list[Document]:
        row = self.grant(source)
        if row["error_code"]:
            raise StorageError(409, "source_failed", "Refresh the source before reading items")
        return self.revision(source, row["revision"])

    def revision(self, source: UUID, number: int) -> list[Document]:
        record = self.store.one(
            """SELECT r.items FROM source_revisions r JOIN sources s
               ON s.workspace_id=r.workspace_id AND s.id=r.source_id
               WHERE r.workspace_id=:space AND r.source_id=:id AND r.revision=:rev
               AND s.revoked_at IS NULL""",
            id=source,
            rev=number,
        )
        return list(record["items"])

    def validate(self, graph: Graph) -> None:
        for source, expected in sorted(set(connected(graph).values())):
            self.grant(source, expected)

    def snapshot(self, graph: Graph, body: StartRun, local_day: date | None = None) -> Document:
        refs = connected(graph)
        ref = body.input_refs[0]
        timezone = body.trigger.timezone if body.trigger else "UTC"
        if ref.dataset != "connected" and not refs:
            if isinstance(ref, WeeklyRef):
                data = weekly(local_day or date.fromisoformat(ref.day), timezone)
            else:
                data = capture(ref)
            types = {node.type for node in graph.nodes}
            if "standup" in types and "extract_tasks" not in types and "notes" in data:
                stamp = resolve(
                    date.fromisoformat(data["day"]), "00:00", zone(timezone)
                ).isoformat()
                data["notes"] = [
                    {
                        "source_ref": {
                            "source_id": "notes",
                            "item_id": f"{key}-{stamp}",
                            "revision": 1,
                        },
                        "text": title,
                        "status": status,
                        "waiting_since": stamp,
                    }
                    for key, title, status in (
                        ("release", f"Done: {stamp} Published the release checklist", "done"),
                        ("access", "Blocker: Waiting for staging access", "waiting"),
                        ("tests", "Plan: Run the onboarding tests", "waiting"),
                    )
                ]
                if "read_calendar" not in types:
                    data.pop("meetings", None)
            if local_day and "meetings" in data:
                data["meetings"] = [
                    e for e in data["meetings"] if in_day(e["starts_at"], local_day, timezone)
                ]
            return data
        if ref.dataset != "connected" or not refs:
            raise StorageError(422, "input_mismatch", "Match the dataset to the published readers")
        try:
            date.fromisoformat(ref.day)
        except ValueError:
            raise StorageError(422, "invalid_date", "Invalid input day") from None
        self.validate(graph)
        rows = {source: self.refresh(source) for source in sorted({s for s, _ in refs.values()})}
        pins: Document = {}
        for node, (source, kind) in refs.items():
            row = rows[source]
            pins[node] = {
                "source_id": str(source),
                "revision": None if row["error_code"] else row["revision"],
                "error_code": row["error_code"],
                "checked_at": row["checked_at"].isoformat(),
                "last_success_at": row["last_success_at"].isoformat(),
            }
            if local_day and not row["error_code"]:
                items = self.revision(source, row["revision"])
                if kind == "calendar":
                    pins[node]["indices"] = [
                        i
                        for i, item in enumerate(items)
                        if in_day(item["starts_at"], local_day, timezone)
                    ]
                else:
                    pins[node]["due_today"] = [
                        digest(item["source_ref"])
                        for item in items
                        if item.get("due_at") and in_day(item["due_at"], local_day, timezone)
                    ]
        return {"dataset": ref.dataset, "day": ref.day, "sources": pins}

    def link(self, run: UUID, snapshot: Document) -> None:
        for source in {pin["source_id"] for pin in snapshot.get("sources", {}).values()}:
            self.conn.execute(
                text("""INSERT INTO run_sources(workspace_id, run_id, source_id)
                        VALUES (:space, :run, :source)"""),
                {"space": self.space, "run": run, "source": UUID(source)},
            )

    def can_read(self, run: UUID) -> bool:
        rows = self.conn.execute(
            text("""SELECT s.revoked_at, s.kind, s.files, s.binding
                    FROM run_sources r JOIN sources s
                    ON r.workspace_id=s.workspace_id AND r.source_id=s.id
                    WHERE r.workspace_id=:space AND r.run_id=:run"""),
            {"space": self.space, "run": run},
        ).mappings()
        return all(permitted(dict(row)) for row in rows)

    def authorize_run(self, run: UUID) -> None:
        if not self.can_read(run):
            raise unavailable()

    def materialize(self, snapshot: Document, node: str, kind: str) -> Document:
        pin = snapshot.get("sources", {}).get(node)
        if not pin:
            return snapshot
        if pin["error_code"]:
            return {**snapshot, "unavailable": kind}
        items = self.revision(UUID(pin["source_id"]), pin["revision"])
        if kind == "calendar":
            if "indices" in pin:
                return {**snapshot, "meetings": [items[i] for i in pin["indices"]]}
            return {
                **snapshot,
                "meetings": [
                    event for event in items if event["starts_at"][:10] == snapshot["day"]
                ],
            }
        return {**snapshot, "notes": items}

    def revoke(self, source: UUID) -> Document:
        from . import locks
        from .execution import ACTIVE, Execution

        locks.require_lock(self.store)
        if self.info(source, lock=True)["revoked_at"]:
            return self.info(source)
        params = {"space": self.space, "id": source}
        runs = self.conn.scalars(
            text("""SELECT run_id FROM run_sources
                    WHERE workspace_id=:space AND source_id=:id ORDER BY run_id"""),
            params,
        )
        for run in runs:
            job = Execution(self.store, run)
            if job.state(lock=True)["status"] in ACTIVE:
                job.cancel()
            self.conn.execute(
                text("""UPDATE step_runs SET output=NULL, port=NULL, narrative=NULL
                        WHERE workspace_id=:space AND run_id=:run"""),
                job.params,
            )
            self.conn.execute(
                text("DELETE FROM demo_inbox WHERE workspace_id=:space AND run_id=:run"),
                job.params,
            )
            self.conn.execute(
                text("DELETE FROM local_inbox WHERE workspace_id=:space AND run_id=:run"),
                job.params,
            )
        self.conn.execute(
            text("DELETE FROM source_revisions WHERE workspace_id=:space AND source_id=:id"),
            params,
        )
        self.conn.execute(
            text("""UPDATE sources SET revoked_at=clock_timestamp(), files='[]', binding=''
                    WHERE workspace_id=:space AND id=:id"""),
            params,
        )
        return self.info(source)
