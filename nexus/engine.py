import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Literal

from .contracts import Graph, Node
from .demo import RecordedModel
from .registry import REGISTRY
from .revisions import Document, digest
from .validation import validate_graph

type StepStatus = Literal["succeeded", "skipped", "blocked", "failed", "partial"]


@dataclass(frozen=True)
class Outcome:
    status: StepStatus
    port: str | None = None
    output: Any = None
    error_code: str | None = None
    warnings: tuple[str, ...] = ()
    narrative: str | None = None


type ModelStep = Callable[[Node, Document, Outcome], Outcome]


@dataclass(frozen=True)
class Step:
    node_id: str
    input_digest: str
    result: Outcome


@dataclass(frozen=True)
class Plan:
    order: list[str]
    nodes: dict[str, Node]
    incoming: dict[str, dict[str, tuple[str, str]]]

    @classmethod
    def build(cls, graph: Graph) -> Plan:
        order = validate_graph(graph)
        incoming: dict[str, dict[str, tuple[str, str]]] = {name: {} for name in order}
        for edge in graph.edges:
            parent, source = edge.source.split(".")
            child, target = edge.target.split(".")
            incoming[child][target] = (parent, source)
        return cls(order, {n.id: n for n in graph.nodes}, incoming)


def unique(items: list[Document], *, generated_titles: bool = False) -> list[Document]:
    seen: dict[tuple[str, str, int], Document] = {}
    for item in items:
        ref = item["source_ref"]
        key = (ref["source_id"], ref["item_id"], ref["revision"])
        original = seen.setdefault(key, item)
        if generated_titles and original != item:
            original = {**original, "title": item["title"]}
        if original != item:
            raise ValueError("conflicting_source_revision")
    return list(seen.values())


def active_notes(snapshot: Document) -> list[Document]:
    if snapshot.get("unavailable") == "notes":
        raise ValueError("notes_unavailable")
    return list(snapshot["notes"])


def extract(notes: list[Document], limit: int, *, connected: bool = False) -> list[Document]:
    model = RecordedModel()
    tasks = []
    for note in unique(notes):
        if note["status"] == "done":
            continue
        tasks.append(
            {
                "title": note["text"].splitlines()[0].lstrip("# ").strip() or note["text"]
                if connected
                else model.title(note["text"]),
                "status": note["status"],
                "waiting_since": note["waiting_since"],
                "due_at": note.get("due_at"),
                "source_ref": note["source_ref"],
                "confidence_basis": "explicit_status",
            }
        )
        if len(tasks) == limit:
            break
    return tasks


def standup(notes: list[Document], now: datetime) -> list[Document]:
    facts = []
    for note in unique(notes):
        if datetime.fromisoformat(note["waiting_since"]) > now:
            continue
        headline = note["text"].splitlines()[0].lstrip("# ").strip()
        label, separator, value = headline.partition(":")
        status = note["status"]
        if status == "waiting" and label.casefold() == "plan" and separator:
            status = "open"
        if (
            separator
            and label.casefold() == {"done": "done", "waiting": "blocker", "open": "plan"}[status]
        ):
            headline = value.strip()
        if status == "done":
            stamp, _, headline = headline.partition(" ")
            try:
                completed = datetime.fromisoformat(stamp)
            except ValueError:
                continue
            if completed.tzinfo is None or not now - timedelta(days=1) < completed <= now:
                continue
            headline = headline.strip()
        if not headline:
            continue
        facts.append(
            {
                "source_ref": note["source_ref"],
                "title": headline,
                "status": status,
                "waiting_since": note["waiting_since"] if status == "waiting" else None,
                "confidence_basis": "explicit_plan" if status == "open" else "explicit_status",
            }
        )
    order = {"done": 0, "waiting": 1, "open": 2}
    return sorted(facts, key=lambda fact: order[fact["status"]])


def priority(task: Document) -> tuple[Any, ...]:
    ref = task["source_ref"]
    return (
        task.get("due_at") is None,
        datetime.fromisoformat(task["due_at"]) if task.get("due_at") else None,
        task.get("waiting_since") is None,
        datetime.fromisoformat(task["waiting_since"]) if task.get("waiting_since") else None,
        ref["source_id"],
        ref["item_id"],
        ref["revision"],
    )


