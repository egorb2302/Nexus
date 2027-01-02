import asyncio
import hmac
import re
from collections.abc import AsyncGenerator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import TypeAdapter
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from starlette.exceptions import HTTPException

from . import agents, approvals, career, deliveries, knowledge, telegram, templates
from . import inbox as local_inbox
from .budget import calls, profiles, totals
from .contracts import MAX_NODES, Contract, Graph, Identifier
from .database import DEMO_SPACE, StorageError, check_database, database, unavailable
from .execution import ACTIVE, Execution
from .local_files import SourceFault, allowed, kind
from .models import FIELDS
from .registry import Catalog, catalog
from .responses import (
    AttemptRecord,
    BriefListing,
    Comparison,
    DailyBrief,
    Draft,
    EventRecord,
    InboxRecord,
    Progress,
    Publication,
    Run,
    RunReceipt,
    SourceInfo,
    StepRecord,
    Version,
    Workflow,
)
from .revisions import (
    Command,
    ConnectSource,
    CreateWorkflow,
    DemoRef,
    Document,
    Publish,
    SampleDay,
    SaveDraft,
    StartRun,
)
from .schedules import CreateSchedule, EditSchedule, Occurrence, Planner, Schedule, visible
from .sources import Sources
from .storage import Store
from .validation import InvalidGraph, validate_graph


class Problem(Contract):
    code: str
    message: str
    retryable: bool
    request_id: str
    node_id: str | None = None
    edge_index: int | None = None
    path: str | None = None


class Validated(Contract):
    valid: bool
    order: list[str]


class ValidatedDraft(Validated):
    revision: int


async def recover_previews(interval: float = 10) -> None:
    while True:
        try:
            await asyncio.to_thread(resume_previews)
            await asyncio.to_thread(recover_agents)
            await asyncio.to_thread(deliveries.recover_deliveries)
        except OperationalError, StorageError, PoolTimeout:
            pass
        await asyncio.sleep(interval)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    recovery = asyncio.create_task(recover_previews())
    settings = telegram.config()
    polling = (
        asyncio.create_task(telegram.polling_forever())
        if settings.polling_enabled and settings.token_valid
        else None
    )
    try:
        yield
    finally:
        recovery.cancel()
        tasks = [recovery]
        if polling is not None:
            polling.cancel()
            tasks.append(polling)
        await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(
    lifespan=lifespan,
    title="Nexus",
    version="0.1.0",
    docs_url=None,
    redoc_url=None,
    openapi_url="/api/v1/openapi.json",
    responses={500: {"model": Problem, "description": "Internal server error"}},
)
catalog_data = catalog()
identifier = TypeAdapter(Identifier)


def problem(status: int, error: InvalidGraph) -> JSONResponse:
    payload = Problem(
        code=error.code,
        message=str(error),
        retryable=status >= 500,
        request_id=uuid4().hex,
        node_id=error.node_id,
        edge_index=error.edge_index,
        path=error.path,
    )
    return JSONResponse(payload.model_dump(exclude_none=True), status_code=status)


@app.exception_handler(InvalidGraph)
async def graph_error(request: Request, error: InvalidGraph) -> JSONResponse:
    return problem(422, error)


@app.exception_handler(StorageError)
async def storage_error(request: Request, error: StorageError) -> JSONResponse:
    return problem(error.status, InvalidGraph(error.code, str(error)))


@app.exception_handler(SourceFault)
async def source_error(request: Request, error: SourceFault) -> JSONResponse:
    return problem(422, InvalidGraph(str(error), "Cannot use the selected source"))


