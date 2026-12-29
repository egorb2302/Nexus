from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import TypeAdapter
from starlette.exceptions import HTTPException

from .contracts import Contract, Graph, Identifier
from .registry import Catalog, catalog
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


@app.exception_handler(RequestValidationError)
async def body_error(request: Request, error: RequestValidationError) -> JSONResponse:
    first = error.errors()[0]
    if first["type"] == "json_invalid":
        return problem(422, InvalidGraph("invalid_graph", "Malformed JSON", path="body"))
    loc = first["loc"][1:]
    allowed = {"schemaVersion", "nodes", "edges", "from", "to", "id", "type", "version", "config"}
    path = ".".join(str(key) for key in loc if isinstance(key, int) or key in allowed)
    edge = loc[1] if len(loc) > 1 and loc[0] == "edges" and isinstance(loc[1], int) else None
    node_id = None
    if len(loc) > 1 and loc[0] == "nodes" and isinstance(loc[1], int):
        try:
            node_id = identifier.validate_python(error.body["nodes"][loc[1]]["id"], strict=True)
        except KeyError, IndexError, TypeError, ValueError:
            pass
    message = {
        "missing": "Required field is missing",
        "extra_forbidden": "Unexpected field",
        "too_long": "Workflow exceeds the size limit",
        "string_pattern_mismatch": "Invalid identifier or port address",
    }.get(first["type"], "Expected a schemaVersion 1 workflow")
    return problem(
        422,
        InvalidGraph(
            "invalid_graph",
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


@app.get("/api/v1/health/ready")
def ready() -> dict[str, bool]:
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