def handle(node: Node, inputs: Document, snapshot: Document, run_id: str) -> tuple[str, Any]:
    now = datetime.fromisoformat(
        snapshot.get("trigger", {}).get("occurred_at", f"{snapshot['day']}T09:00:00Z")
    )
    config: Document = node.config
    match node.type:
        case "manual":
            return "out", active_notes(snapshot)
        case "schedule":
            return "out", {"occurred_at": now.isoformat()}
        case "read_notes":
            notes = active_notes(snapshot)
            if node.version == 2:
                notes = [{k: v for k, v in n.items() if k != "due_at"} for n in notes]
            return "notes", notes
        case "read_calendar":
            if snapshot.get("unavailable") == "calendar":
                raise ValueError("calendar_unavailable")
            return "events", snapshot["meetings"]
        case "extract_tasks":
            return "tasks", extract(
                inputs["notes"],
                config["maxItems"],
                connected=snapshot.get("dataset") == "connected",
            )
        case "filter_waiting":
            return "tasks", [
                task
                for task in inputs["tasks"]
                if task["status"] == "waiting"
                and task.get("waiting_since")
                and (now - datetime.fromisoformat(task["waiting_since"])).total_seconds()
                > config["hours"] * 3600
            ]
        case "condition":
            return "yes" if len(inputs["tasks"]) >= config["count"] else "no", inputs["tasks"]
        case "join":
            return "tasks", unique(
                inputs.get("left", []) + inputs.get("right", []), generated_titles=True
            )
        case "merge":
            return "input", {"tasks": inputs["tasks"], "events": inputs["events"]}
        case "deduplicate":
            return "input", {key: unique(items) for key, items in inputs["input"].items()}
        case "standup":
            return "brief", {
                "as_of": now.isoformat(),
                "tasks": standup(inputs["notes"], now),
                "events": [],
            }
        case "compose_brief":
            data = inputs.get("input", inputs)
            tasks = unique(data["tasks"])
            events = data.get("events", [])
            if node.version == 2:
                tasks.sort(key=priority)
                events = unique(events)
            return "brief", {
                "as_of": now.isoformat(),
                "tasks": tasks[: config["limit"]],
                "events": sorted(
                    events, key=lambda event: datetime.fromisoformat(event["starts_at"])
                ),
            }
        case "inbox":
            prefix = "local" if snapshot.get("local_inbox") else "dry-run"
            return "saved", {"item_id": f"{prefix}/{run_id}/{node.id}"}
        case _:
            raise ValueError("unsupported_handler")


def evaluate(
    node: Node,
    sources: dict[str, tuple[str, str]],
    previous: dict[str, Outcome],
    snapshot: Document,
    run_id: str,
    model: ModelStep | None = None,
) -> Outcome:
    inputs: Document = {}
    warnings = []
    skipped = 0
    for target, (parent, port) in sorted(sources.items()):
        upstream = previous[parent]
        if upstream.status in ("failed", "blocked"):
            if (
                node.type == "merge"
                and node.version == 2
                and target == "events"
                and node.config["onCalendarError"] == "partial"
                and upstream.error_code == "calendar_unavailable"
            ):
                inputs[target] = []
                warnings.append(f"{parent}:calendar_unavailable")
                continue
            return Outcome("blocked", error_code="required_input_failed")
        if upstream.status == "skipped" or upstream.port != port:
            skipped += 1
        else:
            inputs[target] = upstream.output
    if skipped and not inputs:
        return Outcome("skipped")
    if skipped and node.type != "join":
        return Outcome("blocked", error_code="required_input_skipped")
    try:
        if node.type == "extract_tasks" and model is not None:
            port_name = "tasks"
            value = extract(
                inputs["notes"],
                len(inputs["notes"]),
                connected=snapshot.get("dataset") == "connected",
            )
        else:
            port_name, value = handle(node, inputs, snapshot, run_id)
        spec = REGISTRY[node.type, node.version]
        payload = next(p.payload for p in spec.outputs if p.name == port_name)
        output = payload.model_validate_json(json.dumps(value)).model_dump(mode="json")
    except (ValueError, KeyError, TypeError, OverflowError) as error:
        known = {"notes_unavailable", "calendar_unavailable", "conflicting_source_revision"}
        code = str(error) if str(error) in known else "invalid_step_data"
        return Outcome("failed", error_code=code)
    result = Outcome(
        "partial" if warnings else "succeeded", port_name, output, warnings=tuple(warnings)
    )
    if model is not None and spec.effect == "model":
        result = model(node, inputs, result)
        if node.type == "extract_tasks" and result.port == "tasks":
            config: Document = node.config
            return replace(result, output=result.output[: config["maxItems"]])
    return result


@dataclass(frozen=True)
class Work:
    plan: Plan
    previous: dict[str, Outcome]
    run: Document
    node_id: str
    input_digest: str
    model: ModelStep | None = None

    def evaluate(self) -> Outcome:
        return evaluate(
            self.plan.nodes[self.node_id],
            self.plan.incoming[self.node_id],
            self.previous,
            self.run["snapshot"],
            str(self.run["run_id"]),
            self.model,
        )


def prepare_step(plan: Plan, previous: dict[str, Outcome], run: Document) -> Work:
    node_id = next(name for name in plan.order if name not in previous)
    sources = plan.incoming[node_id]
    fingerprint = digest(
        {
            "version": run["digest"],
            "snapshot": run["input_digest"],
            "node": node_id,
            "inputs": {
                target: [
                    parent,
                    port,
                    previous[parent].status,
                    previous[parent].port,
                    previous[parent].output,
                ]
                for target, (parent, port) in sources.items()
            },
        }
    )
    return Work(plan, previous, run, node_id, fingerprint)


def next_step(plan: Plan, previous: dict[str, Outcome], run: Document) -> Step:
    work = prepare_step(plan, previous, run)
    return Step(work.node_id, work.input_digest, work.evaluate())


def run_status(plan: Plan, outcomes: dict[str, Outcome]) -> str:
    if len(outcomes) < len(plan.order):
        return "running"
    handled = {
        plan.incoming[node]["events"][0]
        for node, result in outcomes.items()
        if result.status == "partial" and plan.nodes[node].type == "merge"
    }
    for node, result in outcomes.items():
        if result.status == "blocked" or (result.status == "failed" and node not in handled):
            return "failed"
    return "partial" if any(r.status == "partial" for r in outcomes.values()) else "succeeded"