@app.exception_handler(RequestValidationError)
async def body_error(request: Request, error: RequestValidationError) -> JSONResponse:
    first = error.errors()[0]
    if first["type"] == "json_invalid":
        return problem(422, InvalidGraph("invalid_graph", "Malformed JSON", path="body"))
    loc = first["loc"][1:]
    allowed = {
        "schemaVersion",
        "nodes",
        "edges",
        "from",
        "to",
        "id",
        "type",
        "version",
        "config",
        "name",
        "graph",
        "layout",
        "x",
        "y",
        "expected_revision",
        "idempotency_key",
        "input_refs",
        "mode",
        "day",
        "dataset",
        "workflow_id",
        "version_id",
        "other_id",
        "run_id",
        "recipient",
        "text",
        "decision",
        "previous_id",
        "payload_hash",
        "template",
        "bindings",
        "slots",
        "provider",
        "destination",
        "outcome",
        "provider_message_id",
    }
    path = ".".join(str(key) for key in loc if isinstance(key, int) or key in allowed)
    data = error.body
    if loc and loc[0] == "graph" and isinstance(data, dict):
        data = data.get("graph")
        loc = loc[1:]
    edge = loc[1] if len(loc) > 1 and loc[0] == "edges" and isinstance(loc[1], int) else None
    node_id = None
    if len(loc) > 1 and loc[0] == "nodes" and isinstance(loc[1], int):
        try:
            node_id = identifier.validate_python(data["nodes"][loc[1]]["id"], strict=True)
        except KeyError, IndexError, TypeError, ValueError:
            pass
    message = {
        "missing": "Required field is missing",
        "extra_forbidden": "Unexpected field",
        "too_long": "Workflow exceeds the size limit",
        "string_pattern_mismatch": "Invalid identifier or port address",
    }.get(first["type"], "Value does not match the request schema")
    return problem(
        422,
        InvalidGraph(
            "invalid_graph"
            if request.url.path.endswith("/workflows/validate")
            else "invalid_request",
            message,
            node_id=node_id,
            edge_index=edge,
            path=path or "body",
        ),
    )


@app.exception_handler(HTTPException)
async def http_error(request: Request, error: HTTPException) -> JSONResponse:
    if error.status_code == 400:
        return problem(400, InvalidGraph("invalid_body", "Cannot decode JSON body", path="body"))
    response = problem(error.status_code, InvalidGraph("http_error", "Request not supported"))
    if error.headers:
        response.headers.update(error.headers)
    return response


@app.exception_handler(Exception)
async def internal_error(request: Request, error: Exception) -> JSONResponse:
    return problem(500, InvalidGraph("internal_error", "Unexpected server error"))


@app.get("/api/v1/health/live")
def live() -> dict[str, bool]:
    return {"live": True}


@app.get("/api/v1/health/ready", responses={503: {"model": Problem}})
def ready() -> dict[str, bool]:
    check_database()
    return {"ready": bool(catalog_data.nodes)}


@app.get("/api/v1/node-types")
def node_types() -> Catalog:
    return catalog_data


@app.post(
    "/api/v1/workflows/validate",
    responses={
        400: {"model": Problem, "description": "Unreadable JSON body"},
        422: {"model": Problem, "description": "Invalid JSON syntax or workflow"},
    },
)
def validate(graph: Graph) -> Validated:
    return Validated(valid=True, order=validate_graph(graph))


def require_local(request: Request) -> None:
    host = request.headers.get("host", "").lower()
    origin = request.headers.get("origin")
    if not re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?", host) or (
        origin is not None and origin != f"http://{host}"
    ):
        raise StorageError(403, "local_only", "Use the local Nexus API origin")


def transaction(request: Request) -> Iterator[Store]:
    require_local(request)
    try:
        with database().begin() as connection:
            yield Store(connection)
    except OperationalError:
        raise unavailable() from None


Storage = Annotated[Store, Depends(transaction, scope="function")]
router = APIRouter(
    prefix="/api/v1",
    responses={code: {"model": Problem} for code in (400, 403, 404, 409, 422, 503)},
)


@router.get("/model-profiles")
def model_profiles(store: Storage) -> Document:
    return {
        "profiles": profiles(),
        "fields": FIELDS,
        "currency": "USD",
        "default_max_calls": 5,
        "default_max_step_calls": 3,
        "timeout_seconds": 60,
    }


