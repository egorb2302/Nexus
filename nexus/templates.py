from typing import Literal
from uuid import UUID

from pydantic import Field

from . import contracts as c
from .registry import REGISTRY
from .revisions import Command, CreateWorkflow, Document, Position
from .sources import Sources, connected
from .storage import Store
from .validation import InvalidGraph, validate_graph

type Kind = Literal["notes", "calendar"]
READERS: dict[str, Kind] = {"read_notes": "notes", "read_calendar": "calendar"}
PORTABLE = {
    c.EmptyConfig,
    c.ManualConfig,
    c.ExtractConfig,
    c.FilterConfig,
    c.ComposeConfig,
    c.ConditionConfig,
    c.PartialMergeConfig,
}


class Slot(c.Contract):
    id: c.Identifier
    kind: Kind
    required: bool


class Template(c.Contract):
    version: int = Field(ge=1, le=1)
    graph: c.Graph
    layout: dict[c.Identifier, Position] = Field(max_length=c.MAX_NODES)
    slots: list[Slot] = Field(max_length=c.MAX_NODES)


class PreviewTemplate(c.Contract):
    template: Template


class InstallTemplate(Command):
    name: str = Field(min_length=1, max_length=128, pattern=r"^[^\x00-\x1f]+$")
    template: Template
    bindings: dict[c.Identifier, str] = Field(default_factory=dict, max_length=c.MAX_NODES)


def pack(graph: c.Graph, layout: Document) -> Document:
    validate_graph(graph)
    connected(graph)
    names = {node.id: f"n{i}" for i, node in enumerate(graph.nodes, 1)}

    def endpoint(value: str) -> str:
        node, port = value.split(".")
        return f"{names[node]}.{port}"

    nodes = []
    slots = []
    for node in graph.nodes:
        key = names[node.id]
        if kind := READERS.get(node.type):
            slots.append(Slot(id=key, kind=kind, required=node.version >= 2))
            nodes.append(node.model_copy(update={"id": key, "config": {}}))
        else:
            if REGISTRY[node.type, node.version].config not in PORTABLE:
                raise InvalidGraph("unsupported_template", "Configuration cannot be shared")
            nodes.append(node.model_copy(update={"id": key}))
    edges = [{"from": endpoint(edge.source), "to": endpoint(edge.target)} for edge in graph.edges]
    template = Template.model_validate(
        {
            "version": 1,
            "graph": {"schemaVersion": 1, "nodes": nodes, "edges": edges},
            "layout": {names[key]: pos for key, pos in layout.items() if key in names},
            "slots": slots,
        }
    )
    return template.model_dump(mode="json", by_alias=True)


def export_template(store: Store, version_id: UUID) -> Document:
    version = store.version(version_id)
    return pack(c.Graph.model_validate(version["graph"]), version["layout"])


def _resolve(template: Template, bindings: dict[str, str]) -> c.Graph:
    nodes = []
    for node in template.graph.nodes:
        kind = READERS.get(node.type)
        if not kind:
            nodes.append(node)
            continue
        ref = bindings.get(node.id, f"demo-{kind}")
        version = 2 if node.version == 1 and node.id in bindings else node.version
        nodes.append(node.model_copy(update={"version": version, "config": {"sourceRef": ref}}))
    return template.graph.model_copy(update={"nodes": nodes})


def preview_template(body: PreviewTemplate) -> Document:
    template = body.template
    placeholders = {
        node.id: str(UUID(int=0))
        for node in template.graph.nodes
        if node.type in READERS and node.version >= 2
    }
    canonical = pack(_resolve(template, placeholders), template.layout)
    if canonical != template.model_dump(mode="json", by_alias=True):
        raise InvalidGraph("invalid_template", "Use canonical node IDs and empty source slots")
    return canonical


def install_template(store: Store, body: InstallTemplate) -> Document:
    def create() -> Document:
        template = body.template
        preview_template(PreviewTemplate(template=template))
        if body.bindings or any(slot.required for slot in template.slots):
            if set(body.bindings) != {slot.id for slot in template.slots}:
                raise InvalidGraph("invalid_bindings", "Select one local source per slot")
        graph = _resolve(template, body.bindings)
        validate_graph(graph)
        Sources(store).validate(graph)
        return store.create(
            CreateWorkflow(
                name=body.name,
                idempotency_key=body.idempotency_key,
                graph=graph,
                layout=template.layout,
            )
        )

    return store.once("install_template", body, create)
