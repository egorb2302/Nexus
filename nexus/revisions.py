import hashlib
import json
from datetime import date, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi.encoders import jsonable_encoder
from pydantic import Field, FiniteFloat

from .contracts import Contract, Graph, Identifier, Positive
from .demo import MONDAY, WEEK_ID, RecordedModel, synthetic_day
from .registry import Catalog
from .validation import InvalidGraph, draft_types
from .wallclock import resolve, zone

type Document = dict[str, Any]
type Key = Annotated[str, Field(pattern=r"^[a-zA-Z0-9._:-]{1,128}$")]


class Position(Contract):
    x: FiniteFloat
    y: FiniteFloat


class Command(Contract):
    idempotency_key: Key


class SampleDay(Command):
    day: str = Field(default="2026-01-06", pattern=r"^2026-01-(0[5-9]|1[01])$")


class CreateWorkflow(Command):
    name: str = Field(min_length=1, max_length=128, pattern=r"^[^\x00-\x1f]+$")
    graph: Graph
    layout: dict[Identifier, Position] = Field(default_factory=dict)


class Publish(Command):
    expected_revision: Positive


class SaveDraft(Publish):
    graph: Graph
    layout: dict[Identifier, Position] | None = None


class DemoRef(Contract):
    dataset: Literal["synthetic-2026-W02-v1"]
    day: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    unavailable: Literal["notes", "calendar"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class ConnectedRef(Contract):
    dataset: Literal["connected"]
    day: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


class WeeklyRef(Contract):
    dataset: Literal["synthetic-weekly-v1"]
    day: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


type ClockTime = Annotated[str, Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")]
type ZoneName = Annotated[str, Field(min_length=1, max_length=128)]


class ManualTrigger(Contract):
    timezone: ZoneName
    local_time: ClockTime


class ConnectSource(Command):
    kind: Literal["notes", "calendar"]
    files: list[Identifier] = Field(min_length=1, max_length=16)


class ModelOptions(Contract):
    profile: Literal["demo", "live"] = "demo"
    scenario: Literal["normal", "repair", "invalid", "unavailable", "transient"] = "normal"
    max_calls: int = Field(default=5, ge=1, le=5)
    max_step_calls: int = Field(default=3, ge=1, le=3)
    max_cost_micros: int | None = Field(default=None, ge=0, le=1_000_000_000)
    max_elapsed_seconds: int = Field(default=300, ge=1, le=3600)


class StartRun(Command):
    trigger: ManualTrigger | None = Field(default=None, exclude_if=lambda value: value is None)
    model: ModelOptions | None = Field(default=None, exclude_if=lambda value: value is None)
    dispatch: Literal["manual", "background"] = Field(
        default="manual", exclude_if=lambda value: value == "manual"
    )
    mode: Literal["dry_run", "local"]
    input_refs: list[DemoRef | ConnectedRef | WeeklyRef] = Field(min_length=1, max_length=1)


def digest(value: Document) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def draft_data(graph: Graph, layout: Document) -> Document:
    nodes = draft_types(graph)
    for node in layout:
        if node not in nodes:
            raise InvalidGraph("unknown_node", "Unknown node in layout", node)
    return {"graph": graph.model_dump(by_alias=True, mode="json"), "layout": layout}


def contracts_for(graph: Graph, catalog: Catalog) -> Document:
    used = {(node.type, node.version) for node in graph.nodes}
    nodes = [s for s in catalog.nodes if (s.type, s.version) in used]
    payloads = {p.data_type for s in nodes for p in (*s.input_ports, *s.output_ports)}
    return {
        "nodes": {f"{s.type}@{s.version}": s.model_dump(mode="json") for s in nodes},
        "data_types": {key: catalog.data_types[key] for key in payloads},
        "model_revision": RecordedModel.revision,
    }


def execution_digest(graph: Document, contracts: Document) -> str:
    canonical = {
        "schemaVersion": graph["schemaVersion"],
        "nodes": sorted(graph["nodes"], key=lambda n: n["id"]),
        "edges": sorted(graph["edges"], key=lambda edge: (edge["from"], edge["to"])),
        "contracts": contracts,
    }
    return digest(canonical)


def capture(ref: DemoRef) -> Document:
    try:
        snapshot = synthetic_day(date.fromisoformat(ref.day))
    except ValueError:
        raise InvalidGraph("unavailable_input", "Day outside the demo week") from None
    data = {"dataset": WEEK_ID, "day": ref.day, **jsonable_encoder(snapshot)}
    if ref.unavailable:
        data["unavailable"] = ref.unavailable
        data.pop("meetings" if ref.unavailable == "calendar" else "notes")
    return data


def weekly(day: date, timezone: str) -> Document:
    tz = zone(timezone)
    template = MONDAY + timedelta(days=day.weekday())
    data = capture(DemoRef(dataset="synthetic-2026-W02-v1", day=str(template)))
    monday = day - timedelta(days=day.weekday())
    for collection, field in (("notes", "waiting_since"), ("meetings", "starts_at")):
        for item in data[collection]:
            original = datetime.fromisoformat(item[field])
            local_day = original.date() + (day - template)
            item[field] = resolve(local_day, original.strftime("%H:%M"), tz).isoformat()
            ref = item["source_ref"]
            ref["source_id"] = f"{ref['source_id']}/{timezone}/{monday}"
            if field == "starts_at":
                ref["item_id"] = str(day)
    return {
        **data,
        "dataset": "synthetic-weekly-v1",
        "day": str(day),
        "template_day": str(template),
    }


def differences(left: Document, right: Document) -> Document:
    before = {node["id"]: node for node in left["graph"]["nodes"]}
    after = {node["id"]: node for node in right["graph"]["nodes"]}
    old_edges = {(e["from"], e["to"]) for e in left["graph"]["edges"]}
    new_edges = {(e["from"], e["to"]) for e in right["graph"]["edges"]}
    return {
        "from_version": left["id"],
        "to_version": right["id"],
        "execution_changed": left["digest"] != right["digest"],
        "contracts_changed": left["contracts"] != right["contracts"],
        "nodes_added": sorted(after.keys() - before.keys()),
        "nodes_removed": sorted(before.keys() - after.keys()),
        "nodes_changed": sorted(n for n in before.keys() & after.keys() if before[n] != after[n]),
        "edges_added": sorted(new_edges - old_edges),
        "edges_removed": sorted(old_edges - new_edges),
        "layout_changed": left["layout"] != right["layout"],
    }