@router.get("/runs/{run_id}/usage")
def model_usage(run_id: UUID, store: Storage) -> Document:
    run = store.run(run_id)
    records = calls(store.conn, store.workspace, run_id)
    return {
        "trace_id": run_id,
        "model": run["snapshot"].get("model"),
        "totals": {**totals(records), "tool_calls": agents.count_tools(store, run_id)},
        "calls": records,
    }


@router.get("/source-options")
def options(store: Storage) -> list[Document]:
    return [{"id": key, "kind": kind(path)} for key, path in sorted(allowed().items())]


@router.get("/sources", response_model=list[SourceInfo])
def sources(store: Storage) -> list[Document]:
    return Sources(store).summaries()


@router.post("/sources", status_code=201, response_model=SourceInfo)
def connect(body: ConnectSource, store: Storage) -> Document:
    receipt = store.once(
        "source",
        body,
        lambda: SourceInfo.model_validate(Sources(store).connect(body)).model_dump(mode="json"),
    )
    return Sources(store).grant(UUID(receipt["id"]))


@router.get("/sources/{source_id}", response_model=SourceInfo)
def source_info(source_id: UUID, store: Storage) -> Document:
    return Sources(store).info(source_id)


@router.get("/sources/{source_id}/items")
def source_items(source_id: UUID, store: Storage) -> list[Document]:
    return Sources(store).items(source_id)


@router.post("/sources/{source_id}/refresh", response_model=SourceInfo)
def refresh(source_id: UUID, body: Command, store: Storage) -> Document:
    store.once(
        f"refresh:{source_id}",
        body,
        lambda: SourceInfo.model_validate(Sources(store).refresh(source_id)).model_dump(
            mode="json"
        ),
    )
    return Sources(store).grant(source_id)


@router.post("/sources/{source_id}/revoke", response_model=SourceInfo)
def revoke(source_id: UUID, body: Command, store: Storage) -> Document:
    return store.once(f"revoke:{source_id}", body, lambda: Sources(store).revoke(source_id))


@router.delete("/sources/{source_id}", response_model=SourceInfo)
def remove_source(source_id: UUID, store: Storage) -> Document:
    return Sources(store).revoke(source_id)


@router.get("/workflows", response_model=list[Workflow])
def list_workflows(store: Storage) -> list[Document]:
    return store.workflows()


@router.post("/workflows", status_code=201, response_model=Draft)
def create_workflow(body: CreateWorkflow, store: Storage) -> Document:
    return store.once("create", body, lambda: store.create(body))


@router.get("/workflows/{workflow_id}/draft", response_model=Draft)
def read_draft(workflow_id: UUID, store: Storage) -> Document:
    return store.draft(workflow_id)


@router.put("/workflows/{workflow_id}/draft", response_model=Draft)
def update_draft(workflow_id: UUID, body: SaveDraft, store: Storage) -> Document:
    return store.once(f"save:{workflow_id}", body, lambda: store.save(workflow_id, body))


@router.post("/workflows/{workflow_id}/validate")
def validate_draft(
    workflow_id: UUID,
    store: Storage,
    expected_revision: Annotated[int | None, Query(ge=1)] = None,
) -> ValidatedDraft:
    draft = store.draft(workflow_id, expected_revision)
    graph = Graph.model_validate(draft["graph"])
    order = validate_graph(graph)
    Sources(store).validate(graph)
    return ValidatedDraft(valid=True, revision=draft["revision"], order=order)


@router.post("/workflows/{workflow_id}/publish", status_code=201, response_model=Publication)
def publish(workflow_id: UUID, body: Publish, store: Storage) -> Document:
    return store.once(
        f"publish:{workflow_id}", body, lambda: store.publish(workflow_id, body, catalog_data)
    )


