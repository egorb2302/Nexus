import asyncio
import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from nexus.api import app
from nexus.contracts import EventList, NoteList, TaskList
from nexus.demo import REFERENCE, FrozenClock, run_demo, synthetic_day
from nexus.registry import REGISTRY, TYPES

type Document = dict[str, Any]
VALIDATE = "/api/v1/workflows/validate"


def example(name: str = "brief") -> Document:
    data: Document = json.loads(Path(f"examples/{name}.json").read_text(encoding="utf-8"))
    return data


def request(
    method: str = "POST", path: str = VALIDATE, data: Document | bytes | None = None
) -> httpx.Response:
    async def call() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://local") as client:
            if isinstance(data, bytes):
                return await client.request(
                    method, path, content=data, headers={"content-type": "application/json"}
                )
            return await client.request(method, path, json=data)

    return asyncio.run(call())


def rejected(graph: Document, code: str) -> Document:
    response = request(data=graph)
    assert response.status_code == 422
    error: Document = response.json()
    assert error["code"] == code
    assert error["retryable"] is False
    assert error["message"] and len(error["request_id"]) == 32
    return error


def test_control_is_the_spec_example() -> None:
    text = Path("SPEC.md").read_text(encoding="utf-8")
    graph = json.loads(text.split("~~~json", 1)[1].split("~~~", 1)[0])
    assert example() == graph
    response = request(data=graph)
    assert response.status_code == 200
    assert response.json() == {"valid": True, "order": ["start", "extract", "brief", "save"]}


def test_expanded_graph_joins_both_sources_independent_of_json_order() -> None:
    graph = example("morning")
    graph["nodes"].reverse()
    graph["edges"].reverse()
    result = request(data=graph)
    assert result.status_code == 200
    order = result.json()["order"]
    assert order[0] == "start" and order[-1] == "save"
    assert len(order) == len(graph["nodes"])
    for edge in graph["edges"]:
        assert order.index(edge["from"].split(".")[0]) < order.index(edge["to"].split(".")[0])


@pytest.mark.parametrize(
    ("side", "endpoint", "code", "node"),
    [
        ("from", "start.notes", "unknown_port", "start"),
        ("to", "extract.out", "unknown_port", "extract"),
        ("to", "brief.tasks", "incompatible_type", "brief"),
        ("from", "missing.out", "unknown_node", "missing"),
        ("to", "brief", "invalid_graph", None),
    ],
)
def test_edge_errors(side: str, endpoint: str, code: str, node: str | None) -> None:
    graph = example()
    graph["edges"][0][side] = endpoint
    result = rejected(graph, code)
    assert result["edge_index"] == 0
    assert result.get("node_id") == node


def test_one_root() -> None:
    graph = example()
    graph["nodes"].append({"id": "second", "type": "schedule", "config": {}, "version": 1})
    assert rejected(graph, "multiple_triggers")["node_id"] == "second"
    graph["nodes"] = graph["nodes"][1:-1]
    rejected(graph, "missing_trigger")


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("version", 99, "unknown_version"),
        ("version", True, "invalid_graph"),
        ("type", "send", "unknown_type"),
        ("id", "start", "duplicate_node"),
        ("id", "broken.id", "invalid_graph"),
        ("config", {}, "invalid_config"),
        ("config", {"maxItems": 0}, "invalid_config"),
        ("config", {"maxItems": "20"}, "invalid_config"),
        ("config", {"maxItems": True}, "invalid_config"),
    ],
)
def test_strict_nodes(field: str, value: object, code: str) -> None:
    graph = example()
    graph["nodes"][1][field] = value
    rejected(graph, code)


def test_closed_configuration_and_redaction() -> None:
    graph = example("morning")
    graph["nodes"][1]["config"]["sourceRef"] = "unavailable-demo-source"
    first = rejected(graph, "invalid_config")
    assert first["path"] == "nodes.1.config.sourceRef"
    assert "unavailable-demo-source" not in str(first)
    graph["nodes"][1]["config"] = {"sourceRef": "demo-notes", "privateField": "sample"}
    second = rejected(graph, "invalid_config")
    assert second["request_id"] != first["request_id"]
    assert "privateField" not in str(second) and "sample" not in str(second)


def test_missing_config_identifies_node() -> None:
    graph = example()
    del graph["nodes"][2]["config"]
    error = rejected(graph, "invalid_graph")
    assert error["node_id"] == "brief"
    assert error["path"] == "nodes.2.config"


