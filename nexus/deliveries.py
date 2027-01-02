from typing import Literal, cast
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, Field, model_validator
from sqlalchemy import text

from . import approvals, telegram
from .database import DEMO_SPACE, StorageError, database
from .revisions import Command, Document, digest
from .sources import Sources
from .storage import Store
from .telegram import Config, SendResult


class DeliveryPartRecord(BaseModel):
    part_index: int
    text: str
    status: str
    error_code: str | None
    http_status: int | None
    provider_message_id: int | None
    attempts: int
    sent_at: AwareDatetime | None
    updated_at: AwareDatetime


class DeliveryEventRecord(BaseModel):
    sequence: int
    status: str
    part_index: int | None
    error_code: str | None
    created_at: AwareDatetime


class DeliveryRecord(BaseModel):
    id: UUID
    approval_id: UUID
    run_id: UUID
    node_id: str
    version_id: UUID
    approval_revision: int
    provider: Literal["telegram"]
    destination_chat_id: str
    connection_generation: int
    payload_hash: str
    content_hash: str
    status: str
    error_code: str | None
    http_status: int | None
    retry_after: int | None
    attempts: int
    next_attempt_at: AwareDatetime | None
    created_at: AwareDatetime
    updated_at: AwareDatetime
    completed_at: AwareDatetime | None
    reconciled_at: AwareDatetime | None
    parts: list[DeliveryPartRecord]
    events: list[DeliveryEventRecord]


class Reconcile(Command):
    outcome: Literal["delivered", "not_delivered"]
    provider_message_id: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def check_receipt(self) -> Reconcile:
        if self.outcome == "not_delivered" and self.provider_message_id is not None:
            raise ValueError("A receipt is only valid for a delivered outcome")
        return self