@router.get("/templates/standup", response_model=templates.Template)
def standup_template(request: Request) -> Document:
    require_local(request)
    graph = Graph.model_validate_json(Path(__file__).with_name("standup.json").read_bytes())
    layout = {node.id: {"x": index * 222, "y": 0} for index, node in enumerate(graph.nodes)}
    return templates.pack(graph, layout)


@router.get("/versions/{version_id}/template", response_model=templates.Template)
def export_template(version_id: UUID, store: Storage) -> Document:
    return templates.export_template(store, version_id)


@router.post("/templates/preview", response_model=templates.Template)
def preview_template(body: templates.PreviewTemplate, request: Request) -> Document:
    require_local(request)
    return templates.preview_template(body)


@router.post("/templates/install", status_code=201, response_model=Draft)
def install_template(body: templates.InstallTemplate, store: Storage) -> Document:
    return templates.install_template(store, body)


@router.get("/workflows/{workflow_id}/versions", response_model=list[Publication])
def history(workflow_id: UUID, store: Storage) -> list[Document]:
    return store.versions(workflow_id)


@router.get("/versions/{version_id}", response_model=Version)
def read_version(version_id: UUID, store: Storage) -> Document:
    return store.version(version_id)


@router.get("/versions/{version_id}/compare/{other_id}", response_model=Comparison)
def compare(version_id: UUID, other_id: UUID, store: Storage) -> Document:
    return store.compare(version_id, other_id)


@router.post("/versions/{version_id}/runs", status_code=202, response_model=RunReceipt)
def start_run(version_id: UUID, body: StartRun, store: Storage) -> Document:
    return store.once(f"start:{version_id}", body, lambda: store.start(version_id, body))


@router.post("/schedules", status_code=201, response_model=Schedule)
def create_schedule(body: CreateSchedule, store: Storage) -> Document:
    return store.once("schedule", body, lambda: Planner(store).create(body))


@router.get("/schedules", response_model=list[Schedule])
def schedules(store: Storage) -> list[Document]:
    return Planner(store).listings()


@router.get("/schedules/{schedule_id}", response_model=Schedule)
def read_schedule(schedule_id: UUID, store: Storage) -> Document:
    return visible(Planner(store).get(schedule_id))


@router.patch("/schedules/{schedule_id}", response_model=Schedule)
def edit_schedule(schedule_id: UUID, body: EditSchedule, store: Storage) -> Document:
    return store.once(
        f"schedule:{schedule_id}", body, lambda: Planner(store).edit(schedule_id, body)
    )


@router.get("/schedules/{schedule_id}/history", response_model=list[Occurrence])
def occurrence_history(
    schedule_id: UUID,
    store: Storage,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=2147483647)] = 0,
) -> list[Document]:
    return Planner(store).history(schedule_id, limit, offset)


@router.get("/workflows/{workflow_id}/runs", response_model=list[Run])
def history_runs(workflow_id: UUID, store: Storage) -> list[Document]:
    store.one("SELECT id FROM workflows WHERE workspace_id=:space AND id=:id", id=workflow_id)
    sources = Sources(store)
    history = []
    with store.conn.scalars(
        text("""SELECT r.run_id FROM run_inputs r JOIN versions v
                ON r.workspace_id=v.workspace_id AND r.workflow_version_id=v.id
                WHERE v.workspace_id=:space AND v.workflow_id=:workflow
                ORDER BY r.created_at DESC, r.run_id DESC"""),
        {"space": store.workspace, "workflow": workflow_id},
        execution_options={"yield_per": 30},
    ) as ids:
        for key in ids:
            if sources.can_read(key):
                history.append(store.run(key))
                if len(history) == 30:
                    break
    return history


