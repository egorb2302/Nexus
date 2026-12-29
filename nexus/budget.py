import os
import re
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import Connection, text

from .database import StorageError
from .revisions import Document, ModelOptions, StartRun

PROMPT_REVISION = "nexus-prompt-2"
SCHEMA_REVISION = "nexus-output-2"


class Limit(Exception):
    pass


def profiles() -> dict[str, Document]:
    name = os.getenv("NEXUS_OLLAMA_MODEL", "")
    tariff = os.getenv("NEXUS_CALL_MICROS", "")
    configured = bool(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,95}", name))
    configured &= "cloud" not in name.lower() and ".." not in name
    priced = bool(re.fullmatch(r"[0-9]{1,9}", tariff))
    return {
        "demo": {
            "provider": "recorded",
            "model_id": "recorded-titles-v1",
            "simulated": True,
            "enabled": True,
            "cost_per_call_micros": 0,
        },
        "live": {
            "provider": "ollama",
            "model_id": name if configured else None,
            "simulated": False,
            "enabled": configured and (not tariff or priced),
            "cost_per_call_micros": int(tariff) if priced else None,
        },
    }


def policy(body: StartRun) -> Document:
    options = body.model or ModelOptions()
    profile = profiles()[options.profile]
    if not profile["enabled"]:
        raise StorageError(409, "model_disabled", "Configure a local model on the server")
    if options.profile == "live" and (
        body.dispatch != "background" or options.scenario != "normal"
    ):
        raise StorageError(422, "live_requires_worker", "Use background mode without simulation")
    price = profile["cost_per_call_micros"]
    if options.max_cost_micros is not None:
        if price is None:
            raise StorageError(422, "price_unknown", "A capped run requires a known price")
        if price > options.max_cost_micros:
            raise StorageError(422, "cost_limit", "The first call exceeds the cost limit")
    return {
        **options.model_dump(),
        **profile,
        "prompt_revision": PROMPT_REVISION,
        "schema_revision": SCHEMA_REVISION,
        "max_tool_calls": 10,
        "timeout_seconds": 60,
        "cost_upper_bound_micros": None
        if price is None
        else min(
            price * options.max_calls,
            options.max_cost_micros
            if options.max_cost_micros is not None
            else price * options.max_calls,
        ),
    }


@dataclass(frozen=True)
class Charge:
    call_id: UUID
    number: int
    timeout: float


def reserve_call(
    conn: Connection,
    workspace: UUID,
    run: UUID,
    node: str,
    fingerprint: str,
    purpose: str,
    token: UUID | None,
) -> Charge:
    params = {"space": workspace, "run": run, "node": node, "token": token}
    state = (
        conn.execute(
            text("""SELECT r.status, r.dispatch, i.snapshot->'model' AS policy, i.created_at
                FROM runs r JOIN run_inputs i USING (workspace_id,run_id)
                WHERE workspace_id=:space AND run_id=:run FOR UPDATE OF r"""),
            params,
        )
        .mappings()
        .one_or_none()
    )
    if not state or state["status"] != "running" or not state["policy"]:
        raise Limit("run_inactive")
    settings = state["policy"]
    timeout = float(settings["timeout_seconds"])
    if state["dispatch"] == "background":
        from .sources import Sources
        from .storage import Store

        remaining = conn.scalar(
            text("""SELECT extract(epoch FROM deadline_at-clock_timestamp()) FROM attempts
                    WHERE workspace_id=:space AND run_id=:run AND token=:token
                      AND node_id=:node AND input_digest=:digest AND status='active'
                      AND lease_until > clock_timestamp()"""),
            {**params, "digest": fingerprint},
        )
        if not remaining or not Sources(Store(conn, workspace)).can_read(run):
            raise Limit("attempt_inactive")
        timeout = min(timeout, float(remaining)) - 3
        if timeout <= 0:
            raise Limit("model_timeout")
    stats = (
        conn.execute(
            text("""SELECT count(*) AS total,
                   count(*) FILTER (WHERE node_id=:node) AS step,
                   count(*) FILTER (WHERE node_id=:node AND purpose='repair') AS repairs,
                   coalesce(sum(cost_estimate_micros),0) AS spent,
                   extract(epoch FROM clock_timestamp() - CAST(:start AS timestamptz)) AS elapsed
                FROM model_calls WHERE workspace_id=:space AND run_id=:run"""),
            {**params, "start": state["created_at"]},
        )
        .mappings()
        .one()
    )
    timeout = min(timeout, settings["max_elapsed_seconds"] - float(stats["elapsed"]))
    if timeout <= 0:
        raise Limit("time_limit")
    if stats["total"] >= settings["max_calls"]:
        raise Limit("model_call_limit")
    if stats["step"] >= settings["max_step_calls"]:
        raise Limit("step_call_limit")
    if purpose == "repair" and stats["repairs"]:
        raise Limit("repair_limit")
    price, cap = settings["cost_per_call_micros"], settings["max_cost_micros"]
    if cap is not None and (price is None or stats["spent"] + price > cap):
        raise Limit("cost_limit")
    charge = Charge(uuid4(), stats["step"] + 1, timeout)
    conn.execute(
        text("""INSERT INTO model_calls(
                    workspace_id,run_id,call_id,sequence,node_id,input_digest,purpose,provider,
                    model_id,prompt_revision,schema_revision,simulated,cost_estimate_micros)
                VALUES (:space,:run,:id,:sequence,:node,:digest,:purpose,:provider,:model_id,
                        :prompt_revision,:schema_revision,:simulated,:price)"""),
        {
            **params,
            **settings,
            "id": charge.call_id,
            "sequence": stats["total"] + 1,
            "digest": fingerprint,
            "purpose": purpose,
            "price": price,
        },
    )
    return charge


def settle(
    conn: Connection,
    workspace: UUID,
    charge: Charge,
    outcome: str,
    latency_ms: int,
    inputs: int | None,
    outputs: int | None,
) -> None:
    conn.execute(
        text("""UPDATE model_calls SET outcome=:outcome, latency_ms=:latency,
                       input_tokens=:inputs,output_tokens=:outputs
                WHERE workspace_id=:space AND call_id=:id AND outcome='unconfirmed'"""),
        {
            "space": workspace,
            "id": charge.call_id,
            "outcome": outcome,
            "latency": latency_ms,
            "inputs": inputs,
            "outputs": outputs,
        },
    )


def calls(conn: Connection, workspace: UUID, run: UUID) -> list[Document]:
    rows = conn.execute(
        text("""SELECT call_id, sequence, node_id, input_digest, purpose, provider, model_id,
                       prompt_revision, schema_revision, simulated, latency_ms,
                       input_tokens, output_tokens, cost_estimate_micros, outcome, started_at
                FROM model_calls WHERE workspace_id=:space AND run_id=:run ORDER BY sequence"""),
        {"space": workspace, "run": run},
    )
    return [dict(row) for row in rows.mappings()]


def totals(records: list[Document]) -> Document:
    def total(field: str) -> int | None:
        if any(row[field] is None for row in records):
            return None
        return sum(int(row[field]) for row in records)

    inputs, outputs = total("input_tokens"), total("output_tokens")
    return {
        "model_calls": len(records),
        "provider_calls": sum(not r["simulated"] for r in records),
        "tool_calls": 0,
        "input_tokens": inputs,
        "output_tokens": outputs,
        "tokens": None if inputs is None or outputs is None else inputs + outputs,
        "cost_estimate_micros": total("cost_estimate_micros"),
    }
