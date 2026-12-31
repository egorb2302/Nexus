from typing import Annotated, TypedDict
from uuid import UUID, uuid4

from langchain_core.runnables import RunnableLambda
from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context
from psycopg.types.json import Jsonb
from pydantic import Field
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from . import approvals
from .contracts import Contract
from .database import StorageError, database, unavailable
from .knowledge import Knowledge, Label
from .retrieval import tokens
from .revisions import Command, Document
from .sources import Sources
from .storage import Store

type InputId = Annotated[UUID, Field(strict=False)]
TOOLS = ("lexical", "hybrid", "citation", "simulate")


class Simulation(Contract):
    approval_id: InputId
    payload_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


class StartAgent(Command):
    collection_id: InputId
    query: Label
    required_hits: int = Field(default=1, ge=1, le=5)
    max_tools: int = Field(default=10, ge=1, le=10)
    simulation: Simulation | None = None


def authorize(store: Store, run: UUID, node: str, collection: UUID) -> int:
    current = Knowledge(store).access(collection)
    params = {"space": store.workspace, "run": run, "node": node}
    store.conn.execute(
        text("""SELECT s.id FROM run_sources r JOIN sources s
        ON r.workspace_id=s.workspace_id AND r.source_id=s.id
        WHERE r.workspace_id=:space AND r.run_id=:run ORDER BY s.id FOR SHARE OF s"""),
        params,
    )
    Sources(store).authorize_run(run)
    store.one(
        """SELECT i.item_id FROM local_inbox i JOIN runs r USING(workspace_id,run_id)
        WHERE i.workspace_id=:space AND i.run_id=:run AND i.node_id=:node
        AND r.status IN ('succeeded','partial') FOR UPDATE OF i""",
        **params,
    )
    return int(current["revision"])


def start(store: Store, run: UUID, node: str, body: StartAgent) -> Document:
    revision = authorize(store, run, node, body.collection_id)
    if not tokens(body.query):
        raise StorageError(422, "empty_query", "Enter a search term")

    def insert() -> Document:
        simulation = body.simulation
        if simulation:
            approved = approvals.history(store, run, node)
            if not any(
                row["id"] == simulation.approval_id
                and row["status"] == "approved"
                and row["payload_hash"] == simulation.payload_hash
                for row in approved
            ):
                raise approvals.stale()
        agent = uuid4()
        store.conn.execute(
            text("""INSERT INTO agent_checkpoints
            (workspace_id,agent_id,run_id,node_id,collection_id,revision,query,
             required_hits,max_tools,approval_id,payload_hash)
            VALUES (:space,:agent,:run,:node,:collection,:revision,:query,
                    :required,:maximum,:approval,:payload)"""),
            dict(
                space=store.workspace,
                agent=agent,
                run=run,
                node=node,
                collection=body.collection_id,
                revision=revision,
                query=body.query,
                required=body.required_hits,
                maximum=body.max_tools,
                approval=simulation.approval_id if simulation else None,
                payload=simulation.payload_hash if simulation else None,
            ),
        )
        return {"agent_id": agent, "trace_id": run}

    return store.once(f"agent:{run}:{node}", body, insert)


def checkpoint(store: Store, agent: UUID) -> Document:
    ref = store.one(
        """SELECT run_id,node_id,collection_id FROM agent_checkpoints
        WHERE workspace_id=:space AND agent_id=:agent""",
        agent=agent,
    )
    revision = authorize(store, ref["run_id"], ref["node_id"], ref["collection_id"])
    row = store.one(
        """SELECT * FROM agent_checkpoints
        WHERE workspace_id=:space AND agent_id=:agent FOR UPDATE""",
        agent=agent,
    )
    if row["revision"] != revision:
        raise StorageError(
            409, "collection_changed", "Start a new review for this collection revision"
        )
    return row


def count_tools(store: Store, run: UUID) -> int:
    return int(
        store.conn.scalar(
            text("""SELECT count(*) FROM agent_events
        WHERE workspace_id=:space AND run_id=:run"""),
            dict(space=store.workspace, run=run),
        )
        or 0
    )


def read(store: Store, agent: UUID, receipt: Document | None = None) -> Document:
    row = checkpoint(store, agent)
    events = store.conn.execute(
        text("""SELECT sequence,tool,outcome,created_at FROM agent_events
        WHERE workspace_id=:space AND agent_id=:agent ORDER BY sequence"""),
        dict(space=store.workspace, agent=agent),
    )
    if receipt is not None:
        row.update(receipt)
        row["citations"] = row["citations"][: receipt["verified"]]
    return {
        "agent_id": agent,
        "trace_id": row["run_id"],
        "node_id": row["node_id"],
        "status": row["status"],
        "next_tool": row["next_tool"] or None,
        "tools_used": row["tools_used"],
        "max_tools": row["max_tools"],
        "citations": row["citations"],
        "events": [
            dict(item) for item in events.mappings() if item["sequence"] <= row["tools_used"]
        ],
    }