def resume_previews() -> None:
    with database().begin() as connection:
        store = Store(connection)
        pending = connection.scalars(
            text("""SELECT r.run_id FROM runs r JOIN run_inputs i USING (workspace_id, run_id)
                    WHERE r.workspace_id=:space AND r.dispatch='manual'
                      AND r.status IN ('queued','running')
                      AND EXISTS (
                          SELECT FROM commands c WHERE c.workspace_id=r.workspace_id
                          AND ((i.mode='dry_run' AND
                                (c.operation LIKE 'preview:%' OR c.operation LIKE 'replay:%'))
                               OR (i.mode='local' AND c.operation LIKE 'sample-inbox:%'))
                          AND c.response->>'run_id'=r.run_id::text
                      ) ORDER BY i.created_at LIMIT 30"""),
            {"space": store.workspace},
        ).all()
    for run_id in pending:
        finish_preview(run_id)


def finish_preview(run_id: UUID) -> None:
    for _ in range(MAX_NODES):
        with database().begin() as connection:
            job = Execution(Store(connection), run_id)
            if job.state(lock=True)["status"] not in ACTIVE:
                return
            if job.advance(catalog_data, timed=True)["status"] != "running":
                return


@router.post("/versions/{version_id}/dry-run", status_code=202, response_model=RunReceipt)
def dry_run(version_id: UUID, body: Command, store: Storage, tasks: BackgroundTasks) -> Document:
    receipt = store.once(f"preview:{version_id}", body, lambda: store.preview(version_id))
    tasks.add_task(finish_preview, UUID(str(receipt["run_id"])))
    return receipt


@router.post("/runs/{run_id}/replay", status_code=202, response_model=RunReceipt)
def replay(run_id: UUID, body: Command, store: Storage, tasks: BackgroundTasks) -> Document:
    receipt = store.once(f"replay:{run_id}", body, lambda: store.replay(run_id))
    tasks.add_task(finish_preview, UUID(str(receipt["run_id"])))
    return receipt


@router.post("/versions/{version_id}/sample-inbox", status_code=202, response_model=RunReceipt)
def sample_inbox(
    version_id: UUID, body: SampleDay, store: Storage, tasks: BackgroundTasks
) -> Document:
    sample = StartRun(
        idempotency_key=body.idempotency_key,
        mode="local",
        input_refs=[DemoRef(dataset="synthetic-2026-W02-v1", day=body.day)],
    )
    receipt = store.once(
        f"sample-inbox:{version_id}", body, lambda: store.start(version_id, sample)
    )
    tasks.add_task(finish_preview, UUID(str(receipt["run_id"])))
    return receipt


@router.get("/runs/{run_id}", response_model=Run)
def read_run(run_id: UUID, store: Storage) -> Document:
    return store.run(run_id)


@router.post("/runs/{run_id}/step", response_model=Progress)
def step_run(run_id: UUID, body: Command, store: Storage) -> Document:
    job = Execution(store, run_id)
    return store.once(f"step:{run_id}", body, lambda: job.advance(catalog_data))


@router.post("/runs/{run_id}/execute", response_model=Progress)
def execute_run(run_id: UUID, body: Command, request: Request) -> Document:
    require_local(request)
    try:
        for _ in range(MAX_NODES):
            with database().begin() as connection:
                store = Store(connection)
                job = Execution(store, run_id)
                state = job.advance(catalog_data)
                if state["status"] != "running":
                    return store.once(f"execute:{run_id}", body, job.state)
    except OperationalError:
        raise unavailable() from None
    raise StorageError(409, "step_limit", "Graph exceeded its step limit")


@router.post("/runs/{run_id}/cancel", response_model=Progress)
def cancel_run(run_id: UUID, body: Command, store: Storage) -> Document:
    return store.once(f"cancel:{run_id}", body, Execution(store, run_id).cancel)


def event_batch(run_id: UUID, after: int) -> tuple[list[Document], bool]:
    with database().begin() as connection:
        store = Store(connection)
        Sources(store).authorize_run(run_id)
        job = Execution(store, run_id)
        finished = job.state()["status"] not in ACTIVE
        return job.events(after), finished


