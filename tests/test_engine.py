import json
from pathlib import Path

import pytest

from nexus.contracts import Graph
from nexus.demo import WEEK_ID
from nexus.engine import Outcome, Plan, evaluate, next_step, run_status, unique
from nexus.revisions import DemoRef, Document, capture
from nexus.validation import InvalidGraph


def example(name: str) -> Document:
    data: Document = json.loads(Path(f"examples/{name}.json").read_text(encoding="utf-8"))
    return data


def execute(graph: Document, day: str = "2026-01-06") -> dict[str, Outcome]:
    plan = Plan.build(Graph.model_validate(graph))
    run = dict(
        run_id="demo",
        snapshot=capture(DemoRef.model_validate({"dataset": WEEK_ID, "day": day})),
        digest="version",
        input_digest="input",
    )
    results: dict[str, Outcome] = {}
    for expected in plan.order:
        step = next_step(plan, results, run)
        assert step.node_id == expected
        results[step.node_id] = step.result
    assert run_status(plan, results) == "succeeded"
    return results


def test_diamond_waits_and_merges_in_port_order() -> None:
    graph = example("branch")
    del graph["nodes"][2]
    graph["edges"].pop(1)
    for edge in graph["edges"][1:3]:
        edge["from"] = "extract.tasks"
    first = execute(graph)
    graph["nodes"].reverse()
    graph["edges"].reverse()
    second = execute(graph)
    assert list(first.items()) == list(second.items())
    assert first["many"].status == first["few"].status == "succeeded"
    assert list(first).index("combine") > max(list(first).index(n) for n in ("many", "few"))
    assert [t["source_ref"]["item_id"] for t in first["combine"].output] == ["A", "B"]


@pytest.mark.parametrize(
    ("day", "port", "disabled"),
    [("2026-01-06", "yes", "few"), ("2026-01-11", "no", "many")],
)
def test_selected_port(day: str, port: str, disabled: str) -> None:
    results = execute(example("branch"), day)
    assert results["choose"].port == port
    assert results[disabled] == Outcome("skipped")
    assert results["combine"].status == "succeeded"
    assert len(results["combine"].output) == int(port == "yes")


def test_skipped_required_port_blocks_merge() -> None:
    plan = Plan.build(Graph.model_validate(example("morning")))
    step = evaluate(
        plan.nodes["join"],
        plan.incoming["join"],
        {"calendar": Outcome("succeeded", "events", []), "waiting": Outcome("skipped")},
        {},
        "demo",
    )
    assert step == Outcome("blocked", error_code="required_input_skipped")


def test_cycle_rejected_before_start() -> None:
    graph = example("branch")
    graph["edges"][2]["from"] = "combine.tasks"
    with pytest.raises(InvalidGraph) as error:
        Plan.build(Graph.model_validate(graph))
    assert error.value.code == "cycle"


def test_revisions_and_deduplication() -> None:
    first: Document = {
        "source_ref": {"source_id": "notes", "item_id": "A", "revision": 1},
        "title": "X",
    }
    second = {**first, "source_ref": {**first["source_ref"], "revision": 2}}
    assert unique([first, first, second]) == [first, second]
    with pytest.raises(ValueError, match="conflicting_source_revision"):
        unique([first, {**first, "title": "Y"}])
    with pytest.raises(ValueError, match="conflicting_source_revision"):
        unique(
            [{**first, "status": "waiting"}, {**first, "title": "Y", "status": "done"}],
            generated_titles=True,
        )


def test_no_arbitrary_condition() -> None:
    graph = example("branch")
    graph["nodes"][2]["config"]["operator"] = "custom_expression"
    with pytest.raises(InvalidGraph) as error:
        Plan.build(Graph.model_validate(graph))
    assert error.value.code == "invalid_config"


def test_distinct_tasks_get_the_extraction_budget() -> None:
    graph = example("morning")
    graph["nodes"][3]["config"]["maxItems"] = 2
    graph["nodes"][4]["config"]["hours"] = 24
    brief = execute(graph)["brief"].output
    assert [task["source_ref"]["item_id"] for task in brief["tasks"]] == ["A", "B"]