def _row(store: Store, delivery_id: UUID, *, lock: bool = False) -> Document:
    row = (
        store.conn.execute(
            text(
                """SELECT d.*, d.lease_until > clock_timestamp() AS lease_live,
                          d.next_attempt_at > clock_timestamp() AS retry_waiting
                   FROM external_deliveries d
                   WHERE d.workspace_id=:space AND d.delivery_id=:id"""
                + (" FOR UPDATE" if lock else "")
            ),
            {"space": store.workspace, "id": delivery_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise StorageError(404, "not_found", "Delivery not found")
    return dict(row)


def _record(store: Store, delivery_id: UUID) -> Document:
    row = _row(store, delivery_id)
    parts = store.conn.execute(
        text("""SELECT part_index, text, status, error_code, http_status,
                       provider_message_id, attempts, sent_at, updated_at
                FROM external_delivery_parts
                WHERE workspace_id=:space AND delivery_id=:id ORDER BY part_index"""),
        {"space": store.workspace, "id": delivery_id},
    )
    events = store.conn.execute(
        text("""SELECT sequence, status, part_index, error_code, created_at
                FROM external_delivery_events
                WHERE workspace_id=:space AND delivery_id=:id ORDER BY sequence"""),
        {"space": store.workspace, "id": delivery_id},
    )
    return {
        "id": row["delivery_id"],
        "approval_id": row["approval_id"],
        "run_id": row["run_id"],
        "node_id": row["node_id"],
        "version_id": row["version_id"],
        "approval_revision": row["approval_revision"],
        "provider": row["provider"],
        "destination_chat_id": row["destination_chat_id"],
        "connection_generation": row["connection_generation"],
        "payload_hash": row["payload_hash"],
        "content_hash": row["content_hash"],
        "status": row["status"],
        "error_code": row["error_code"],
        "http_status": row["http_status"],
        "retry_after": row["retry_after"],
        "attempts": row["attempts"],
        "next_attempt_at": row["next_attempt_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "completed_at": row["completed_at"],
        "reconciled_at": row["reconciled_at"],
        "parts": [dict(part) for part in parts.mappings()],
        "events": [dict(event) for event in events.mappings()],
    }


def _event(
    store: Store,
    delivery_id: UUID,
    status: str,
    part_index: int | None = None,
    error_code: str | None = None,
) -> None:
    sequence = store.conn.scalar(
        text("""SELECT COALESCE(max(sequence), 0) + 1 FROM external_delivery_events
                WHERE workspace_id=:space AND delivery_id=:id"""),
        {"space": store.workspace, "id": delivery_id},
    )
    store.conn.execute(
        text("""INSERT INTO external_delivery_events
                (workspace_id, delivery_id, sequence, status, part_index, error_code)
                VALUES (:space, :id, :seq, :status, :part, :error)"""),
        {
            "space": store.workspace,
            "id": delivery_id,
            "seq": sequence,
            "status": status,
            "part": part_index,
            "error": error_code,
        },
    )


def _approval(store: Store, approval_id: UUID, *, lock: bool = False) -> Document | None:
    row = (
        store.conn.execute(
            text(
                """SELECT id, run_id, node_id, version_id, revision, recipient,
                          message AS text, status, payload_hash, provider, destination,
                          connection_generation, expires_at,
                          expires_at <= clock_timestamp() AS expired
                   FROM approvals WHERE workspace_id=:space AND id=:id"""
                + (" FOR UPDATE" if lock else "")
            ),
            {"space": store.workspace, "id": approval_id},
        )
        .mappings()
        .one_or_none()
    )
    return dict(row) if row else None


def _authorization_error(
    store: Store,
    pin: Document,
    approval: Document | None,
    expected: Document,
    settings: Config,
    connection: Document | None,
) -> str | None:
    if approval is None:
        return "approval_removed"
    if approval["status"] != "approved":
        return f"approval_{approval['status']}"
    if approval["expired"]:
        return "approval_expired"
    if approval["provider"] != "telegram":
        return "not_live_channel"
    expected_revision = expected.get("revision", expected.get("approval_revision"))
    if (
        approval["version_id"] != expected["version_id"]
        or approval["revision"] != expected_revision
    ):
        return "approval_changed"
    destination = expected["destination_chat_id"]
    generation = int(expected["connection_generation"])
    if approval["destination"] != destination:
        return "destination_changed"
    if int(approval["connection_generation"] or 0) != generation:
        return "connection_changed"
    if approval["payload_hash"] != expected["payload_hash"]:
        return "approval_changed"
    expected_hash = approvals.payload_hash(
        pin,
        approval["id"],
        approval["recipient"],
        approval["text"],
        approval["provider"],
        approval["destination"],
        int(approval["connection_generation"] or 0),
    )
    if approval["payload_hash"] != expected_hash:
        return "approval_hash_mismatch"
    if approval["recipient"] != f"telegram:{destination}":
        return "recipient_mismatch"
    if not settings.token_valid:
        return "not_configured"
    if not settings.delivery_enabled:
        return "live_delivery_disabled"
    if not settings.allowlist_valid or settings.allowed_chat_id != destination:
        return "destination_not_authorized"
    if connection is None:
        return "connection_unavailable"
    if connection["status"] != "enabled":
        return f"connection_{connection['status']}"
    if int(connection["generation"]) != generation:
        return "connection_changed"
    if connection["destination_chat_id"] != destination:
        return "destination_changed"
    return None


def _fault(reason: str) -> StorageError:
    messages = {
        "not_configured": "Telegram bot credentials are not configured",
        "live_delivery_disabled": "Live Telegram delivery is disabled in the server configuration",
        "destination_not_authorized": "The approved destination is not in the Telegram allowlist",
        "connection_unavailable": "Telegram connection is not enabled",
        "connection_disabled": "Telegram connection is disabled",
        "connection_revoked": "Telegram connection is revoked",
        "connection_changed": "Telegram connection changed. Create a new approval",
    }
    message = messages.get(reason, "Approval is not valid for live delivery")
    return StorageError(409, reason, message)


def _job_parts(store: Store, text: str) -> list[str]:
    return telegram.split_message(text)


def create(store: Store, approval_id: UUID, body: Command) -> Document:
    ref = store.one(
        "SELECT run_id, node_id FROM approvals WHERE workspace_id=:space AND id=:id",
        id=approval_id,
    )
    pin = approvals.lock_item(store, ref["run_id"], ref["node_id"])
    settings = telegram.config()

    def apply() -> Document:
        connection = telegram.connection_row(store, lock=True)
        approval = _approval(store, approval_id, lock=True)
        if approval is None:
            raise StorageError(409, "approval_removed", "Approval no longer exists")
        existing = (
            store.conn.execute(
                text("""SELECT delivery_id FROM external_deliveries
                        WHERE workspace_id=:space AND approval_id=:id AND provider='telegram'"""),
                {"space": store.workspace, "id": approval_id},
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            return {"id": str(existing["delivery_id"])}
        if approval["provider"] != "telegram":
            raise StorageError(
                409, "not_live_channel", "This approval is for local simulation only"
            )
        expected = {
            "version_id": approval["version_id"],
            "revision": approval["revision"],
            "destination_chat_id": approval["destination"],
            "connection_generation": approval["connection_generation"],
            "payload_hash": approval["payload_hash"],
        }
        reason = _authorization_error(store, pin, approval, expected, settings, connection)
        if reason is not None:
            raise _fault(reason)
        parts = _job_parts(store, approval["text"])
        content_hash = digest({"parts": parts})
        delivery_id = uuid4()
        store.conn.execute(
            text("""INSERT INTO external_deliveries
                    (workspace_id, delivery_id, approval_id, run_id, node_id, version_id,
                     approval_revision, provider, destination_chat_id, connection_generation,
                     payload_hash, content_hash)
                    VALUES (:space, :id, :approval, :run, :node, :version, :revision,
                            'telegram', :destination, :generation, :payload, :content)"""),
            {
                "space": store.workspace,
                "id": delivery_id,
                "approval": approval_id,
                "run": approval["run_id"],
                "node": approval["node_id"],
                "version": approval["version_id"],
                "revision": approval["revision"],
                "destination": approval["destination"],
                "generation": approval["connection_generation"],
                "payload": approval["payload_hash"],
                "content": content_hash,
            },
        )
        for index, part in enumerate(parts, 1):
            store.conn.execute(
                text("""INSERT INTO external_delivery_parts
                        (workspace_id, delivery_id, part_index, text, status)
                        VALUES (:space, :id, :part, :text, 'pending')"""),
                {"space": store.workspace, "id": delivery_id, "part": index, "text": part},
            )
        _event(store, delivery_id, "ready")
        return {"id": str(delivery_id)}

    receipt = store.once(f"delivery:{approval_id}", body, apply)
    return _record(store, UUID(str(receipt["id"])))


def list_for_inbox(store: Store, run: UUID, node: str, limit: int, offset: int) -> list[Document]:
    Sources(store).authorize_run(run)
    ids = store.conn.scalars(
        text("""SELECT delivery_id FROM external_deliveries
                WHERE workspace_id=:space AND run_id=:run AND node_id=:node
                ORDER BY created_at DESC, delivery_id DESC LIMIT :take OFFSET :skip"""),
        {"space": store.workspace, "run": run, "node": node, "take": limit, "skip": offset},
    )
    return [_record(store, item) for item in ids]


def get(store: Store, delivery_id: UUID) -> Document:
    row = _row(store, delivery_id)
    Sources(store).authorize_run(row["run_id"])
    return _record(store, delivery_id)


def _recover_row(store: Store, delivery: Document) -> str:
    sending = store.conn.scalar(
        text("""SELECT part_index FROM external_delivery_parts
                WHERE workspace_id=:space AND delivery_id=:id AND status='sending'
                ORDER BY part_index LIMIT 1 FOR UPDATE"""),
        {"space": store.workspace, "id": delivery["delivery_id"]},
    )
    params = {"space": store.workspace, "id": delivery["delivery_id"]}
    if sending is not None:
        store.conn.execute(
            text("""UPDATE external_delivery_parts
                    SET status='unknown', error_code='interrupted_outcome_unknown',
                        updated_at=clock_timestamp()
                    WHERE workspace_id=:space AND delivery_id=:id AND part_index=:part"""),
            {**params, "part": sending},
        )
        store.conn.execute(
            text("""UPDATE external_deliveries
                    SET status='unknown', error_code='interrupted_outcome_unknown',
                        http_status=NULL, retry_after=NULL, next_attempt_at=NULL,
                        attempt_token=NULL, lease_until=NULL, completed_at=NULL,
                        updated_at=clock_timestamp()
                    WHERE workspace_id=:space AND delivery_id=:id"""),
            params,
        )
        _event(store, delivery["delivery_id"], "unknown", sending, "interrupted_outcome_unknown")
        return "unknown"
    store.conn.execute(
        text("""UPDATE external_deliveries
                SET status='ready', error_code='interrupted_before_send', http_status=NULL,
                    retry_after=NULL, next_attempt_at=NULL, attempt_token=NULL,
                    lease_until=NULL, completed_at=NULL, updated_at=clock_timestamp()
                WHERE workspace_id=:space AND delivery_id=:id"""),
        params,
    )
    _event(store, delivery["delivery_id"], "ready", None, "interrupted_before_send")
    return "ready"


def _claim(workspace: UUID, delivery_id: UUID, settings: Config) -> Document:
    with database().begin() as conn:
        store = Store(conn, workspace)
        probe = _row(store, delivery_id)
        pin = approvals.lock_item(store, probe["run_id"], probe["node_id"])
        connection = telegram.connection_row(store, lock=True)
        delivery = _row(store, delivery_id, lock=True)
        if delivery["status"] in {"delivered", "permanent", "unknown", "cancelled"}:
            return {"action": "stop", "record": _record(store, delivery_id)}
        if delivery["status"] == "sending":
            if delivery["lease_live"]:
                raise StorageError(409, "delivery_in_progress", "Delivery is already in progress")
            outcome = _recover_row(store, delivery)
            if outcome == "unknown":
                return {"action": "stop", "record": _record(store, delivery_id)}
            delivery = _row(store, delivery_id, lock=True)
        if delivery["status"] == "retryable" and delivery["retry_waiting"]:
            raise StorageError(409, "retry_not_due", "Telegram asked to wait before retrying")
        if delivery["status"] not in {"ready", "retryable"}:
            return {"action": "stop", "record": _record(store, delivery_id)}
        approval = _approval(store, delivery["approval_id"], lock=True)
        reason = _authorization_error(store, pin, approval, delivery, settings, connection)
        if reason is not None:
            store.conn.execute(
                text("""UPDATE external_deliveries
                        SET status='cancelled', error_code=:reason, next_attempt_at=NULL,
                            attempt_token=NULL, lease_until=NULL,
                            completed_at=clock_timestamp(), updated_at=clock_timestamp()
                        WHERE workspace_id=:space AND delivery_id=:id"""),
                {"space": workspace, "id": delivery_id, "reason": reason},
            )
            store.conn.execute(
                text("""UPDATE external_delivery_parts SET status='cancelled',
                           updated_at=clock_timestamp()
                        WHERE workspace_id=:space AND delivery_id=:id AND status='pending'"""),
                {"space": workspace, "id": delivery_id},
            )
            store.conn.execute(
                text("""UPDATE approvals SET status='expired'
                        WHERE workspace_id=:space AND id=:id
                          AND status IN ('pending','approved')"""),
                {"space": workspace, "id": delivery["approval_id"]},
            )
            _event(store, delivery_id, "cancelled", None, reason)
            return {"action": "stop", "record": _record(store, delivery_id)}
        part = (
            store.conn.execute(
                text("""SELECT part_index, text FROM external_delivery_parts
                        WHERE workspace_id=:space AND delivery_id=:id AND status='pending'
                        ORDER BY part_index LIMIT 1 FOR UPDATE"""),
                {"space": workspace, "id": delivery_id},
            )
            .mappings()
            .one_or_none()
        )
        if part is None:
            store.conn.execute(
                text("""UPDATE external_deliveries
                        SET status='delivered', error_code=NULL, http_status=200,
                            retry_after=NULL, next_attempt_at=NULL, attempt_token=NULL,
                            lease_until=NULL, completed_at=clock_timestamp(),
                            updated_at=clock_timestamp()
                        WHERE workspace_id=:space AND delivery_id=:id"""),
                {"space": workspace, "id": delivery_id},
            )
            _event(store, delivery_id, "delivered")
            return {"action": "stop", "record": _record(store, delivery_id)}
        token = uuid4()
        store.conn.execute(
            text("""UPDATE external_deliveries
                    SET status='sending', error_code=NULL, http_status=NULL, retry_after=NULL,
                        next_attempt_at=NULL, attempts=attempts+1, attempt_token=:token,
                        attempt_started_at=clock_timestamp(),
                        lease_until=clock_timestamp()+interval '60 seconds',
                        updated_at=clock_timestamp()
                    WHERE workspace_id=:space AND delivery_id=:id"""),
            {"space": workspace, "id": delivery_id, "token": token},
        )
        store.conn.execute(
            text("""UPDATE external_delivery_parts
                    SET status='sending', attempts=attempts+1, error_code=NULL, http_status=NULL,
                        updated_at=clock_timestamp()
                    WHERE workspace_id=:space AND delivery_id=:id AND part_index=:part"""),
            {"space": workspace, "id": delivery_id, "part": part["part_index"]},
        )
        _event(store, delivery_id, "sending", part["part_index"])
        return {
            "action": "send",
            "token": token,
            "part_index": part["part_index"],
            "text": part["text"],
            "destination": delivery["destination_chat_id"],
        }


def _finish(
    workspace: UUID,
    delivery_id: UUID,
    token: UUID,
    part_index: int,
    result: SendResult,
    settings: Config,
) -> Document:
    with database().begin() as conn:
        store = Store(conn, workspace)
        telegram.connection_row(store, lock=True)
        params = {"space": workspace, "id": delivery_id, "token": token}
        delivery = (
            store.conn.execute(
                text("""SELECT * FROM external_deliveries
                        WHERE workspace_id=:space AND delivery_id=:id
                        AND attempt_token=:token AND status='sending' FOR UPDATE"""),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if delivery is None:
            return {"action": "stop", "record": _record(store, delivery_id)}
        part = {"space": workspace, "id": delivery_id, "part": part_index}
        store.conn.execute(
            text("""UPDATE external_delivery_parts
                    SET status=:status, error_code=:error, http_status=:http,
                        provider_message_id=COALESCE(:message, provider_message_id),
                        sent_at=CASE WHEN :status='delivered' THEN clock_timestamp()
                                     ELSE sent_at END,
                        updated_at=clock_timestamp()
                    WHERE workspace_id=:space AND delivery_id=:id AND part_index=:part"""),
            {
                **part,
                "status": "pending" if result.status == "retryable" else result.status,
                "error": result.error_code,
                "http": result.http_status,
                "message": result.message_id,
            },
        )
        if result.status == "delivered":
            remaining = store.conn.scalar(
                text("""SELECT count(*) FROM external_delivery_parts
                        WHERE workspace_id=:space AND delivery_id=:id AND status='pending'"""),
                {"space": workspace, "id": delivery_id},
            )
            if remaining:
                store.conn.execute(
                    text("""UPDATE external_deliveries
                            SET status='ready', error_code=NULL, http_status=200,
                                retry_after=NULL, next_attempt_at=NULL, attempt_token=NULL,
                                lease_until=NULL, updated_at=clock_timestamp()
                            WHERE workspace_id=:space AND delivery_id=:id"""),
                    {"space": workspace, "id": delivery_id},
                )
                _event(store, delivery_id, "delivered", part_index)
                store.conn.execute(
                    text("""UPDATE integration_connections
                            SET last_error_code=NULL, last_error_at=NULL,
                                updated_at=clock_timestamp()
                            WHERE workspace_id=:space AND provider='telegram'"""),
                    {"space": workspace},
                )
                return {"action": "next", "record": _record(store, delivery_id)}
            store.conn.execute(
                text("""UPDATE external_deliveries
                        SET status='delivered', error_code=NULL, http_status=200,
                            retry_after=NULL, next_attempt_at=NULL, attempt_token=NULL,
                            lease_until=NULL, completed_at=clock_timestamp(),
                            updated_at=clock_timestamp()
                        WHERE workspace_id=:space AND delivery_id=:id"""),
                {"space": workspace, "id": delivery_id},
            )
            _event(store, delivery_id, "delivered", part_index)
            store.conn.execute(
                text("""UPDATE integration_connections
                        SET last_error_code=NULL, last_error_at=NULL,
                            updated_at=clock_timestamp()
                        WHERE workspace_id=:space AND provider='telegram'"""),
                {"space": workspace},
            )
            return {"action": "stop", "record": _record(store, delivery_id)}
        if result.status == "retryable":
            store.conn.execute(
                text("""UPDATE external_deliveries
                        SET status='retryable', error_code=:error, http_status=:http,
                            retry_after=CAST(:retry AS integer),
                            next_attempt_at=CASE WHEN CAST(:retry AS integer) IS NULL
                                THEN clock_timestamp()
                                ELSE clock_timestamp() + make_interval(
                                    secs=>CAST(CAST(:retry AS integer) AS double precision)) END,
                            attempt_token=NULL, lease_until=NULL, completed_at=NULL,
                            updated_at=clock_timestamp()
                        WHERE workspace_id=:space AND delivery_id=:id"""),
                {
                    "space": workspace,
                    "id": delivery_id,
                    "error": result.error_code,
                    "http": result.http_status,
                    "retry": result.retry_after,
                },
            )
            _event(store, delivery_id, "retryable", part_index, result.error_code)
            store.conn.execute(
                text("""UPDATE integration_connections
                        SET last_error_code=:error, last_error_at=clock_timestamp(),
                            updated_at=clock_timestamp()
                        WHERE workspace_id=:space AND provider='telegram'"""),
                {"space": workspace, "error": result.error_code},
            )
            return {"action": "stop", "record": _record(store, delivery_id)}
        if result.status == "permanent":
            store.conn.execute(
                text("""UPDATE external_delivery_parts SET status='cancelled',
                           error_code='not_sent_after_failure', updated_at=clock_timestamp()
                        WHERE workspace_id=:space AND delivery_id=:id AND status='pending'"""),
                {"space": workspace, "id": delivery_id},
            )
            store.conn.execute(
                text("""UPDATE external_deliveries
                        SET status='permanent', error_code=:error, http_status=:http,
                            retry_after=NULL, next_attempt_at=NULL, attempt_token=NULL,
                            lease_until=NULL, completed_at=clock_timestamp(),
                            updated_at=clock_timestamp()
                        WHERE workspace_id=:space AND delivery_id=:id"""),
                {
                    "space": workspace,
                    "id": delivery_id,
                    "error": result.error_code,
                    "http": result.http_status,
                },
            )
            _event(store, delivery_id, "permanent", part_index, result.error_code)
            store.conn.execute(
                text("""UPDATE integration_connections
                        SET last_error_code=:error, last_error_at=clock_timestamp(),
                            updated_at=clock_timestamp()
                        WHERE workspace_id=:space AND provider='telegram'"""),
                {"space": workspace, "error": result.error_code},
            )
            return {"action": "stop", "record": _record(store, delivery_id)}
        store.conn.execute(
            text("""UPDATE external_deliveries
                    SET status='unknown', error_code=:error, http_status=:http,
                        retry_after=NULL, next_attempt_at=NULL, attempt_token=NULL,
                        lease_until=NULL, completed_at=NULL, updated_at=clock_timestamp()
                    WHERE workspace_id=:space AND delivery_id=:id"""),
            {
                "space": workspace,
                "id": delivery_id,
                "error": result.error_code,
                "http": result.http_status,
            },
        )
        _event(store, delivery_id, "unknown", part_index, result.error_code)
        store.conn.execute(
            text("""UPDATE integration_connections
                    SET last_error_code=:error, last_error_at=clock_timestamp(),
                        updated_at=clock_timestamp()
                    WHERE workspace_id=:space AND provider='telegram'"""),
            {"space": workspace, "error": result.error_code},
        )
        return {"action": "stop", "record": _record(store, delivery_id)}


def attempt(workspace: UUID, delivery_id: UUID, body: Command) -> Document:
    settings = telegram.config()
    outcome = _claim(workspace, delivery_id, settings)
    if outcome["action"] == "stop":
        return cast(Document, outcome["record"])
    client = telegram.transport(settings)
    try:
        while outcome["action"] == "send":
            result = client.send_message(outcome["destination"], outcome["text"])
            finished = _finish(
                workspace, delivery_id, outcome["token"], outcome["part_index"], result, settings
            )
            if finished["action"] == "stop":
                return cast(Document, finished["record"])
            outcome = _claim(workspace, delivery_id, settings)
        return cast(Document, outcome["record"])
    finally:
        client.close()


def recover_stale(workspace: UUID = DEMO_SPACE) -> int:
    with database().begin() as conn:
        store = Store(conn, workspace)
        rows = (
            store.conn.execute(
                text("""SELECT d.delivery_id FROM external_deliveries d
                        WHERE d.workspace_id=:space AND d.status='sending'
                          AND d.lease_until <= clock_timestamp()
                        ORDER BY d.updated_at, d.delivery_id
                        LIMIT 30 FOR UPDATE SKIP LOCKED"""),
                {"space": workspace},
            )
            .mappings()
            .all()
        )
        for row in rows:
            _recover_row(store, dict(row))
        return len(rows)


def recover_deliveries() -> None:
    try:
        with database().connect() as conn:
            if not conn.scalar(text("SELECT to_regclass('external_deliveries')")):
                return
        recover_stale(DEMO_SPACE)
    except Exception:
        pass


def reconcile(store: Store, delivery_id: UUID, body: Reconcile) -> Document:
    delivery = _row(store, delivery_id, lock=True)
    if delivery["status"] == "sending":
        if delivery["lease_live"]:
            raise StorageError(409, "delivery_in_progress", "Delivery is still in progress")
        _recover_row(store, delivery)
        delivery = _row(store, delivery_id, lock=True)
    if delivery["status"] != "unknown":
        raise StorageError(409, "not_unknown", "Only an unknown delivery can be reconciled")
    unknown = store.conn.scalars(
        text("""SELECT part_index FROM external_delivery_parts
                WHERE workspace_id=:space AND delivery_id=:id AND status='unknown'
                ORDER BY part_index FOR UPDATE"""),
        {"space": store.workspace, "id": delivery_id},
    ).all()
    if not unknown:
        raise StorageError(409, "not_unknown", "Only an unknown delivery can be reconciled")
    for part in unknown:
        if body.outcome == "delivered":
            store.conn.execute(
                text("""UPDATE external_delivery_parts
                        SET status='delivered', error_code=NULL, http_status=NULL,
                            provider_message_id=:message, sent_at=clock_timestamp(),
                            updated_at=clock_timestamp()
                        WHERE workspace_id=:space AND delivery_id=:id AND part_index=:part"""),
                {
                    "space": store.workspace,
                    "id": delivery_id,
                    "part": part,
                    "message": body.provider_message_id,
                },
            )
            _event(store, delivery_id, "reconciled_delivered", part)
        else:
            store.conn.execute(
                text("""UPDATE external_delivery_parts
                        SET status='pending', error_code=NULL, http_status=NULL,
                            updated_at=clock_timestamp()
                        WHERE workspace_id=:space AND delivery_id=:id AND part_index=:part"""),
                {"space": store.workspace, "id": delivery_id, "part": part},
            )
            _event(store, delivery_id, "reconciled_not_delivered", part)
    pending = store.conn.scalar(
        text("""SELECT count(*) FROM external_delivery_parts
                WHERE workspace_id=:space AND delivery_id=:id AND status='pending'"""),
        {"space": store.workspace, "id": delivery_id},
    )
    final = "ready" if pending else "delivered"
    store.conn.execute(
        text("""UPDATE external_deliveries
                SET status=:final, error_code=NULL, http_status=NULL, retry_after=NULL,
                    next_attempt_at=NULL, attempt_token=NULL, lease_until=NULL,
                    completed_at=CASE WHEN :final='delivered' THEN clock_timestamp()
                                      ELSE NULL END,
                    reconciled_at=clock_timestamp(), updated_at=clock_timestamp()
                WHERE workspace_id=:space AND delivery_id=:id"""),
        {"space": store.workspace, "id": delivery_id, "final": final},
    )
    return _record(store, delivery_id)
