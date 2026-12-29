import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import UUID, uuid4

import httpx
import pytest
from alembic import command as migrations
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from nexus import models
from nexus.budget import Limit, reserve_call
from nexus.database import DEMO_SPACE, database
from nexus.delivery import finish
from nexus.demo import WEEK_ID
from nexus.revisions import Document
from nexus.storage import Store
from nexus.worker import deliver

from .test_execution import command, request
from .test_queue import expire, pending, take


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_QUEUE", "1")
    monkeypatch.delenv("NEXUS_OLLAMA_MODEL", raising=False)
    monkeypatch.delenv("NEXUS_CALL_MICROS", raising=False)


def create(
    model: Document, *, background: bool = False, status: int = 202, fork: bool = False
) -> str:
    graph = json.loads(Path("examples/morning.json").read_text())
    if fork:
        graph = json.loads(Path("examples/brief.json").read_text())
        graph["nodes"].append({**graph["nodes"][1], "id": "other"})
        graph["nodes"].append({"id": "join", "type": "join", "version": 1, "config": {}})
        graph["edges"][1]["from"] = "join.tasks"
        graph["edges"].append({"from": "start.out", "to": "other.notes"})
        graph["edges"].extend(
            [
                {"from": "extract.tasks", "to": "join.left"},
                {"from": "other.tasks", "to": "join.right"},
            ]
        )
    draft = request(
        "workflows", dict(idempotency_key=uuid4().hex, name="Models", graph=graph), 201
    ).json()
    version = request(
        f"workflows/{draft['id']}/publish",
        dict(idempotency_key="publish", expected_revision=1),
        201,
    ).json()
    body = dict(
        mode="dry_run",
        model=model,
        idempotency_key="start",
        dispatch="background" if background else "manual",
        input_refs=[{"dataset": WEEK_ID, "day": "2026-01-06"}],
    )
    start = f"versions/{version['id']}/runs"
    receipt = request(start, body, status).json()
    if status != 202:
        return str(receipt["code"])
    assert request(start, body, status).json() == receipt
    return f"runs/{receipt['run_id']}"


@pytest.mark.parametrize(
    ("scenario", "expected", "outcomes"),
    [
        ("normal", "succeeded", ["ok", "ok"]),
        ("repair", "succeeded", ["invalid_response", "ok", "ok"]),
        ("invalid", "partial", ["invalid_response", "invalid_response", "ok"]),
        ("transient", "succeeded", ["transient_failure", "ok", "ok"]),
        ("unavailable", "partial", ["model_unavailable", "model_unavailable"]),
    ],
)
def test_controlled_outcomes(scenario: str, expected: str, outcomes: list[str]) -> None:
    path = create({"scenario": scenario})
    assert command(path, "execute") == expected
    assert command(path, "execute") == expected
    usage = request(f"{path}/usage").json()
    assert [r["outcome"] for r in usage["calls"]] == outcomes
    assert all(r["simulated"] for r in usage["calls"])
    assert usage["totals"]["model_calls"] == len(outcomes)
    assert usage["totals"]["provider_calls"] == usage["totals"]["cost_estimate_micros"] == 0
    assert usage["model"]["max_calls"] == 5
    assert usage["model"]["max_tool_calls"] == 10
    assert "checklist" not in str(usage) and "Design review" not in str(usage)
    rows = request(f"{path}/steps").json()
    assert sum(row["usage"]["model_calls"] for row in rows) == len(outcomes)
    assert rows[-2]["output"]["tasks"][0]["source_ref"]["item_id"] == "A"
    assert rows[-2]["output"]["events"][0]["title"] == "Design review"
    if expected == "partial":
        assert request(path).json()["warnings"]
    if scenario == "invalid":
        assert [r["purpose"] for r in usage["calls"]] == ["initial", "repair", "initial"]
        assert rows[3]["warnings"] == ["extract:invalid_response"]