def test_duplicate_and_exclusive_inputs() -> None:
    graph = example()
    graph["edges"].append(graph["edges"][0])
    assert rejected(graph, "duplicate_input")["edge_index"] == 3
    graph = example("morning")
    graph["edges"].append({"from": "waiting.tasks", "to": "brief.tasks"})
    assert rejected(graph, "exclusive_inputs")["node_id"] == "brief"


def test_required_merge_port_and_disconnected_node() -> None:
    graph = example("morning")
    graph["edges"].pop(5)
    assert rejected(graph, "missing_input")["node_id"] == "join"
    graph = example()
    graph["edges"].pop()
    assert rejected(graph, "unreachable")["node_id"] == "save"


def test_cycle_in_disconnected_component() -> None:
    graph = example("morning")
    graph["edges"][3]["from"] = "waiting.tasks"
    error = rejected(graph, "cycle")
    assert (error["node_id"], error["edge_index"]) == ("waiting", 3)


def test_width_not_just_fanout() -> None:
    graph = example("morning")
    graph["nodes"].append({**graph["nodes"][4], "id": "other"})
    graph["edges"].append({"from": "extract.tasks", "to": "other.tasks"})
    rejected(graph, "branch_limit")


def test_node_limit() -> None:
    graph = example()
    for i in range(21):
        graph["nodes"].append(
            {"id": f"f{i}", "type": "filter_waiting", "config": {"hours": 48}, "version": 1}
        )
        graph["edges"].append({"from": graph["edges"][1]["from"], "to": f"f{i}.tasks"})
        graph["edges"][1]["from"] = f"f{i}.tasks"
    assert request(data=graph).status_code == 200
    graph["nodes"].append({**graph["nodes"][-1], "id": "overflow"})
    assert rejected(graph, "invalid_graph")["path"] == "nodes"


def test_discovery() -> None:
    body = request("GET", "/api/v1/node-types").json()
    nodes = body["nodes"]
    assert len(REGISTRY) == len(TYPES) == len(nodes)
    assert {node["type"] for node in nodes} == {spec.name for spec in TYPES}
    for node in nodes:
        assert node["config_schema"]["additionalProperties"] is False
        for port in node["input_ports"] + node["output_ports"]:
            assert body["data_types"][port["data_type"]]["type"] in ("array", "object")
    brief = next(node for node in nodes if node["type"] == "compose_brief")
    assert brief["input_rule"] == "exactly_one"
    assert brief["timeout_seconds"] == 60 and brief["retry_policy"]["max_retries"] == 2


def test_openapi_and_health() -> None:
    schema = request("GET", "/api/v1/openapi.json").json()
    for status_code in ("400", "422", "500"):
        error = schema["paths"][VALIDATE]["post"]["responses"][status_code]
        ref = error["content"]["application/json"]["schema"]["$ref"]
        assert ref == "#/components/schemas/Problem"
    assert request("GET", "/api/v1/health/ready").json() == {"ready": True}
    assert request("GET", "/api/v1/health/live").json() == {"live": True}
    for path, status in [("/api/v1/missing", 404), (VALIDATE, 405)]:
        result = request("GET", path)
        assert result.status_code == status and result.json()["code"] == "http_error"


@pytest.mark.parametrize(
    ("raw", "status", "code"),
    [(b"\xff", 400, "invalid_body"), (b"{", 422, "invalid_graph")],
)
def test_invalid_json_body(raw: bytes, status: int, code: str) -> None:
    response = request(data=raw)
    assert response.status_code == status
    body = response.json()
    assert body["code"] == code
    assert body["path"] == "body" and "JSON" in body["message"]
    assert not body["retryable"] and body["request_id"]


def test_control_schema_version() -> None:
    for version in (True, 2, "1"):
        graph = example()
        graph["schemaVersion"] = version
        assert rejected(graph, "invalid_graph")["path"] == "schemaVersion"


def test_payloads_accept_demo_data_and_require_provenance() -> None:
    now = datetime.fromisoformat(REFERENCE)
    snapshot = synthetic_day(now.date())
    result = run_demo(FrozenClock(now))
    assert NoteList.model_validate([asdict(n) for n in snapshot.notes]).root
    assert EventList.model_validate([asdict(m) for m in snapshot.meetings]).root
    task = asdict(result.tasks[0])
    assert TaskList.model_validate([task]).root
    del task["source_ref"]
    with pytest.raises(ValidationError):
        TaskList.model_validate([task])
