import json
from pathlib import Path
from uuid import uuid4

from .test_storage import call, publish


def test_reopen_fix_and_publish_daily_workflow() -> None:
    graph = json.loads(Path("examples/daily.json").read_text(encoding="utf-8"))
    layout = {node["id"]: {"x": i * 120.5, "y": -36} for i, node in enumerate(graph["nodes"])}
    draft = call(
        "workflows",
        "POST",
        201,
        name="Daily briefing",
        graph=graph,
        layout=layout,
        idempotency_key=uuid4().hex,
    )
    wid = draft["id"]
    path = f"workflows/{wid}/draft"
    validate = f"workflows/{wid}/validate?expected_revision="
    assert call(validate + "1", "POST")["revision"] == 1
    assert call(validate + "0", "POST", 422)["path"] == "expected_revision"

    waiting = next(node for node in graph["nodes"] if node["id"] == "waiting")
    waiting["config"]["hours"] = 72
    layout["waiting"] = {"x": -45.25, "y": 123.5}
    edge = graph["edges"][3]
    assert edge["to"] == "waiting.tasks"
    edge["from"] = "calendar.events"
    edit = dict(graph=graph, layout=layout, expected_revision=1, idempotency_key="move")
    saved = call(path, "PUT", **edit)
    assert saved == call(path, "PUT", **edit) == call(path)
    assert saved["revision"] == 2 and saved["layout"] == layout and saved["graph"] == graph
    assert call(validate + "1", "POST", 409)["code"] == "stale_revision"
    assert publish(wid, 1, "old", 409)["code"] == "stale_revision"
    for problem in (call(validate + "2", "POST", 422), publish(wid, 2, "invalid", 422)):
        assert problem["code"] == "incompatible_type"
        assert problem["edge_index"] == 3 and problem["node_id"] == "waiting"
        assert problem["path"] == "edges.3.to"
        for label in ("waiting.tasks", "TaskList", "calendar.events", "EventList"):
            assert label in problem["message"]

    edge["from"] = "extract.tasks"
    waiting["config"]["apiKey"] = "forbidden-test-value"
    rejected = call(path, "PUT", 422, graph=graph, expected_revision=2, idempotency_key="forbidden")
    assert rejected["code"] == "invalid_config" and "forbidden-test-value" not in str(rejected)
    assert call(path) == saved
    del waiting["config"]["apiKey"]
    call(path, "PUT", graph=graph, expected_revision=2, idempotency_key="fix")
    valid = call(validate + "3", "POST")
    assert valid["valid"] and valid["revision"] == 3 and valid["order"][-1] == "save"
    receipt = publish(wid, 3)
    assert receipt["number"] == 1 and receipt["draft_revision"] == 3
    version = call(f"versions/{receipt['id']}")
    assert version["graph"] == graph and version["layout"] == layout
    assert call(path)["revision"] == 3