def test_parallel_last_slot() -> None:
    path = create({"max_calls": 1}, fork=True)
    assert command(path, "step") == "running"
    run = UUID(path.split("/")[1])
    gate = Barrier(2, timeout=10)

    def spend(node: str) -> str:
        with database().begin() as conn:
            gate.wait()
            try:
                reserve_call(conn, DEMO_SPACE, run, node, "f" * 64, "initial", None)
                return "reserved"
            except Limit as error:
                return str(error)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(spend, ["extract", "other"]))
    assert sorted(results) == ["model_call_limit", "reserved"]
    usage = request(f"{path}/usage").json()
    assert usage["totals"]["model_calls"] == 1
    assert usage["calls"][0]["outcome"] == "unconfirmed"
    assert command(path, "cancel") == "cancelled"


def test_join_keeps_left_title_for_same_revision(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_OLLAMA_MODEL", "fixture")
    path = create({"profile": "live"}, background=True, fork=True)
    answers = iter(
        [
            '{"tasks":[{"index":0,"title":"Review"},{"index":1,"title":"Approve"}]}',
            '{"tasks":[{"index":0,"title":"Check"},{"index":1,"title":"Confirm"}]}',
            '{"summary":"Two tasks"}',
        ]
    )

    def fixture(model: str, prompt: str, schema: Document, timeout: float) -> models.Reply:
        return models.Reply(next(answers), 12, 4)

    monkeypatch.setattr(models, "generate", fixture)
    for _ in range(6):
        deliver(str(pending(path)))
    assert request(path).json()["status"] == "succeeded"
    tasks = request(f"{path}/inbox").json()[0]["brief"]["tasks"]
    assert [t["title"] for t in tasks] == ["Review", "Approve"]
    assert [t["source_ref"]["item_id"] for t in tasks] == ["A", "B"]


@pytest.mark.parametrize(
    ("settings", "reason"),
    [
        ({"max_calls": 1}, "model_call_limit"),
        ({"max_step_calls": 1, "scenario": "invalid"}, "step_call_limit"),
    ],
)
def test_limit_stops_branch(settings: Document, reason: str) -> None:
    path = create(settings)
    assert command(path, "execute") == "failed"
    assert request(path).json()["error_code"] == reason
    assert len(request(f"{path}/usage").json()["calls"]) == 1
    assert request(f"{path}/steps").json()[-1]["status"] == "blocked"


def test_elapsed_limit_and_history() -> None:
    path = create({"max_elapsed_seconds": 1})
    with database().connect() as conn:
        conn.execute(text("SELECT pg_sleep(1.05)"))
    assert command(path, "execute") == "failed"
    assert request(path).json()["error_code"] == "time_limit"
    assert not request(f"{path}/usage").json()["calls"]
    with pytest.raises(DBAPIError, match="Cannot remove model policy"):
        migrations.downgrade(Config("alembic.ini"), "0005")


def test_lost_worker_keeps_charge() -> None:
    path = create({"max_calls": 1}, background=True)
    for _ in range(3):
        deliver(str(pending(path)))
    task = pending(path)
    first = take(task)
    assert first.work.node_id == "extract"
    assert first.work.evaluate().status == "succeeded"
    expire(first)
    assert first.work.evaluate().error_code == "attempt_inactive"
    deliver(str(task))
    assert request(f"{path}/steps").json()[-1]["error_code"] == "model_call_limit"
    assert len(request(f"{path}/usage").json()["calls"]) == 1
    assert command(path, "cancel") == "cancelled"


@pytest.mark.parametrize("revision", ["PROMPT_REVISION", "SCHEMA_REVISION"])
def test_worker_honors_frozen_contract(monkeypatch: pytest.MonkeyPatch, revision: str) -> None:
    path = create({}, background=True)
    monkeypatch.setattr(models, revision, "different", raising=False)
    for _ in range(9):
        deliver(str(pending(path)))
    assert request(path).json()["status"] == "partial"
    assert request(path).json()["warnings"][0] == "extract:model_revision_unavailable"
    assert not request(f"{path}/usage").json()["calls"]


def test_live_gates_and_price(monkeypatch: pytest.MonkeyPatch) -> None:
    assert not request("model-profiles").json()["profiles"]["live"]["enabled"]
    assert create({"profile": "live"}, background=True, status=409) == "model_disabled"
    monkeypatch.setenv("NEXUS_OLLAMA_MODEL", "fixture")
    settings = {"profile": "live", "max_cost_micros": 10}
    assert create(settings, background=True, status=422) == "price_unknown"
    monkeypatch.setenv("NEXUS_CALL_MICROS", "11")
    assert create(settings, background=True, status=422) == "cost_limit"
    monkeypatch.setenv("NEXUS_CALL_MICROS", "6")
    assert create(settings, status=422) == "live_requires_worker"
    path = create(settings, background=True)
    prompts: list[str] = []

    def fixture(model: str, prompt: str, schema: Document, timeout: float) -> models.Reply:
        prompts.append(prompt)
        return models.Reply(
            '{"tasks":[{"index":0,"title":"Review"},{"index":1,"title":"Confirm"}]}', 21, 10
        )

    monkeypatch.setattr(models, "generate", fixture)
    for _ in range(9):
        deliver(str(pending(path)))
    assert request(path).json()["error_code"] == "cost_limit"
    assert len(prompts) == 1 and "checklist" in prompts[0]
    assert "source_ref" not in prompts[0] and "Design review" not in prompts[0]
    monkeypatch.delenv("NEXUS_OLLAMA_MODEL")
    usage = request(f"{path}/usage").json()
    assert usage["totals"]["tokens"] == 31 and usage["totals"]["cost_estimate_micros"] == 6
    assert "checklist" not in str(usage) and "Confirm" not in str(usage)
    assert request(f"{path}/steps").json()[3]["output"][0]["title"] == "Review"


def test_unpriced_and_revoked_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_OLLAMA_MODEL", "fixture")
    path = create({"profile": "live"}, background=True)

    def missing(model: str, prompt: str, schema: Document, timeout: float) -> models.Reply:
        raise models.Unavailable

    monkeypatch.setattr(models, "generate", missing)
    for _ in range(4):
        deliver(str(pending(path)))
    monkeypatch.delenv("NEXUS_OLLAMA_MODEL")
    for _ in range(5):
        deliver(str(pending(path)))
    assert request(path).json()["status"] == "partial"
    assert request(f"{path}/inbox").json()[0]["brief"]["events"]
    usage = request(f"{path}/usage").json()
    assert len(usage["calls"]) == 1
    assert usage["totals"]["cost_estimate_micros"] is None
    assert usage["model"]["cost_upper_bound_micros"] is None


def test_deadline_leaves_time_to_persist_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_OLLAMA_MODEL", "fixture")
    path = create({"profile": "live"}, background=True)
    deadlines: list[float] = []

    def slow(model: str, prompt: str, schema: Document, timeout: float) -> models.Reply:
        deadlines.append(timeout)
        raise TimeoutError

    monkeypatch.setattr(models, "generate", slow)
    for _ in range(9):
        deliver(str(pending(path)))
    assert len(deadlines) == 2 and max(deadlines) <= 57
    assert request(path).json()["status"] == "partial"
    brief = request(f"{path}/inbox").json()[0]["brief"]
    assert brief["tasks"] and brief["events"]


def test_slow_provider_before_lease_expiry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEXUS_OLLAMA_MODEL", "fixture")
    path = create({"profile": "live"}, background=True)
    for _ in range(3):
        deliver(str(pending(path)))
    attempt = take(pending(path))
    with database().begin() as conn:
        conn.execute(
            text("""UPDATE attempts SET deadline_at=statement_timestamp()+interval '3.5 seconds',
                       lease_until=statement_timestamp()+interval '3.5 seconds' WHERE token=:id"""),
            {"id": attempt.token},
        )

    async def delayed(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(4)
        return httpx.Response(503)

    client = httpx.AsyncClient
    with monkeypatch.context() as patch:
        patch.setattr(
            httpx,
            "AsyncClient",
            lambda **options: client(transport=httpx.MockTransport(delayed), **options),
        )
        outcome = attempt.work.evaluate()
    assert outcome.status == "partial" and outcome.warnings == ("extract:model_timeout",)
    with database().begin() as conn:
        assert finish(Store(conn), attempt, outcome)
    assert request(f"{path}/usage").json()["calls"][0]["outcome"] == "model_timeout"
    assert command(path, "cancel") == "cancelled"
