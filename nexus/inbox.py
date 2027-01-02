from datetime import datetime
from uuid import UUID

from psycopg.types.json import Jsonb
from sqlalchemy import text

from .database import StorageError
from .engine import Outcome, Work
from .revisions import Document, digest
from .sources import Sources, permitted
from .storage import Store


def context(work: Work) -> Document:
    snapshot = work.run["snapshot"]
    parent, _ = work.plan.incoming[work.node_id]["item"]
    lineage = {parent}
    for name in reversed(work.plan.order):
        if name in lineage:
            lineage.update(p for p, _ in work.plan.incoming[name].values())
    warnings: list[str] = []
    sources = []
    for name, result in work.previous.items():
        if name not in lineage:
            continue
        warnings.extend(result.warnings)
        node = work.plan.nodes[name]
        if node.type not in {"manual", "read_notes", "read_calendar"}:
            continue
        kind = "calendar" if node.type == "read_calendar" else "notes"
        pin = snapshot.get("sources", {}).get(name, {})
        sources.append(
            {
                "node_id": name,
                "kind": kind,
                "source_id": pin.get("source_id", kind),
                "revision": pin.get("revision"),
                "checked_at": pin.get("checked_at"),
                "last_success_at": pin.get("last_success_at"),
                "error_code": pin.get("error_code") or result.error_code,
                "status": "unavailable"
                if result.error_code
                else "ok"
                if result.output
                else "empty",
            }
        )
    today = {
        key for pin in snapshot.get("sources", {}).values() for key in pin.get("due_today", [])
    }
    return {
        "dataset": snapshot["dataset"],
        "trigger": snapshot.get("trigger"),
        "due_today": [
            digest(task["source_ref"]) in today for task in work.previous[parent].output["tasks"]
        ]
        if snapshot.get("trigger")
        else None,
        "simulated": snapshot["model"]["simulated"],
        "narrative": work.previous[parent].narrative,
        "warnings": warnings,
        "status": "partial" if warnings else "succeeded",
        "sources": sources,
    }


def save(store: Store, work: Work, result: Outcome) -> None:
    if work.plan.nodes[work.node_id].type != "inbox" or result.status != "succeeded":
        return
    parent, _ = work.plan.incoming[work.node_id]["item"]
    params = {
        "space": store.workspace,
        "run": work.run["run_id"],
        "node": work.node_id,
        "item": result.output["item_id"],
        "brief": Jsonb(work.previous[parent].output),
    }
    if work.run["mode"] == "local":
        store.conn.execute(
            text("""INSERT INTO local_inbox(workspace_id, run_id, node_id, item_id, brief, context)
                    VALUES (:space, :run, :node, :item, :brief, :context)"""),
            {**params, "context": Jsonb(context(work))},
        )
    elif work.run["dispatch"] == "background":
        store.conn.execute(
            text("""INSERT INTO demo_inbox(workspace_id, run_id, node_id, item_id, brief)
                    VALUES (:space, :run, :node, :item, :brief)"""),
            params,
        )


def timing(task: Document, now: datetime, today: bool | None = None) -> Document:
    waiting = task.get("waiting_since")
    due = datetime.fromisoformat(task["due_at"]) if task.get("due_at") else None
    state = None
    if due:
        if today is None:
            today = due.date() == now.date()
        state = "overdue" if due < now else "today" if today else "upcoming"
    return {
        "waiting_seconds": int((now - datetime.fromisoformat(waiting)).total_seconds())
        if waiting and task["status"] == "waiting"
        else None,
        "due_state": state,
    }


def feed(store: Store, limit: int, offset: int) -> list[Document]:
    grants = store.conn.execute(
        text("SELECT id, kind, files, binding, revoked_at FROM sources WHERE workspace_id=:space"),
        {"space": store.workspace},
    ).mappings()
    allowed = [row["id"] for row in grants if permitted(dict(row))]
    rows = store.conn.execute(
        text("""SELECT i.run_id, i.node_id, i.item_id, i.created_at,
                       i.brief->>'as_of' AS as_of, i.context->>'status' AS status,
                       i.context->>'dataset' AS dataset, i.context->'simulated' AS simulated,
                       jsonb_array_length(i.brief->'tasks') AS tasks,
                       jsonb_array_length(i.brief->'events') AS events
                FROM local_inbox i WHERE i.workspace_id=:space AND NOT EXISTS (
                    SELECT FROM run_sources rs WHERE rs.workspace_id=i.workspace_id
                    AND rs.run_id=i.run_id AND NOT rs.source_id=ANY(CAST(:allowed AS uuid[])))
                ORDER BY i.created_at DESC, i.run_id DESC, i.node_id DESC
                LIMIT :take OFFSET :skip"""),
        {"space": store.workspace, "take": limit, "skip": offset, "allowed": allowed},
    )
    return [
        {**row, "url": f"/api/v1/inbox/{row['run_id']}/{row['node_id']}"} for row in rows.mappings()
    ]


def detail(store: Store, run: UUID, node: str) -> Document:
    Sources(store).authorize_run(run)
    row = store.one(
        """SELECT run_id, node_id, item_id, brief, context, created_at FROM local_inbox
           WHERE workspace_id=:space AND run_id=:run AND node_id=:node""",
        run=run,
        node=node,
    )
    brief = row["brief"]
    now = datetime.fromisoformat(brief["as_of"])
    today = row["context"].pop("due_today", None)
    for kind in ("tasks", "events"):
        for index, item in enumerate(brief[kind]):
            item["source_url"] = f"/api/v1/inbox/{run}/{node}/{kind}/{index}"
            if kind == "tasks":
                item.update(timing(item, now, today[index] if today is not None else None))
    metadata = row.pop("context")
    return {**row, **metadata}


def origin(store: Store, run: UUID, node: str, kind: str, index: int) -> Document:
    record = detail(store, run, node)
    items = record["brief"][kind]
    if 0 <= index < len(items):
        ref = items[index]["source_ref"]
        snapshot = store.run(run)["snapshot"]
        if snapshot["dataset"] == "connected":
            rows = Sources(store).revision(UUID(ref["source_id"]), ref["revision"])
        else:
            rows = snapshot["notes" if kind == "tasks" else "meetings"]
        for row in rows:
            if row["source_ref"] == ref:
                return dict(row)
    raise StorageError(404, "not_found", "Source item not found")


def remove(store: Store, run: UUID, node: str) -> None:
    from . import locks

    locks.require_lock(store)
    Sources(store).authorize_run(run)
    store.conn.execute(
        text("DELETE FROM local_inbox WHERE workspace_id=:space AND run_id=:run AND node_id=:node"),
        {"space": store.workspace, "run": run, "node": node},
    )
