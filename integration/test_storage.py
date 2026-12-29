import asyncio
import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from nexus.api import app
from nexus.database import StorageError, database
from nexus.demo import WEEK_ID
from nexus.revisions import Document, digest, execution_digest
from nexus.storage import Store


def call(path: str, method: str = "GET", status: int = 200, **body: object) -> Document:
    async def perform() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1/api/v1/") as c:
            return await c.request(method, path, json=body or None)

    result = asyncio.run(perform())
    assert result.status_code == status, result.text
    data: Document = result.json()
    return data


def create() -> Document:
    graph = json.loads(Path("examples/brief.json").read_text(encoding="utf-8"))
    return call(
        "workflows",
        "POST",
        201,
        name="Synthetic",
        graph=graph,
        idempotency_key=uuid4().hex,
        layout={"brief": {"x": 10, "y": 20}},
    )


def publish(wid: str, revision: int, key: str = "publish", status: int = 201) -> Document:
    return call(
        f"workflows/{wid}/publish",
        "POST",
        status,
        idempotency_key=key,
        expected_revision=revision,
    )


def start(vid: str, day: str = "2026-01-06", status: int = 202) -> Document:
    return call(
        f"versions/{vid}/runs",
        "POST",
        status,
        idempotency_key="run",
        mode="dry_run",
        input_refs=[{"dataset": WEEK_ID, "day": day}],
    )


def test_publication_isolated_from_next_draft_and_layout() -> None:
    draft = create()
    wid = draft["id"]
    path = f"workflows/{wid}/draft"
    assert call(path)["layout"] == draft["layout"]
    assert call(f"workflows/{wid}/validate", "POST")["revision"] == 1
    first = publish(wid, 1)
    vid = first["id"]
    version = call(f"versions/{vid}")
    run = start(vid)
    assert run == start(vid) and run["status"] == "queued"
    run_path = f"runs/{run['run_id']}"
    frozen = call(run_path)
    assert frozen["snapshot"]["notes"][0]["source_ref"]["item_id"] == "A"
    assert digest(frozen["snapshot"]) == frozen["input_digest"]
    assert frozen["workflow_version_id"] == vid
    assert frozen["contracts"] == version["contracts"]
    assert len(frozen["contracts"]["nodes"]) == 4
    assert first["digest"] == execution_digest(frozen["graph"], frozen["contracts"])
    graph = draft["graph"]
    graph["nodes"][2]["config"]["limit"] = 2
    update = dict(expected_revision=1, graph=graph, idempotency_key="save")
    edited = call(path, "PUT", **update)
    assert edited["revision"] == 2 and edited["layout"] == draft["layout"]
    assert call(path, "PUT", **update) == edited
    assert publish(wid, 1, "stale", 409)["code"] == "stale_revision"
    second = publish(wid, 2, "v2")
    assert second["number"] == 2 and second["digest"] != first["digest"]
    assert publish(wid, 1) == first
    diff = call(f"versions/{vid}/compare/{second['id']}")
    assert diff["nodes_changed"] == ["brief"] and diff["execution_changed"]
    call(
        path,
        "PUT",
        expected_revision=2,
        idempotency_key="move",
        graph=graph,
        layout={"brief": {"x": 500, "y": 60}},
    )
    third = publish(wid, 3, "v3")
    assert third["digest"] == second["digest"]
    diff = call(f"versions/{second['id']}/compare/{third['id']}")
    assert diff["layout_changed"] and not diff["execution_changed"]
    assert call(f"versions/{vid}") == version
    database().dispose()
    assert call(run_path) == frozen
    assert frozen["graph"]["nodes"][2]["config"]["limit"] == 5


def test_rejected_commands_roll_back() -> None:
    draft = create()
    wid = draft["id"]
    path = f"workflows/{wid}/draft"
    graph = draft["graph"]
    edge = graph["edges"].pop()
    call(path, "PUT", expected_revision=1, idempotency_key="save", graph=graph)
    assert publish(wid, 2, status=422)["code"] == "unreachable"
    assert call(f"workflows/{wid}/validate", "POST", 422)["code"] == "unreachable"
    graph["edges"].append(edge)
    call(path, "PUT", expected_revision=2, idempotency_key="restore", graph=graph)
    first = publish(wid, 3)
    assert first["number"] == 1
    assert publish(wid, 2, status=409)["code"] == "key_conflict"
    assert start(first["id"], "2026-01-12", 422)["code"] == "unavailable_input"
    start(first["id"])
    assert start(first["id"], "2026-01-07", 409)["code"] == "key_conflict"
    graph["nodes"][0]["config"]["extra"] = "synthetic"
    assert (
        call(path, "PUT", 422, expected_revision=3, idempotency_key="bad", graph=graph)["code"]
        == "invalid_config"
    )
    assert call(path)["revision"] == 3


