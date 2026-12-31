import re
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import text

from .database import StorageError
from .revisions import Command, Document, digest
from .sources import Sources
from .storage import Store


class Proposal(Command):
    recipient: str = Field(min_length=1, max_length=160, pattern=r"^[^\x00-\x1f\x7f]+$")
    text: str = Field(
        min_length=1, max_length=16000, pattern=r"^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+$"
    )
    previous_id: UUID | None = Field(default=None, strict=False)

    @model_validator(mode="after")
    def check_content(self) -> Proposal:
        if self.recipient != self.recipient.strip() or not self.text.strip():
            raise ValueError("Invalid recipient or text")
        return self


class Confirmation(Command):
    payload_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


class Decision(Confirmation):
    decision: Literal["approve", "return", "reject"]


class Approval(BaseModel):
    id: UUID
    run_id: UUID
    node_id: str
    version_id: UUID
    revision: int
    previous_id: UUID | None
    recipient: str
    text: str
    status: Literal[
        "pending", "approved", "returned", "rejected", "expired", "superseded", "simulated"
    ]
    initiator: Literal["owner"]
    payload_hash: str
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None
    simulated_at: datetime | None
    changed_fields: list[Literal["recipient", "text"]]


def stale() -> StorageError:
    return StorageError(409, "stale_approval", "This approval cannot be used. Reload the brief")


def _lock(store: Store, run: UUID, node: str) -> Document:
    params = {"space": store.workspace, "run": run, "node": node}
    store.conn.execute(
        text("""SELECT s.id FROM run_sources r JOIN sources s
                ON r.workspace_id=s.workspace_id AND r.source_id=s.id
                WHERE r.workspace_id=:space AND r.run_id=:run ORDER BY s.id FOR SHARE OF s"""),
        params,
    )
    pin = store.one(
        """SELECT r.workflow_version_id AS version, i.item_id
           FROM local_inbox i JOIN run_inputs r USING (workspace_id,run_id)
           WHERE i.workspace_id=:space AND i.run_id=:run AND i.node_id=:node
           AND r.mode='local' FOR UPDATE OF i""",
        **params,
    )
    grant = store.conn.scalar(
        text("SELECT grant_id FROM simulation_grants WHERE workspace_id=:space FOR SHARE"),
        params,
    )
    if not grant:
        raise StorageError(403, "simulation_disabled", "Owner permission is required")
    Sources(store).authorize_run(run)
    store.conn.execute(
        text("""UPDATE approvals SET status='expired'
                WHERE workspace_id=:space AND run_id=:run AND node_id=:node
                AND status IN ('pending','approved')
                AND (expires_at <= clock_timestamp() OR grant_id <> :grant)"""),
        {**params, "grant": grant},
    )
    return {**params, **pin, "grant": grant}


def _hash(pin: Document, approval: UUID, recipient: str, message: str) -> str:
    return digest(
        {
            **{key: str(value) for key, value in pin.items()},
            "actor": "owner",
            "action": "simulate",
            "approval": str(approval),
            "recipient": recipient,
            "text": message,
        }
    )


_RECORD = """
    SELECT a.id, a.run_id, a.node_id, a.version_id, a.revision, a.previous_id,
           a.recipient, a.message AS text, a.status, 'owner' AS initiator,
           a.payload_hash, a.created_at, a.expires_at, a.decided_at, a.simulated_at,
           array_remove(ARRAY[
              CASE WHEN p.recipient IS DISTINCT FROM a.recipient THEN 'recipient' END,
              CASE WHEN p.message IS DISTINCT FROM a.message THEN 'text' END
           ], NULL) AS changed_fields
    FROM approvals a LEFT JOIN approvals p
        ON p.workspace_id=a.workspace_id AND p.id=a.previous_id
    WHERE a.workspace_id=:space AND a.run_id=:run AND a.node_id=:node
"""


def history(store: Store, run: UUID, node: str) -> list[Document]:
    pin = _lock(store, run, node)
    rows = store.conn.execute(text(_RECORD + " ORDER BY a.revision DESC"), pin)
    return [dict(row) for row in rows.mappings()]