async def stream_events(run_id: UUID, after: int) -> AsyncGenerator[str]:
    idle = 0
    while True:
        try:
            rows, finished = await asyncio.to_thread(event_batch, run_id, after)
        except StorageError:
            yield "event: end\ndata: unavailable\n\n"
            return
        for row in rows:
            event = EventRecord.model_validate(row)
            after = event.sequence
            yield f"id: {after}\ndata: {event.model_dump_json()}\n\n"
        if finished:
            yield "event: end\ndata: complete\n\n"
            return
        idle = 0 if rows else idle + 1
        if idle >= 20:
            idle = 0
            yield ": keepalive\n\n"
        await asyncio.sleep(0.5)


@router.get(
    "/runs/{run_id}/events",
    response_model=list[EventRecord],
    responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}},
)
def events(
    run_id: UUID,
    store: Storage,
    request: Request,
    after: Annotated[int, Query(ge=0, le=2147483647)] = 0,
) -> list[Document] | StreamingResponse:
    if "text/event-stream" in request.headers.get("accept", "").lower():
        Execution(store, run_id).state()
        Sources(store).authorize_run(run_id)
        cursor = request.headers.get("last-event-id", "0")
        if not re.fullmatch("[0-9]{1,10}", cursor) or int(cursor) > 2147483647:
            raise StorageError(422, "invalid_cursor", "Expected a non-negative event sequence")
        return StreamingResponse(
            stream_events(run_id, max(after, int(cursor))),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no", "Vary": "Accept"},
        )
    return Execution(store, run_id).events(after)


@router.get("/runs/{run_id}/steps", response_model=list[StepRecord])
def steps(run_id: UUID, store: Storage) -> list[Document]:
    rows = Execution(store, run_id).steps()
    records = calls(store.conn, store.workspace, run_id)
    for row in rows:
        row["output_ref"] = f"{run_id}/{row['node_id']}" if row["port"] else None
        row["usage"] = totals([c for c in records if c["node_id"] == row["node_id"]])
    return rows


@router.get("/runs/{run_id}/attempts", response_model=list[AttemptRecord])
def attempts(run_id: UUID, store: Storage) -> list[Document]:
    return Execution(store, run_id).attempts()


@router.get("/runs/{run_id}/inbox", response_model=list[InboxRecord])
def inbox(run_id: UUID, store: Storage) -> list[Document]:
    return Execution(store, run_id).inbox()


@router.get("/inbox", response_model=list[BriefListing])
def list_briefs(
    store: Storage,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=2147483647)] = 0,
) -> list[Document]:
    return local_inbox.feed(store, limit, offset)


@router.get("/inbox/{run_id}/{node_id}", response_model=DailyBrief)
def read_brief(run_id: UUID, node_id: Identifier, store: Storage) -> Document:
    return local_inbox.detail(store, run_id, node_id)


@router.get("/inbox/{run_id}/{node_id}/approvals", response_model=list[approvals.Approval])
def approval_history(run_id: UUID, node_id: Identifier, store: Storage) -> list[Document]:
    return approvals.history(store, run_id, node_id)


@router.post("/inbox/{run_id}/{node_id}/approvals", response_model=approvals.Approval)
def propose(
    run_id: UUID, node_id: Identifier, body: approvals.Proposal, store: Storage
) -> Document:
    return approvals.create(store, run_id, node_id, body)


@router.post("/approvals/{approval_id}/decision", response_model=approvals.Approval)
def decide(approval_id: UUID, body: approvals.Decision, store: Storage) -> Document:
    return approvals.decide(store, approval_id, body)


@router.post("/approvals/{approval_id}/simulate", response_model=approvals.Approval)
def simulate(approval_id: UUID, body: approvals.Confirmation, store: Storage) -> Document:
    return approvals.simulate(store, approval_id, body)


@router.get("/inbox/{run_id}/{node_id}/{kind}/{index}")
def read_origin(
    run_id: UUID, node_id: Identifier, kind: Literal["tasks", "events"], index: int, store: Storage
) -> Document:
    return local_inbox.origin(store, run_id, node_id, kind, index)