def test_two_tabs_and_concurrent_publish() -> None:
    draft = create()
    wid = draft["id"]
    path = f"workflows/{wid}/draft"
    gate = Barrier(2, timeout=10)

    def save(tab: int) -> int:
        async def edit() -> int:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1/api/v1/"
            ) as c:
                body = dict(
                    graph=draft["graph"],
                    layout={"brief": {"x": tab, "y": 50}},
                    expected_revision=1,
                    idempotency_key=str(tab),
                )
                gate.wait()
                return (await c.put(path, json=body)).status_code

        return asyncio.run(edit())

    def publish_together(key: str) -> Document:
        gate.wait()
        return publish(wid, 2, key)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(save, (1, 2)))
        assert sorted(results) == [200, 409]
        assert call(path)["layout"]["brief"]["x"] == results.index(200) + 1
        a, b = pool.map(publish_together, ("same", "same"))
        assert a == b
        c, d = pool.map(publish_together, ("next", "last"))
        assert sorted([c["number"], d["number"]]) == [2, 3]
    with database().connect() as conn:
        versions = Store(conn).versions(UUID(wid))
        assert [v["number"] for v in versions] == [3, 2, 1]


def test_frozen_rows_and_object_scope() -> None:
    draft = create()
    version = publish(draft["id"], 1)
    run = start(version["id"])
    frozen_rows = [
        ("versions", "id", version["id"]),
        ("run_inputs", "run_id", run["run_id"]),
    ]
    for table, field, key in frozen_rows:
        for statement in (f"UPDATE {table} SET digest='changed'", f"DELETE FROM {table}"):
            with pytest.raises(IntegrityError, match="Immutable snapshot"), database().begin() as c:
                c.execute(text(f"{statement} WHERE {field}=:id"), {"id": UUID(key)})
    with database().begin() as conn:
        other = Store(conn, uuid4())
        lookups: list[tuple[Callable[[UUID], Document], str]] = [
            (other.draft, draft["id"]),
            (other.version, version["id"]),
            (other.run, run["run_id"]),
        ]
        for getter, key in lookups:
            with pytest.raises(StorageError) as error:
                getter(UUID(key))
            assert error.value.status == 404
    assert call(f"versions/{uuid4()}", status=404)["code"] == "not_found"
    different = publish(create()["id"], 1)
    result = call(f"versions/{version['id']}/compare/{different['id']}", status=409)
    assert result["code"] == "different_workflows"


def test_local_storage_origin() -> None:
    async def verify() -> None:
        transport = httpx.ASGITransport(app=app)
        url = "http://127.0.0.1:3730/api/v1/workflows"
        async with httpx.AsyncClient(transport=transport) as client:
            assert (
                await client.get(url, headers={"Origin": "http://127.0.0.1:3730"})
            ).status_code == 200
            for headers in [{"Host": "example.invalid"}, {"Origin": "https://example.invalid"}]:
                result = await client.post(
                    url,
                    headers=headers,
                    json={
                        "graph": json.loads(
                            Path("examples/brief.json").read_text(encoding="utf-8")
                        ),
                        "name": "Origin check",
                        "idempotency_key": uuid4().hex,
                    },
                )
                assert result.status_code == 403
                assert result.json()["code"] == "local_only"

    asyncio.run(verify())


def test_non_finite_draft() -> None:
    async def verify() -> None:
        body = {
            "graph": json.loads(Path("examples/brief.json").read_text(encoding="utf-8")),
            "name": "Sample",
            "idempotency_key": uuid4().hex,
        }
        raw = json.dumps(body).replace('"limit": 5', '"limit": 1e309')
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport) as client:
            response = await client.post(
                "http://127.0.0.1/api/v1/workflows",
                content=raw,
                headers={"content-type": "application/json"},
            )
            assert response.status_code == 422
            assert response.json()["code"] == "invalid_config"

    asyncio.run(verify())


def test_nested_graph_error_locations() -> None:
    draft = create()
    graph = draft["graph"]
    graph["edges"][1]["to"] = "broken"
    args = dict(name="Nested", graph=graph, idempotency_key=uuid4().hex)
    assert call("workflows", "POST", 422, **args)["edge_index"] == 1
    del graph["nodes"][2]["config"]
    assert call("workflows", "POST", 422, **args)["node_id"] == "brief"
