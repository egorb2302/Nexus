from uuid import UUID

from psycopg.types.json import Jsonb
from sqlalchemy import text

from .contracts import Graph
from .database import StorageError
from .engine import Outcome, Plan, Step, next_step, run_status
from .registry import Catalog
from .revisions import Document, contracts_for, digest, execution_digest
from .storage import Store
from .validation import InvalidGraph

ACTIVE = {"queued", "running"}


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
        return self.transition("cancelled")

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
        rows = self.store.conn.execute(
            text("""SELECT ordinal, node_id, status, input_digest, port, output, warnings,
                           error_code, created_at
                    FROM step_runs WHERE workspace_id=:space AND run_id=:run ORDER BY ordinal"""),
            self.params,
        )
        return [dict(row) for row in rows.mappings()]

    def save_step(self, step: Step, ordinal: int) -> None:
        result = step.result
        self.store.conn.execute(
            text("""INSERT INTO step_runs(workspace_id, run_id, node_id, ordinal,
                            status, input_digest, port, output, warnings, error_code)
                    VALUES (:space, :run, :node, :ordinal, :status, :digest, :port,
                            :output, :warnings, :error)"""),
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
            },
        )
        self.store.event(
            self.run_id, result.status, step.node_id, result.error_code, result.warnings
        )

    def advance(self, catalog: Catalog) -> Document:
        current = self.state(lock=True)
        if current["status"] not in ACTIVE:
            return current
        run = self.store.run(self.run_id)
        if current["status"] == "queued":
            current = self.transition("running")
        try:
            graph = Graph.model_validate(run["graph"])
            plan = Plan.build(graph)
        except ValueError, InvalidGraph:
            return self.transition("failed", "invalid_snapshot_graph")
        if (
            run["mode"] != "dry_run"
            or contracts_for(graph, catalog) != run["contracts"]
            or execution_digest(run["graph"], run["contracts"]) != run["digest"]
            or digest(run["snapshot"]) != run["input_digest"]
        ):
            return self.transition("failed", "snapshot_mismatch")
        completed = {
            row["node_id"]: Outcome(
                row["status"], row["port"], row["output"], row["error_code"], tuple(row["warnings"])
            )
            for row in self.steps()
        }
        step = next_step(plan, completed, run)
        self.save_step(step, len(completed) + 1)
        completed[step.node_id] = step.result
        status = run_status(plan, completed)
        if status == "running":
            return current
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