@router.delete("/inbox/{run_id}/{node_id}", status_code=204)
def remove_brief(run_id: UUID, node_id: Identifier, store: Storage) -> None:
    local_inbox.remove(store, run_id, node_id)


@router.get("/integrations/telegram/status")
def telegram_status(store: Storage) -> Document:
    return telegram.state(store)


@router.post("/integrations/telegram/verify")
def telegram_verify(body: Command, request: Request) -> Document:
    require_local(request)
    return telegram.verify(DEMO_SPACE, body)


@router.post("/integrations/telegram/enable")
def telegram_enable(body: Command, store: Storage) -> Document:
    return telegram.enable(store, body)


@router.post("/integrations/telegram/disable")
def telegram_disable(body: Command, store: Storage) -> Document:
    return telegram.disable(store, body)


@router.post("/integrations/telegram/revoke")
def telegram_revoke(body: Command, store: Storage) -> Document:
    return telegram.revoke(store, body)


@router.get("/integrations/telegram/updates")
def telegram_update_history(
    store: Storage,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=2147483647)] = 0,
) -> list[Document]:
    return telegram.updates(store, limit, offset)


@router.get(
    "/inbox/{run_id}/{node_id}/deliveries",
    response_model=list[deliveries.DeliveryRecord],
)
def inbox_deliveries(
    run_id: UUID,
    node_id: Identifier,
    store: Storage,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0, le=2147483647)] = 0,
) -> list[Document]:
    return deliveries.list_for_inbox(store, run_id, node_id, limit, offset)


@router.get("/deliveries/{delivery_id}", response_model=deliveries.DeliveryRecord)
def read_delivery(delivery_id: UUID, store: Storage) -> Document:
    return deliveries.get(store, delivery_id)


@router.post(
    "/approvals/{approval_id}/deliveries",
    status_code=201,
    response_model=deliveries.DeliveryRecord,
)
def create_delivery(approval_id: UUID, body: Command, store: Storage) -> Document:
    return deliveries.create(store, approval_id, body)


@router.post("/deliveries/{delivery_id}/attempt", response_model=deliveries.DeliveryRecord)
def attempt_delivery(delivery_id: UUID, body: Command, request: Request) -> Document:
    require_local(request)
    return deliveries.attempt(DEMO_SPACE, delivery_id, body)


@router.post("/deliveries/{delivery_id}/reconcile", response_model=deliveries.DeliveryRecord)
def reconcile_delivery(delivery_id: UUID, body: deliveries.Reconcile, store: Storage) -> Document:
    return deliveries.reconcile(store, delivery_id, body)


@router.post("/collections", status_code=201)
def create_collection(body: knowledge.CreateCollection, store: Storage) -> Document:
    return knowledge.Knowledge(store).create(body)


@router.get("/collections")
def list_collections(store: Storage, response: Response) -> list[Document]:
    response.headers["Cache-Control"] = "no-store"
    return knowledge.Knowledge(store).listing()


@router.post("/collections/{uid}/replace")
def replace_collection(uid: UUID, body: knowledge.Replace, store: Storage) -> Document:
    return knowledge.Knowledge(store).change(uid, body)


@router.post("/collections/{uid}/documents/{key}/delete")
def delete_document(uid: UUID, key: Identifier, body: knowledge.Change, store: Storage) -> Document:
    return knowledge.Knowledge(store).change(uid, body, remove=key)


@router.post("/collections/{uid}/revoke")
def revoke_collection(uid: UUID, body: knowledge.Change, store: Storage) -> Document:
    return knowledge.Knowledge(store).change(uid, body)


@router.post("/collections/{uid}/search")
def search_collection(uid: UUID, body: knowledge.Search, store: Storage) -> list[Document]:
    return knowledge.Knowledge(store).search(
        uid, body.query, body.limit, hybrid=body.mode == "hybrid"
    )


