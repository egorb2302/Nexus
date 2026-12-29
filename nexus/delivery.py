from dataclasses import dataclass
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb
from sqlalchemy import text

from .engine import Outcome, Work
from .execution import ACTIVE, Execution
from .registry import catalog
from .sources import Sources
from .storage import Store

CATALOG = catalog()
LEASE = 4


@dataclass(frozen=True)
class Attempt:
    run_id: UUID
    token: UUID
    number: int
    work: Work

    @property
    def max_retries(self) -> int:
        node = self.work.plan.nodes[self.work.node_id]
        contract = self.work.run["contracts"]["nodes"][f"{node.type}@{node.version}"]
        return int(contract["retry_policy"]["max_retries"])


@dataclass(frozen=True)
class Delivery:
    id: UUID
    timeout: int


def reserve(store: Store) -> Delivery | None:
    result = store.conn.execute(
        text("""WITH due AS (
                    SELECT id FROM outbox o
                    WHERE workspace_id=:space AND closed_at IS NULL
                      AND next_send_at <= statement_timestamp()
                      AND available_at <= statement_timestamp()
                      AND NOT EXISTS (
                          SELECT FROM attempts a WHERE a.workspace_id=o.workspace_id
                            AND a.run_id=o.run_id AND a.status='active'
                            AND a.lease_until > statement_timestamp()
                      )
                    ORDER BY next_send_at, id LIMIT 1 FOR UPDATE SKIP LOCKED
                )
                UPDATE outbox SET next_send_at=clock_timestamp()+interval '3 seconds',
                                  deliveries=deliveries+1
                FROM due WHERE outbox.id=due.id RETURNING outbox.id, timeout_seconds"""),
        {"space": store.workspace},
    ).one_or_none()
    return Delivery(result.id, result.timeout_seconds) if result else None


def claim(store: Store, delivery: UUID) -> Attempt | None:
    run_id = store.conn.scalar(
        text("""SELECT run_id FROM outbox WHERE workspace_id=:space
                AND id=:id AND closed_at IS NULL"""),
        {"space": store.workspace, "id": delivery},
    )
    if run_id is None:
        return None
    job = Execution(store, run_id)
    if job.state(lock=True)["status"] not in ACTIVE:
        return None
    if not Sources(store).can_read(run_id):
        job.cancel()
        return None
    ordinal = store.conn.scalar(
        text("""SELECT ordinal FROM outbox WHERE workspace_id=:space AND id=:id
                AND closed_at IS NULL AND available_at <= clock_timestamp() FOR UPDATE"""),
        {**job.params, "id": delivery},
    )
    if ordinal is None:
        return None
    params = {**job.params, "ordinal": ordinal}
    last = (
        store.conn.execute(
            text("""SELECT number, status, lease_until > clock_timestamp() AS live,
                       lease_until = deadline_at AS timed_out
                FROM attempts WHERE workspace_id=:space AND run_id=:run AND ordinal=:ordinal
                ORDER BY number DESC LIMIT 1 FOR UPDATE"""),
            params,
        )
        .mappings()
        .one_or_none()
    )
    if last and last["status"] == "active" and last["live"]:
        return None
    run = store.run(run_id)
    number = 1 if not last else last["number"] + 1
    error = None
    if last and last["status"] == "active":
        error = "step_timeout" if last["timed_out"] else "lease_expired"
        store.conn.execute(
            text("""UPDATE attempts SET status='expired', finished_at=clock_timestamp(),
                           error_code=:error WHERE workspace_id=:space AND run_id=:run
                           AND status='active'"""),
            {**params, "error": error},
        )
    token = uuid4()
    work = job.prepare(run, CATALOG, token)
    if work is None:
        job.close_delivery()
        return None
    if run["dispatch"] != "background" or ordinal != len(work.previous) + 1:
        job.transition("failed", "invalid_delivery")
        job.close_delivery()
        return None
    attempt = Attempt(run_id, token, number, work)
    if number > 3 or (error == "step_timeout" and number > 1 + attempt.max_retries):
        commit_result(job, work, Outcome("failed", error_code=error or "attempt_limit"))
        return None
    node = work.plan.nodes[work.node_id]
    contract = run["contracts"]["nodes"][f"{node.type}@{node.version}"]
    store.conn.execute(
        text("""INSERT INTO attempts(workspace_id, run_id, ordinal, number, token, node_id,
                                     input_digest, lease_until, deadline_at)
                VALUES (:space, :run, :ordinal, :number, :token, :node, :digest,
                        statement_timestamp()+make_interval(secs=>:lease),
                        statement_timestamp()+make_interval(secs=>:timeout))"""),
        {
            **params,
            "token": attempt.token,
            "number": number,
            "node": work.node_id,
            "digest": work.input_digest,
            "lease": LEASE,
            "timeout": contract["timeout_seconds"],
        },
    )
    return attempt


def heartbeat(store: Store, token: UUID) -> bool:
    return bool(
        store.conn.scalar(
            text("""UPDATE attempts SET heartbeat_at=clock_timestamp(),
                       lease_until=least(deadline_at, clock_timestamp()+make_interval(secs=>:lease))
                WHERE workspace_id=:space AND token=:token AND status='active'
                  AND lease_until > clock_timestamp() RETURNING true"""),
            {"space": store.workspace, "token": token, "lease": LEASE},
        )
    )


def finish(store: Store, attempt: Attempt, result: Outcome, *, transient: bool = False) -> bool:
    job = Execution(store, attempt.run_id)
    if job.state(lock=True)["status"] != "running":
        return False
    if not Sources(store).can_read(attempt.run_id):
        job.cancel()
        return False
    accepted = store.conn.scalar(
        text("""UPDATE attempts SET status=:status, error_code=:error, finished_at=clock_timestamp()
                WHERE workspace_id=:space AND run_id=:run AND token=:token
                  AND status='active' AND lease_until > clock_timestamp() RETURNING true"""),
        {
            **job.params,
            "token": attempt.token,
            "status": "failed" if result.status == "failed" else "completed",
            "error": result.error_code,
        },
    )
    if not accepted:
        return False
    if transient and result.status == "failed" and attempt.number <= attempt.max_retries:
        store.conn.execute(
            text("""UPDATE outbox SET available_at=statement_timestamp()+interval '1 second',
                           next_send_at=statement_timestamp()
                    WHERE workspace_id=:space AND run_id=:run AND closed_at IS NULL"""),
            job.params,
        )
        job.transition("retry_wait", result.error_code)
    else:
        commit_result(job, attempt.work, result)
    return True


def commit_result(job: Execution, work: Work, result: Outcome) -> None:
    state = job.complete(work, result)
    if work.plan.nodes[work.node_id].type == "inbox" and result.status == "succeeded":
        parent, _ = work.plan.incoming[work.node_id]["item"]
        job.store.conn.execute(
            text("""INSERT INTO demo_inbox(workspace_id, run_id, node_id, item_id, brief)
                    VALUES (:space, :run, :node, :item, :brief)"""),
            {
                **job.params,
                "node": work.node_id,
                "item": result.output["item_id"],
                "brief": Jsonb(work.previous[parent].output),
            },
        )
    job.close_delivery()
    if state["status"] == "running":
        ordinal = len(work.previous) + 2
        node = work.plan.nodes[work.plan.order[ordinal - 1]]
        contract = work.run["contracts"]["nodes"][f"{node.type}@{node.version}"]
        job.store.enqueue(job.run_id, ordinal, contract["timeout_seconds"])