def create(store: Store, run: UUID, node: str, body: Proposal) -> Document:
    pin = _lock(store, run, node)

    def insert() -> Document:
        graph = store.version(pin["version"])["graph"]
        reports = {n["id"] for n in graph["nodes"] if n["type"] == "standup"}
        if any(
            edge["to"] == f"{node}.item" and edge["from"].split(".")[0] in reports
            for edge in graph["edges"]
        ) and not re.fullmatch(r"[\w.+-]+(?:@[\w.-]+)?", body.recipient):
            raise StorageError(422, "single_team", "Use one team alias or address")
        latest = (
            store.conn.execute(
                text("""SELECT id, revision, status FROM approvals
                    WHERE workspace_id=:space AND run_id=:run AND node_id=:node
                    ORDER BY revision DESC LIMIT 1"""),
                pin,
            )
            .mappings()
            .first()
        )
        if (latest["id"] if latest else None) != body.previous_id:
            raise stale()
        if latest:
            if latest["status"] in {"simulated", "rejected"}:
                raise stale()
            if latest["status"] in {"pending", "approved", "returned"}:
                store.conn.execute(
                    text("""UPDATE approvals SET status='superseded'
                            WHERE workspace_id=:space AND id=:id"""),
                    {**pin, "id": body.previous_id},
                )
        approval = uuid4()
        return store.one(
            """INSERT INTO approvals(workspace_id,id,run_id,node_id,version_id,grant_id,
                                     revision,previous_id,recipient,message,payload_hash)
               VALUES (:space,:id,:run,:node,:version,:grant,:revision,:previous,
                       :recipient,:message,:digest) RETURNING id""",
            **pin,
            id=approval,
            previous=body.previous_id,
            revision=latest["revision"] + 1 if latest else 1,
            recipient=body.recipient,
            message=body.text,
            digest=_hash(pin, approval, body.recipient, body.text),
        )

    receipt = store.once(f"proposal:{run}:{node}", body, insert)
    return store.one(_RECORD + " AND a.id=:id", **pin, id=UUID(receipt["id"]))


def _transition(store: Store, approval: UUID, body: Confirmation, target: str) -> Document:
    ref = store.one(
        "SELECT run_id,node_id FROM approvals WHERE workspace_id=:space AND id=:id",
        id=approval,
    )
    pin = _lock(store, ref["run_id"], ref["node_id"])
    row = store.one(_RECORD + " AND a.id=:id", **pin, id=approval)
    simulated = target == "simulated"
    operation = "simulate" if simulated else "decision"

    def apply() -> Document:
        if body.payload_hash != row["payload_hash"] or body.payload_hash != _hash(
            pin, approval, row["recipient"], row["text"]
        ):
            raise stale()
        if simulated:
            Sources(store).authorize_run(ref["run_id"])
        changed = store.conn.scalar(
            text("""UPDATE approvals SET status=:target,
                        decided_at=CASE WHEN :sim THEN decided_at ELSE clock_timestamp() END,
                        simulated_at=CASE WHEN :sim THEN clock_timestamp() END
                    WHERE workspace_id=:space AND id=:id AND status=:expected
                    AND grant_id=:grant AND version_id=:version
                    AND expires_at > clock_timestamp() RETURNING id"""),
            {
                **pin,
                "id": approval,
                "target": target,
                "sim": simulated,
                "expected": "approved" if simulated else "pending",
            },
        )
        if not changed:
            raise stale()
        return {"id": approval}

    store.once(f"{operation}:{approval}", body, apply)
    return store.one(_RECORD + " AND a.id=:id", **pin, id=approval)


def decide(store: Store, approval: UUID, body: Decision) -> Document:
    status = {"approve": "approved", "reject": "rejected", "return": "returned"}
    return _transition(store, approval, body, status[body.decision])


def simulate(store: Store, approval: UUID, body: Confirmation) -> Document:
    return _transition(store, approval, body, "simulated")