@router.get("/collections/{uid}/citations/{revision}/{key}/{part}")
def read_citation(
    uid: UUID, revision: int, key: Identifier, part: int, store: Storage, response: Response
) -> Document:
    response.headers["Cache-Control"] = "no-store"
    return knowledge.Knowledge(store).citation(uid, revision, key, part)


@router.post("/collections/{uid}/career-monitor")
def career_monitor(uid: UUID, body: career.Profile, store: Storage) -> Document:
    query = " ".join([body.role or "", *body.skills])
    hits = knowledge.Knowledge(store).search(uid, query, 64, vacancies=True)
    return career.monitor(body, hits)


@router.post("/inbox/{run_id}/{node_id}/agents", status_code=201)
def start_agent(
    run_id: UUID, node_id: Identifier, body: agents.StartAgent, store: Storage
) -> Document:
    return agents.start(store, run_id, node_id, body)


@router.get("/agents/{agent_id}")
def read_agent(agent_id: UUID, store: Storage, response: Response) -> Document:
    response.headers["Cache-Control"] = "no-store"
    return agents.read(store, agent_id)


@router.post("/agents/{agent_id}/step")
def step_agent(agent_id: UUID, body: Command, request: Request) -> Document:
    require_local(request)
    return agents.execute(DEMO_SPACE, agent_id, body, single=True)


def recover_agents() -> None:
    with database().begin() as connection:
        pending = agents.recover(Store(connection))
    for agent, command in pending:
        agents.resume(DEMO_SPACE, agent, command)


@router.post("/agents/{agent_id}/resume", status_code=202)
def resume_agent(agent_id: UUID, body: Command, store: Storage, tasks: BackgroundTasks) -> Document:
    receipt = agents.accept(store, agent_id, body)
    tasks.add_task(agents.resume, store.workspace, agent_id, body)
    return receipt


@app.post("/api/v1/integrations/telegram/webhook")
async def telegram_webhook(request: Request) -> JSONResponse:
    settings = telegram.config()
    if not settings.secret_valid or settings.webhook_secret is None:
        return JSONResponse({"ok": False, "error": "webhook_not_configured"}, status_code=503)
    supplied = request.headers.get("x-telegram-bot-api-secret-token")
    if supplied is None or not hmac.compare_digest(supplied, settings.webhook_secret):
        return JSONResponse({"ok": False, "error": "invalid_secret"}, status_code=401)
    if settings.polling_enabled:
        return JSONResponse({"ok": False, "error": "polling_mode_active"}, status_code=409)
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            size = int(declared)
        except ValueError:
            return JSONResponse({"ok": False, "error": "invalid_length"}, status_code=400)
        if size > telegram.MAX_WEBHOOK_BYTES:
            return JSONResponse({"ok": False, "error": "payload_too_large"}, status_code=413)
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > telegram.MAX_WEBHOOK_BYTES:
            return JSONResponse({"ok": False, "error": "payload_too_large"}, status_code=413)
    try:
        raw = telegram.parse_webhook(bytes(body))
        with database().begin() as connection:
            store = Store(connection)
            row = telegram.connection_row(store)
            if row is None or row["verified_at"] is None or row["bot_id"] is None:
                return JSONResponse({"ok": False, "error": "bot_not_verified"}, status_code=503)
            result = telegram.process_update(store, raw, settings, bot_id=int(row["bot_id"]))
    except telegram.InvalidUpdate:
        return JSONResponse({"ok": False, "error": "invalid_update"}, status_code=400)
    except OperationalError:
        return JSONResponse({"ok": False, "error": "storage_unavailable"}, status_code=503)
    return JSONResponse({"ok": True, "duplicate": result["duplicate"]})


app.include_router(router)

editor = Path(__file__).resolve().parents[1] / "web" / "dist"
if (editor / "index.html").is_file():
    app.mount("/editor", StaticFiles(directory=editor, html=True), name="editor")

    @app.get("/", include_in_schema=False)
    def open_editor() -> RedirectResponse:
        return RedirectResponse("/editor/")