def perform(store: Store, row: Document, tool: str) -> str:
    knowledge = Knowledge(store)
    collection = row["collection_id"]
    if tool in ("lexical", "hybrid"):
        hits = knowledge.search(
            collection, row["query"], row["required_hits"], hybrid=tool == "hybrid"
        )
        if len(hits) < row["required_hits"]:
            if tool == "lexical":
                row["next_tool"] = "hybrid"
            else:
                row["status"] = "insufficient_evidence"
            return "insufficient"
        row["pending"] = [
            {k: v for k, v in hit["citation"].items() if k in ("key", "part", "revision", "url")}
            for hit in hits
        ]
        row["next_tool"] = "citation"
        return "found"
    if tool == "citation":
        ref = row["pending"].pop(0)
        knowledge.citation(collection, ref["revision"], ref["key"], ref["part"])
        row["citations"].append(ref)
        if not row["pending"]:
            if row["approval_id"]:
                row["next_tool"] = "simulate"
            else:
                row["status"] = "succeeded"
        return "verified"
    if tool == "simulate" and row["approval_id"] and len(row["citations"]) == row["required_hits"]:
        confirmation = approvals.Confirmation(
            payload_hash=row["payload_hash"], idempotency_key=f"agent:{row['agent_id']}"
        )
        approvals.simulate(store, row["approval_id"], confirmation)
        row["status"] = "succeeded"
        return "simulated"
    raise StorageError(409, "invalid_checkpoint", "Invalid agent transition")


def save(store: Store, row: Document) -> None:
    if row["status"] != "running":
        row.update(next_tool="", pending=[], query="")
    store.conn.execute(
        text("""UPDATE agent_checkpoints SET status=:status,next_tool=:next_tool,
        tools_used=:tools_used,pending=:pending,citations=:citations,query=:query
        WHERE workspace_id=:workspace_id AND agent_id=:agent_id"""),
        {**row, "pending": Jsonb(row["pending"]), "citations": Jsonb(row["citations"])},
    )


def reserve(store: Store, row: Document) -> bool:
    run = row["run_id"]
    budget = store.one(
        """SELECT ri.snapshot->'model'->>'max_tool_calls' AS cap
        FROM runs r JOIN run_inputs ri USING(workspace_id,run_id)
        WHERE r.workspace_id=:space AND r.run_id=:run FOR UPDATE OF r""",
        run=run,
    )
    params = dict(space=store.workspace, run=run, agent=row["agent_id"], tool=row["next_tool"])
    interrupted = store.conn.scalar(
        text("""UPDATE agent_events SET outcome='interrupted'
        WHERE workspace_id=:space AND agent_id=:agent AND outcome='reserved' RETURNING tool"""),
        params,
    )
    remaining = min(int(budget["cap"] or 10), 10) - count_tools(store, run)
    if interrupted == "simulate":
        row["status"] = "reconciliation_required"
    elif remaining <= 0 or row["tools_used"] >= row["max_tools"]:
        row["status"] = "budget_exhausted"
    elif (
        interrupted
        and store.conn.scalar(
            text("""SELECT count(*) FROM (
        SELECT outcome FROM agent_events WHERE workspace_id=:space AND agent_id=:agent
        ORDER BY sequence DESC LIMIT 3) e WHERE outcome='interrupted'"""),
            params,
        )
        == 3
    ):
        row["status"] = "retry_exhausted"
    else:
        row["tools_used"] += 1
        store.conn.execute(
            text("""INSERT INTO agent_events
            (workspace_id,run_id,agent_id,sequence,tool,outcome)
            VALUES (:space,:run,:agent,:seq,:tool,'reserved')"""),
            {**params, "seq": row["tools_used"]},
        )
    save(store, row)
    return remaining == 1 or row["tools_used"] >= row["max_tools"]


def finish(store: Store, row: Document, last: bool) -> None:
    try:
        with store.conn.begin_nested():
            outcome = perform(store, row, row["next_tool"])
    except StorageError as error:
        if error.status >= 500:
            raise
        outcome = error.code
        row["status"] = "blocked"
    store.conn.execute(
        text("""UPDATE agent_events SET outcome=:outcome
        WHERE workspace_id=:space AND agent_id=:agent AND sequence=:seq"""),
        dict(space=store.workspace, agent=row["agent_id"], seq=row["tools_used"], outcome=outcome),
    )
    if last and row["status"] == "running":
        row["status"] = "budget_exhausted"
    save(store, row)


