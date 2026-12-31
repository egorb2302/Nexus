import os
from collections.abc import Callable
from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb
from sqlalchemy import Connection, text

from .budget import policy
from .contracts import Graph
from .database import DEMO_SPACE, StorageError
from .demo import REFERENCE, WEEK_ID
from .registry import Catalog
from .revisions import (
    Command,
    CreateWorkflow,
    DemoRef,
    Document,
    Publish,
    SaveDraft,
    StartRun,
    WeeklyRef,
    contracts_for,
    differences,
    digest,
    draft_data,
    execution_digest,
)
from .sources import Sources, connected
from .validation import InvalidGraph, validate_graph
from .wallclock import resolve, zone


class Store:
    def __init__(self, conn: Connection, workspace: UUID = DEMO_SPACE):
        self.conn = conn
        self.workspace = workspace

    def one(self, sql: str, **params: Any) -> Document:
        row = (
            self.conn.execute(text(sql), {"space": self.workspace, **params})
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise StorageError(404, "not_found", "Object not found")
        return dict(row)

    def once(self, operation: str, body: Command, action: Callable[[], Document]) -> Document:
        try:
            fingerprint = digest(body.model_dump(mode="json", by_alias=True))
        except ValueError:
            raise InvalidGraph("invalid_config", "Configuration must use finite numbers") from None
        params = {
            "space": self.workspace,
            "op": operation,
            "key": body.idempotency_key,
            "fingerprint": fingerprint,
        }
        inserted = self.conn.scalar(
            text("""
                INSERT INTO commands(workspace_id, operation, command_key, fingerprint, response)
                VALUES (:space, :op, :key, :fingerprint, '{}'::jsonb)
                ON CONFLICT DO NOTHING RETURNING true
            """),
            params,
        )
        if not inserted:
            saved = self.one(
                """SELECT response, fingerprint FROM commands
                   WHERE workspace_id=:space AND operation=:op AND command_key=:key""",
                **params,
            )
            if saved["fingerprint"] != fingerprint:
                raise StorageError(409, "key_conflict", "Key was used with a different request")
            return dict(saved["response"])
        result: Document = jsonable_encoder(action())
        self.conn.execute(
            text("""UPDATE commands SET response=:result
                    WHERE workspace_id=:space AND operation=:op AND command_key=:key"""),
            {**params, "result": Jsonb(result)},
        )
        return result

    def workflows(self) -> list[Document]:
        rows = self.conn.execute(
            text("""SELECT w.id, w.name, w.revision, w.updated_at,
                        (SELECT v.id FROM versions v WHERE v.workspace_id=w.workspace_id
                         AND v.workflow_id=w.id ORDER BY number DESC LIMIT 1) AS published_id
                    FROM workflows w WHERE w.workspace_id=:space
                    ORDER BY w.updated_at DESC, w.id"""),
            {"space": self.workspace},
        )
        return [dict(row) for row in rows.mappings()]

    def create(self, body: CreateWorkflow) -> Document:
        data = draft_data(body.graph, jsonable_encoder(body.layout))
        return self.one(
            """INSERT INTO workflows(workspace_id, id, name, graph, layout)
               VALUES (:space, :id, :name, :graph, :layout)
               RETURNING id, name, revision, graph, layout, updated_at""",
            id=uuid4(),
            name=body.name,
            graph=Jsonb(data["graph"]),
            layout=Jsonb(data["layout"]),
        )

    def draft(self, workflow_id: UUID, expected: int | None = None) -> Document:
        sql = """SELECT id, name, revision, graph, layout, updated_at
                 FROM workflows WHERE workspace_id=:space AND id=:id"""
        row = self.one(sql + (" FOR UPDATE" if expected is not None else ""), id=workflow_id)
        if expected is not None and row["revision"] != expected:
            raise StorageError(409, "stale_revision", "Draft changed. Reload before retrying")
        return row

    def save(self, workflow_id: UUID, body: SaveDraft) -> Document:
        current = self.draft(workflow_id, body.expected_revision)
        if body.layout is None:
            ids = {node.id for node in body.graph.nodes}
            layout = {key: pos for key, pos in current["layout"].items() if key in ids}
        else:
            layout = jsonable_encoder(body.layout)
        data = draft_data(body.graph, layout)
        return self.one(
            """UPDATE workflows SET graph=:graph, layout=:layout, revision=revision+1,
                   updated_at=clock_timestamp()
               WHERE workspace_id=:space AND id=:id
               RETURNING id, name, revision, graph, layout, updated_at""",
            id=workflow_id,
            graph=Jsonb(data["graph"]),
            layout=Jsonb(layout),
        )

    def publish(self, workflow_id: UUID, body: Publish, catalog: Catalog) -> Document:
        draft = self.draft(workflow_id, body.expected_revision)
        graph = Graph.model_validate(draft["graph"])
        validate_graph(graph)
        Sources(self).validate(graph)
        contracts = contracts_for(graph, catalog)
        return self.one(
            """INSERT INTO versions(workspace_id, id, workflow_id, number, draft_revision,
                                    graph, layout, contracts, digest)
               SELECT :space, :id, :workflow, COALESCE(max(number), 0)+1, :revision,
                      :graph, :layout, :contracts, :digest
               FROM versions WHERE workspace_id=:space AND workflow_id=:workflow
               RETURNING id, workflow_id, number, draft_revision, digest, created_at""",
            id=uuid4(),
            workflow=workflow_id,
            revision=draft["revision"],
            graph=Jsonb(draft["graph"]),
            layout=Jsonb(draft["layout"]),
            contracts=Jsonb(contracts),
            digest=execution_digest(draft["graph"], contracts),
        )

    def versions(self, workflow_id: UUID) -> list[Document]:
        self.draft(workflow_id)
        rows = self.conn.execute(
            text("""SELECT id, workflow_id, number, draft_revision, digest, created_at
                    FROM versions WHERE workspace_id=:space AND workflow_id=:workflow
                    ORDER BY number DESC"""),
            {"space": self.workspace, "workflow": workflow_id},
        )
        return [dict(row) for row in rows.mappings()]

    def version(self, version_id: UUID) -> Document:
        return self.one(
            """SELECT id, workflow_id, number, draft_revision, digest, created_at, graph,
                      layout, contracts FROM versions WHERE workspace_id=:space AND id=:id""",
            id=version_id,
        )

    def compare(self, version_id: UUID, other_id: UUID) -> Document:
        left, right = self.version(version_id), self.version(other_id)
        if left["workflow_id"] != right["workflow_id"]:
            raise StorageError(409, "different_workflows", "Select versions of the same workflow")
        return differences(left, right)

    def preview(self, version_id: UUID, original: UUID | None = None) -> Document:
        if original is not None:
            return self._replay(self.run(original), version_id)
        if connected(Graph.model_validate(self.version(version_id)["graph"])):
            raise StorageError(409, "preview_unavailable", "Preview requires synthetic inputs")
        return self.start(
            version_id,
            StartRun(
                idempotency_key=uuid4().hex,
                mode="dry_run",
                input_refs=[DemoRef.model_validate({"dataset": WEEK_ID, "day": REFERENCE[:10]})],
            ),
        )

    def replay(self, run_id: UUID) -> Document:
        run = self.run(run_id)
        return self._replay(run, run["workflow_version_id"])

    def _replay(self, run: Document, version_id: UUID) -> Document:
        snapshot = dict(run["snapshot"])
        model = snapshot.get("model", {})
        if (
            run["workflow_version_id"] != version_id
            or digest(snapshot) != run["input_digest"]
            or snapshot.get("dataset") not in {WEEK_ID, "synthetic-weekly-v1"}
            or "sources" in snapshot
            or connected(Graph.model_validate(run["graph"]))
            or (
                "model" in snapshot
                and (
                    not isinstance(model, dict)
                    or model.get("profile") != "demo"
                    or model.get("provider") != "recorded"
                    or model.get("simulated") is not True
                )
            )
        ):
            raise StorageError(409, "replay_unavailable", "Cannot replay these inputs safely")
        snapshot.pop("local_inbox", None)
        snapshot["replay_of"] = str(run["run_id"])
        return self._insert_run(version_id, "dry_run", "manual", run["input_refs"], snapshot)

    def start(
        self, version_id: UUID, body: StartRun, *, automatic: Document | None = None
    ) -> Document:
        if body.dispatch == "background" and os.getenv("NEXUS_QUEUE") != "1":
            raise StorageError(503, "queue_disabled", "Start Nexus with compose.queue.yaml")
        version = self.version(version_id)
        settings = policy(body)
        sources = Sources(self)
        graph = Graph.model_validate(version["graph"])
        ref = body.input_refs[0]
        if trigger := body.trigger:
            if not any(n.type == "schedule" for n in graph.nodes):
                raise StorageError(422, "wrong_trigger", "A schedule root is required")
            try:
                day = date.fromisoformat(ref.day)
                if not 2 <= day.year <= 9998:
                    raise ValueError
            except ValueError:
                raise StorageError(422, "invalid_date", "Invalid trigger date") from None
            tz = zone(trigger.timezone)
            at = resolve(day, trigger.local_time, tz)
            effective = at.astimezone(tz).date()
            snapshot = sources.snapshot(graph, body, effective)
            snapshot["trigger"] = {
                **trigger.model_dump(),
                "kind": "manual",
                "occurred_at": at.isoformat(),
                "local_day": str(effective),
                **(automatic or {}),
            }
        else:
            if isinstance(ref, WeeklyRef):
                raise StorageError(422, "missing_trigger", "Weekly demo needs a trigger time")
            snapshot = sources.snapshot(graph, body)
        if body.mode == "local":
            if not any(n["type"] == "inbox" for n in version["graph"]["nodes"]):
                raise StorageError(422, "missing_inbox", "Local delivery requires an Inbox node")
            snapshot["local_inbox"] = True
        snapshot["model"] = settings
        return self._insert_run(
            version_id, body.mode, body.dispatch, jsonable_encoder(body.input_refs), snapshot
        )

    def _insert_run(
        self, version_id: UUID, mode: str, dispatch: str, refs: list[Document], snapshot: Document
    ) -> Document:
        result = self.one(
            """INSERT INTO run_inputs(workspace_id, run_id, workflow_version_id, mode,
                                      input_refs, snapshot, digest)
               VALUES (:space, :id, :version, :mode, :refs, :snapshot, :digest)
               RETURNING run_id, workflow_version_id, mode, digest AS input_digest, created_at""",
            id=uuid4(),
            version=version_id,
            mode=mode,
            refs=Jsonb(refs),
            snapshot=Jsonb(snapshot),
            digest=digest(snapshot),
        )
        result.update(
            self.one(
                """INSERT INTO runs(workspace_id, run_id, dispatch) VALUES (:space, :id, :dispatch)
                   RETURNING status""",
                id=result["run_id"],
                dispatch=dispatch,
            )
        )
        self.event(result["run_id"], "queued")
        Sources(self).link(result["run_id"], snapshot)
        if dispatch == "background":
            self.enqueue(result["run_id"], 1, 10)
        return result

    def enqueue(self, run_id: UUID, ordinal: int, timeout: int) -> None:
        self.conn.execute(
            text("""INSERT INTO outbox(workspace_id, run_id, ordinal, id, timeout_seconds)
                    VALUES (:space, :run, :ordinal, :id, :timeout)"""),
            {
                "space": self.workspace,
                "run": run_id,
                "ordinal": ordinal,
                "id": uuid4(),
                "timeout": timeout,
            },
        )

    def event(
        self,
        run_id: UUID,
        status: str,
        node: str | None = None,
        error: str | None = None,
        warnings: tuple[str, ...] = (),
        at: datetime | None = None,
    ) -> None:
        self.conn.execute(
            text("""INSERT INTO run_events(workspace_id, run_id, sequence, kind, status,
                                           node_id, error_code, warnings, created_at)
                    SELECT :space, :run, COALESCE(max(sequence), 0)+1, :kind, :status,
                           :node, :error, :warnings, COALESCE(:at, clock_timestamp())
                    FROM run_events WHERE workspace_id=:space AND run_id=:run"""),
            {
                "space": self.workspace,
                "run": run_id,
                "kind": "step" if node else "run",
                "at": at,
                "status": status,
                "node": node,
                "error": error,
                "warnings": Jsonb(warnings),
            },
        )

    def run(self, run_id: UUID) -> Document:
        Sources(self).authorize_run(run_id)
        return self.one(
            """SELECT r.run_id, r.workflow_version_id, r.mode, r.input_refs, r.snapshot,
                      r.mode='dry_run' AS dry_run, (r.snapshot->>'replay_of')::uuid AS replay_of,
                      r.digest AS input_digest, r.created_at, v.number, v.digest,
                      v.graph, v.contracts, s.status, s.dispatch,
                      last_event.error_code, last_event.warnings
               FROM run_inputs r JOIN runs s USING (workspace_id, run_id)
               JOIN versions v ON v.workspace_id=r.workspace_id
                 AND v.id=r.workflow_version_id
               JOIN LATERAL (
                   SELECT error_code, warnings FROM run_events
                   WHERE workspace_id=r.workspace_id AND run_id=r.run_id AND kind='run'
                   ORDER BY sequence DESC LIMIT 1
               ) last_event ON true
               WHERE r.workspace_id=:space AND r.run_id=:id""",
            id=run_id,
        )
