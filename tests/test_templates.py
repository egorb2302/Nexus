import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from nexus.contracts import Graph
from nexus.revisions import Document
from nexus.templates import PreviewTemplate, pack, preview_template
from nexus.validation import InvalidGraph


def morning() -> Document:
    data: Document = json.loads(Path("examples/morning.json").read_text())
    return data


def preview(data: Document) -> Document:
    return preview_template(PreviewTemplate.model_validate({"template": data}))


def test_preserve_configuration_and_layout_without_user_identifiers() -> None:
    data = morning()
    data["nodes"][1]["id"] = "OwnerNotes"
    data["edges"][0]["to"] = "OwnerNotes.trigger"
    data["edges"][2]["from"] = "OwnerNotes.notes"
    graph = Graph.model_validate(data)
    position = {"x": -14.5, "y": 2}
    result = pack(graph, {"OwnerNotes": position})
    assert preview(result) == result
    assert result["layout"] == {"n2": position}
    assert result["graph"]["edges"][0]["to"] == "n2.trigger"
    assert result["graph"]["edges"][2]["from"] == "n2.notes"
    assert result["graph"]["nodes"][3]["config"] == {"maxItems": 20}
    assert result["slots"] == [
        {"id": "n2", "kind": "notes", "required": False},
        {"id": "n3", "kind": "calendar", "required": False},
    ]
    assert graph.model_dump(by_alias=True) == data
    for private in ("OwnerNotes", "sourceRef", "demo-notes", "demo-calendar"):
        assert private not in json.dumps(result)


def test_connected_reader_versions_survive_without_binding() -> None:
    data = morning()
    data["nodes"][1].update(version=3, config={"sourceRef": str(uuid4())})
    data["nodes"][2].update(version=2, config={"sourceRef": str(uuid4())})
    data["nodes"][3]["version"] = 2
    result = pack(Graph.model_validate(data), {})
    assert preview(result) == result
    assert all(slot["required"] for slot in result["slots"])
    assert result["graph"]["nodes"][1]["version"] == 3
    assert "sourceRef" not in json.dumps(result)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("version",), 2),
        (("version",), True),
        (("owner",), "Author"),
        (("layout", "Author"), {"x": 0, "y": 0}),
        (("graph", "nodes", 1, "config"), {"sourceRef": str(uuid4())}),
        (("graph", "nodes", 1, "config"), {"sourceRef": "demo-notes"}),
        (("graph", "nodes", 3, "config", "text"), "Author"),
        (("graph", "edges", 0, "to"), "n3.trigger"),
        (("slots", 0, "required"), True),
        (("slots", 0, "id"), "n3"),
        (("slots", 0, "kind"), "calendar"),
        (("slots",), []),
    ],
)
def test_reject_invalid_template(path: tuple[str | int, ...], value: object) -> None:
    data = pack(Graph.model_validate(morning()), {})
    target: Any = data
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises((InvalidGraph, ValidationError)):
        preview(data)


def test_reject_valid_graph_with_author_ids() -> None:
    data = pack(Graph.model_validate(morning()), {})
    data["graph"]["nodes"][0]["id"] = "Owner"
    for edge in data["graph"]["edges"][:2]:
        edge["from"] = "Owner.out"
    with pytest.raises(InvalidGraph, match="canonical"):
        preview(data)
