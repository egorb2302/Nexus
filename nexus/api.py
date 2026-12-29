import re
from collections.abc import Iterator
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import TypeAdapter
from sqlalchemy.exc import OperationalError
from starlette.exceptions import HTTPException

from .contracts import Contract, Graph, Identifier
from .database import StorageError, check_database, database, unavailable
from .registry import Catalog, catalog
from .responses import Comparison, Draft, Publication, Run, RunReceipt, Version, Workflow
from .revisions import CreateWorkflow, Document, Publish, SaveDraft, StartRun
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


app = FastAPI(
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


def transaction(request: Request) -> Iterator[Store]:
    host = request.headers.get("host", "").lower()
    origin = request.headers.get("origin")
    if not re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?", host) or (
        origin is not None and origin != f"http://{host}"
    ):
        raise StorageError(403, "local_only", "Use the local Nexus API origin")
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
def validate_draft(workflow_id: UUID, store: Storage) -> Document:
    draft = store.draft(workflow_id)
    order = validate_graph(Graph.model_validate(draft["graph"]))
    return {"valid": True, "revision": draft["revision"], "order": order}


@router.post("/workflows/{workflow_id}/publish", status_code=201, response_model=Publication)
def publish(workflow_id: UUID, body: Publish, store: Storage) -> Document:
    return store.once(
        f"publish:{workflow_id}", body, lambda: store.publish(workflow_id, body, catalog_data)
    )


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


@router.get("/runs/{run_id}", response_model=Run)
def read_run(run_id: UUID, store: Storage) -> Document:
    return store.run(run_id)


app.include_router(router)