class Cursor(TypedDict):
    tool: str


def run_graph(store: Store, agent: UUID, body: Command, single: bool) -> Document:
    operation = f"agent-{'step' if single else 'resume'}:{agent}"
    conn = store.conn

    def remember(row: Document) -> Document:
        return store.once(
            operation,
            body,
            lambda: {
                "status": row["status"],
                "next_tool": row["next_tool"],
                "tools_used": row["tools_used"],
                "verified": len(row["citations"]),
            },
        )

    def load() -> Document:
        conn.execute(text("SET LOCAL transaction_timeout = '10s'"))
        conn.execute(text("SET LOCAL statement_timeout = '2s'"))
        return checkpoint(store, agent)

    def route(cursor: Cursor) -> str:
        return cursor["tool"] or END

    def turn(cursor: Cursor) -> Cursor:
        with conn.begin():
            row = load()
            if cursor["tool"] != row["next_tool"]:
                raise StorageError(409, "checkpoint_changed", "Reload the agent")
            last = reserve(store, row)
            if row["status"] != "running":
                remember(row)
                return Cursor(tool="")
        with conn.begin():
            row = load()
            finish(store, row, last)
            if single or not row["next_tool"]:
                remember(row)
                return Cursor(tool="")
            return Cursor(tool=row["next_tool"])

    with conn.begin():
        initial = load()
        cached = conn.scalar(
            text("""SELECT response FROM commands
            WHERE workspace_id=:space AND operation=:op AND command_key=:key"""),
            dict(space=store.workspace, op=operation, key=body.idempotency_key),
        )
        if cached is not None or not initial["next_tool"]:
            return read(store, agent, remember(initial))
    graph = StateGraph(Cursor)
    graph.add_conditional_edges(START, route)
    for name in TOOLS:
        graph.add_node(name, RunnableLambda(turn))
        graph.add_conditional_edges(name, route)
    with tracing_context(enabled=False):
        graph.compile().invoke(Cursor(tool=initial["next_tool"]), {"recursion_limit": 16})
    with conn.begin():
        return read(store, agent, remember(load()))


def execute(workspace: UUID, agent: UUID, body: Command, single: bool) -> Document:
    try:
        with database().connect() as conn:
            key = dict(name=f"agent:{workspace}:{agent}")
            try:
                with conn.begin():
                    conn.execute(text("SET LOCAL statement_timeout = '5s'"))
                    conn.execute(text("SELECT pg_advisory_lock(hashtextextended(:name,0))"), key)
                result = run_graph(Store(conn, workspace), agent, body, single)
                with conn.begin():
                    conn.execute(text("SELECT pg_advisory_unlock(hashtextextended(:name,0))"), key)
                return result
            except BaseException:
                conn.invalidate()
                raise
    except OperationalError:
        raise unavailable() from None


def accept(store: Store, agent: UUID, body: Command) -> Document:
    row = checkpoint(store, agent)
    if row["status"] == "running":
        store.conn.execute(
            text("""UPDATE agent_checkpoints SET recover_after=clock_timestamp()
            WHERE workspace_id=:space AND agent_id=:agent AND recover_after IS NULL"""),
            dict(space=store.workspace, agent=agent),
        )
    return store.once(
        f"agent-queue:{agent}",
        body,
        lambda: {"agent_id": agent, "trace_id": row["run_id"], "url": f"/api/v1/agents/{agent}"},
    )


def resume(workspace: UUID, agent: UUID, body: Command) -> None:
    try:
        execute(workspace, agent, body, single=False)
    except StorageError:
        return


def recover(store: Store) -> list[tuple[UUID, Command]]:
    rows = store.conn.execute(
        text("""WITH due AS (
            SELECT a.agent_id,c.command_key FROM agent_checkpoints a
            CROSS JOIN LATERAL (
                SELECT command_key FROM commands WHERE workspace_id=a.workspace_id
                AND operation='agent-queue:' || a.agent_id::text ORDER BY command_key LIMIT 1
            ) c
            WHERE a.workspace_id=:space AND a.status='running'
              AND a.recover_after<=statement_timestamp()
            ORDER BY a.recover_after,a.agent_id LIMIT 30 FOR UPDATE OF a SKIP LOCKED
        )
        UPDATE agent_checkpoints a SET recover_after=clock_timestamp()+interval '30 seconds'
        FROM due WHERE a.workspace_id=:space AND a.agent_id=due.agent_id
        RETURNING a.agent_id,due.command_key"""),
        dict(space=store.workspace),
    )
    return [(agent, Command(idempotency_key=key)) for agent, key in rows]
