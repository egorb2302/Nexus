from dataclasses import replace
from datetime import datetime
from uuid import UUID

from psycopg.types.json import Jsonb
from sqlalchemy import text

from .contracts import Graph
from .database import StorageError
from .engine import Outcome, Plan, Step, Work, prepare_step, run_status
from .inbox import save
from .models import ModelRunner
from .registry import Catalog
from .revisions import Document, contracts_for, digest, execution_digest
from .sources import Sources
from .storage import Store
from .validation import InvalidGraph

ACTIVE = {"queued", "running", "retry_wait"}


class Execution:
    def __init__(self, store: Store, run_id: UUID):
        self.store = store
        self.run_id = run_id
        self.params = {"space": store.workspace, "run": run_id}

    def state(self, *, lock: bool = False) -> Document:
        query = "SELECT run_id, status FROM runs WHERE workspace_id=:space AND run_id=:run"
        return self.store.one(query + (" FOR UPDATE" if lock else ""), **self.params)

    def transition(
        self, status: str, error: str | None = None, warnings: tuple[str, ...] = ()
    ) -> Document:
        result = self.store.one(
            """UPDATE runs SET status=:status WHERE workspace_id=:space AND run_id=:run
               RETURNING run_id, status""",
            status=status,
            **self.params,
        )
        self.store.event(self.run_id, status, error=error, warnings=warnings)
        return result

    def cancel(self) -> Document:
        current = self.state(lock=True)
        if current["status"] == "cancelled":
            return current
        if current["status"] not in ACTIVE:
            raise StorageError(409, "run_finished", "The run has already finished")
        self.store.conn.execute(
            text("""UPDATE attempts SET status='cancelled', finished_at=clock_timestamp()
                    WHERE workspace_id=:space AND run_id=:run AND status='active'"""),
            self.params,
        )
        self.close_delivery()
        return self.transition("cancelled")

    def close_delivery(self) -> None:
        self.store.conn.execute(
            text("""UPDATE outbox SET closed_at=clock_timestamp()
                    WHERE workspace_id=:space AND run_id=:run AND closed_at IS NULL"""),
            self.params,
        )

    def events(self, after: int) -> list[Document]:
        self.state()
        rows = self.store.conn.execute(
            text("""SELECT sequence, kind, status, node_id, error_code, warnings, created_at
                    FROM run_events WHERE workspace_id=:space AND run_id=:run
                    AND sequence>:after ORDER BY sequence"""),
            {**self.params, "after": after},
        )
        return [dict(row) for row in rows.mappings()]

    def steps(self) -> list[Document]:
        self.state()
        Sources(self.store).authorize_run(self.run_id)
        rows = self.store.conn.execute(
            text("""SELECT ordinal, node_id, status, input_digest, port, output, narrative,
                           warnings, error_code, created_at
                    FROM step_runs WHERE workspace_id=:space AND run_id=:run ORDER BY ordinal"""),
            self.params,
        )
        return [dict(row) for row in rows.mappings()]

    def attempts(self) -> list[Document]:
        self.state()
        rows = self.store.conn.execute(
            text("""SELECT ordinal, number, node_id, input_digest, status, error_code,
                           started_at, heartbeat_at, lease_until, deadline_at, finished_at
                    FROM attempts WHERE workspace_id=:space AND run_id=:run
                    ORDER BY ordinal, number"""),
            self.params,
        )
        return [dict(row) for row in rows.mappings()]

    def inbox(self) -> list[Document]:
        self.state()
        Sources(self.store).authorize_run(self.run_id)
        rows = self.store.conn.execute(
            text("""SELECT node_id, item_id, brief, created_at FROM demo_inbox
                    WHERE workspace_id=:space AND run_id=:run
                    UNION ALL SELECT node_id, item_id, brief, created_at FROM local_inbox
                    WHERE workspace_id=:space AND run_id=:run ORDER BY created_at, node_id"""),
            self.params,
        )
        return [dict(row) for row in rows.mappings()]

    def save_step(self, step: Step, ordinal: int, started: datetime | None) -> None:
        result = step.result
        self.store.conn.execute(
            text("""INSERT INTO step_runs(workspace_id, run_id, node_id, ordinal,
                            status, input_digest, port, output, warnings, error_code, narrative)
                    VALUES (:space, :run, :node, :ordinal, :status, :digest, :port,
                            :output, :warnings, :error, :narrative)"""),
            {
                **self.params,
                "node": step.node_id,
                "ordinal": ordinal,
                "status": result.status,
                "digest": step.input_digest,
                "port": result.port,
                "output": Jsonb(result.output),
                "warnings": Jsonb(result.warnings),
                "error": result.error_code,
                "narrative": result.narrative,
            },
        )
        if started and result.status not in {"blocked", "skipped"}:
            self.store.event(self.run_id, "running", step.node_id, at=started)
        self.store.event(
            self.run_id, result.status, step.node_id, result.error_code, result.warnings
        )

    def advance(self, catalog: Catalog, *, timed: bool = False) -> Document:
        current = self.state(lock=True)
        if current["status"] not in ACTIVE:
            return current
        run = self.store.run(self.run_id)
        if run["dispatch"] != "manual":
            raise StorageError(409, "background_run", "A worker owns this run")
        work = self.prepare(run, catalog)
        if work is None:
            return self.state()
        started = self.store.conn.scalar(text("SELECT clock_timestamp()")) if timed else None
        return self.complete(work, work.evaluate(), started)

    def prepare(self, run: Document, catalog: Catalog, token: UUID | None = None) -> Work | None:
        if run["status"] != "running":
            self.transition("running")
        try:
            graph = Graph.model_validate(run["graph"])
            plan = Plan.build(graph)
        except ValueError, InvalidGraph:
            self.transition("failed", "invalid_snapshot_graph")
            return None
        if (
            (run["mode"] == "local") != run["snapshot"].get("local_inbox", False)
            or contracts_for(graph, catalog) != run["contracts"]
            or execution_digest(run["graph"], run["contracts"]) != run["digest"]
            or digest(run["snapshot"]) != run["input_digest"]
        ):
            self.transition("failed", "snapshot_mismatch")
            return None
        completed = {
            row["node_id"]: Outcome(
                row["status"],
                row["port"],
                row["output"],
                row["error_code"],
                tuple(row["warnings"]),
                row["narrative"],
            )
            for row in self.steps()
        }
        work = prepare_step(plan, completed, run)
        node = plan.nodes[work.node_id]
        run["snapshot"] = Sources(self.store).materialize(run["snapshot"], node.id, node.type[5:])
        if settings := run["snapshot"].get("model"):
            return replace(
                work,
                model=ModelRunner(
                    self.store.workspace,
                    self.run_id,
                    settings,
                    work.input_digest,
                    token,
                    self.store.conn if token is None else None,
                ),
            )
        return work

    def complete(self, work: Work, outcome: Outcome, started: datetime | None = None) -> Document:
        self.save_step(
            Step(work.node_id, work.input_digest, outcome), len(work.previous) + 1, started
        )
        save(self.store, work, outcome)
        completed = {**work.previous, work.node_id: outcome}
        status = run_status(work.plan, completed)
        if status == "running":
            return self.state()
        warnings = tuple(w for result in completed.values() for w in result.warnings)
        error = next(
            (
                result.error_code
                for cause in ("failed", "blocked")
                for result in completed.values()
                if result.status == cause
            ),
            None,
        )
        return self.transition(status, error if status == "failed" else None, warnings)
