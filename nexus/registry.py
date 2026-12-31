from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Literal

from pydantic import BaseModel

from . import contracts as c

type Effect = Literal["pure", "source_read", "model", "inbox_write"]


@dataclass(frozen=True)
class Port:
    name: str
    payload: type[BaseModel]


@dataclass(frozen=True)
class NodeType:
    name: str
    config: type[c.Contract]
    inputs: tuple[Port, ...]
    outputs: tuple[Port, ...]
    version: int = 1
    trigger: bool = False
    exactly_one_input: bool = False
    scopes: tuple[str, ...] = ()
    effect: Effect = "pure"


TYPES = (
    NodeType("manual", c.ManualConfig, (), (Port("out", c.NoteList),), trigger=True),
    NodeType("schedule", c.EmptyConfig, (), (Port("out", c.TriggerEvent),), trigger=True),
    NodeType(
        "read_notes",
        c.ReadNotesConfig,
        (Port("trigger", c.TriggerEvent),),
        (Port("notes", c.NoteList),),
        scopes=("notes:read",),
        effect="source_read",
    ),
    NodeType(
        "read_calendar",
        c.ReadCalendarConfig,
        (Port("trigger", c.TriggerEvent),),
        (Port("events", c.EventList),),
        scopes=("calendar:read",),
        effect="source_read",
    ),
    NodeType(
        "read_notes",
        c.ConnectedConfig,
        (Port("trigger", c.TriggerEvent),),
        (Port("notes", c.NoteList),),
        scopes=("notes:read",),
        effect="source_read",
        version=2,
    ),
    NodeType(
        "read_calendar",
        c.ConnectedConfig,
        (Port("trigger", c.TriggerEvent),),
        (Port("events", c.EventList),),
        scopes=("calendar:read",),
        effect="source_read",
        version=2,
    ),
    NodeType(
        "extract_tasks",
        c.ExtractConfig,
        (Port("notes", c.NoteList),),
        (Port("tasks", c.TaskList),),
        scopes=("model:invoke",),
        effect="model",
    ),
    NodeType(
        "read_notes",
        c.ConnectedConfig,
        (Port("trigger", c.TriggerEvent),),
        (Port("notes", c.DatedNoteList),),
        scopes=("notes:read",),
        effect="source_read",
        version=3,
    ),
    NodeType(
        "extract_tasks",
        c.ExtractConfig,
        (Port("notes", c.DatedNoteList),),
        (Port("tasks", c.TaskList),),
        scopes=("model:invoke",),
        effect="model",
        version=2,
    ),
    NodeType(
        "filter_waiting",
        c.FilterConfig,
        (Port("tasks", c.TaskList),),
        (Port("tasks", c.TaskList),),
    ),
    NodeType(
        "condition",
        c.ConditionConfig,
        (Port("tasks", c.TaskList),),
        (Port("yes", c.TaskList), Port("no", c.TaskList)),
    ),
    NodeType(
        "join",
        c.EmptyConfig,
        (Port("left", c.TaskList), Port("right", c.TaskList)),
        (Port("tasks", c.TaskList),),
    ),
    NodeType(
        "merge",
        c.EmptyConfig,
        (Port("tasks", c.TaskList), Port("events", c.EventList)),
        (Port("input", c.BriefInput),),
    ),
    NodeType(
        "merge",
        c.PartialMergeConfig,
        (Port("tasks", c.TaskList), Port("events", c.EventList)),
        (Port("input", c.BriefInput),),
        version=2,
    ),
    NodeType(
        "deduplicate",
        c.EmptyConfig,
        (Port("input", c.BriefInput),),
        (Port("input", c.BriefInput),),
    ),
    NodeType(
        "compose_brief",
        c.ComposeConfig,
        (Port("tasks", c.TaskList), Port("input", c.BriefInput)),
        (Port("brief", c.Brief),),
        exactly_one_input=True,
        scopes=("model:invoke",),
        effect="model",
    ),
    NodeType(
        "compose_brief",
        c.ComposeConfig,
        (Port("tasks", c.TaskList), Port("input", c.BriefInput)),
        (Port("brief", c.Brief),),
        exactly_one_input=True,
        scopes=("model:invoke",),
        effect="model",
        version=2,
    ),
    NodeType(
        "standup",
        c.EmptyConfig,
        (Port("notes", c.NoteList),),
        (Port("brief", c.Brief),),
    ),
    NodeType(
        "inbox",
        c.EmptyConfig,
        (Port("item", c.Brief),),
        (Port("saved", c.SavedBrief),),
        scopes=("inbox:write",),
        effect="inbox_write",
    ),
)
REGISTRY = MappingProxyType({(node.name, node.version): node for node in TYPES})
KNOWN_TYPES = frozenset(node.name for node in TYPES)


class PortSchema(c.Contract):
    name: str
    data_type: str


class RetryPolicy(c.Contract):
    max_retries: int
    transient_only: bool = True


class NodeSchema(c.Contract):
    type: str
    version: int
    trigger: bool
    config_schema: dict[str, Any]
    input_ports: list[PortSchema]
    output_ports: list[PortSchema]
    input_rule: Literal["all", "exactly_one"]
    required_scopes: list[str]
    effect_class: Effect
    timeout_seconds: int
    retry_policy: RetryPolicy
    estimated_model_calls: int


class Catalog(c.Contract):
    schemaVersion: int
    max_nodes: int
    max_branches: int
    nodes: list[NodeSchema]
    data_types: dict[str, dict[str, Any]]


def describe(ports: tuple[Port, ...]) -> list[PortSchema]:
    return [PortSchema(name=p.name, data_type=p.payload.__name__) for p in ports]


def catalog() -> Catalog:
    nodes = []
    schemas = {}
    for spec in REGISTRY.values():
        for port in (*spec.inputs, *spec.outputs):
            schemas[port.payload.__name__] = port.payload.model_json_schema()
        model = spec.effect == "model"
        nodes.append(
            NodeSchema(
                type=spec.name,
                version=spec.version,
                trigger=spec.trigger,
                config_schema=spec.config.model_json_schema(),
                input_ports=describe(spec.inputs),
                output_ports=describe(spec.outputs),
                input_rule="exactly_one" if spec.exactly_one_input else "all",
                required_scopes=list(spec.scopes),
                effect_class=spec.effect,
                timeout_seconds=60 if model else 10,
                retry_policy=RetryPolicy(max_retries=0 if spec.effect == "pure" else 2),
                estimated_model_calls=int(model),
            )
        )
    return Catalog(
        schemaVersion=1,
        max_nodes=c.MAX_NODES,
        max_branches=c.MAX_BRANCHES,
        nodes=nodes,
        data_types=schemas,
    )
