import json
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx


def exercise(client: httpx.Client, restart: Callable[[], None] | None = None) -> None:
    def post(path: str, **body: object) -> dict[str, Any]:
        response = client.post(path, json={"idempotency_key": uuid4().hex, **body})
        result: dict[str, Any] = response.raise_for_status().json()
        return result

    def resume(path: str) -> dict[str, Any]:
        receipt = post(f"{path}/resume")
        assert receipt["url"] == f"/api/v1/{path}"
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            row: dict[str, Any] = client.get(path).raise_for_status().json()
            if row["status"] != "running":
                return row
            time.sleep(0.1)
        raise TimeoutError("Agent did not finish")

    graph = json.loads(Path("examples/daily.json").read_text(encoding="utf-8"))
    draft = post("workflows", name="Agent demo", graph=graph)
    version = post(f"workflows/{draft['id']}/publish", expected_revision=1)
    receipt = post(f"versions/{version['id']}/sample-inbox")
    run = receipt["run_id"]
    deadline = time.monotonic() + 30
    while True:
        status = client.get(f"runs/{run}").raise_for_status().json()["status"]
        if status not in {"queued", "running"}:
            break
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Sample Inbox run {run} is still {status}")
        time.sleep(0.1)
    assert status == "succeeded", status
    inbox = f"inbox/{run}/save"
    proposal = post(
        f"{inbox}/approvals", recipient="owner@example.test", text="Review Kubernetes checklist"
    )
    review = f"approvals/{proposal['id']}"
    approved = post(f"{review}/decision", decision="approve", payload_hash=proposal["payload_hash"])
    assert approved["status"] == "approved"
    notes = post("collections", name="Agent notes", kind="notes")
    post(
        f"collections/{notes['id']}/replace",
        expected_revision=0,
        documents=[{"key": "deploy", "title": "Release", "body": "Kubernetes checklist"}],
    )
    path = f"{inbox}/agents"
    limited = post(path, collection_id=notes["id"], query="k8s", max_tools=1)
    stopped = resume(f"agents/{limited['agent_id']}")
    assert stopped["status"] == "budget_exhausted" and stopped["tools_used"] == 1
    assert [event["tool"] for event in stopped["events"]] == ["lexical"]
    print(stopped["trace_id"], stopped["status"], "after lexical search")

    agent = post(
        path,
        collection_id=notes["id"],
        query="k8s",
        max_tools=7,
        simulation={"approval_id": proposal["id"], "payload_hash": proposal["payload_hash"]},
    )
    assert agent["agent_id"] != limited["agent_id"]
    target = f"agents/{agent['agent_id']}"
    checkpoint = post(f"{target}/step")
    assert checkpoint["tools_used"] == 1
    print(agent["trace_id"], "checkpoint", checkpoint["status"])
    if restart:
        restart()
        assert client.get(target).raise_for_status().json() == checkpoint
    result = resume(target)
    assert result["status"] == "succeeded" and result["citations"]
    tools = [event["tool"] for event in result["events"]]
    assert tools == ["lexical", "hybrid", "citation", "simulate"]
    print(result["trace_id"], result["status"], " -> ".join(tools))
    if restart:
        restart()
    repeated = resume(target)
    saved = client.get(target).raise_for_status().json()
    for state in (repeated, saved):
        assert state["trace_id"] == agent["trace_id"]
        assert state["status"] == "succeeded" and state["events"] == result["events"]
        assert state["tools_used"] == result["tools_used"]
    (action,) = client.get(f"{inbox}/approvals").raise_for_status().json()
    assert action["id"] == proposal["id"] and action["status"] == "simulated"
    print("Repeated resume preserved one simulation. Nothing sent.")


def verify(compose: list[str]) -> None:
    def endpoint() -> str:
        address = subprocess.check_output([*compose, "port", "api", "3730"], text=True).strip()
        assert address.startswith("127.0.0.1:")
        return f"http://{address}/api/v1/"

    def restart() -> None:
        subprocess.run([*compose, "restart", "api"], check=True, timeout=60)
        subprocess.run(
            [*compose, "up", "--no-recreate", "--no-build", "--wait", "api"], check=True, timeout=90
        )
        client.base_url = endpoint()

    with httpx.Client(base_url=endpoint(), trust_env=False, timeout=30) as client:
        exercise(client, restart)


def main() -> None:
    compose = [
        "docker",
        "compose",
        "-p",
        f"nexus-agent-{uuid4().hex[:12]}",
        "-f",
        "compose.yaml",
        "-f",
        "scripts/daily.compose.yaml",
        "--profile",
        "api",
    ]
    try:
        subprocess.run([*compose, "up", "--build", "--wait", "api"], check=True, timeout=300)
        verify(compose)
    finally:
        subprocess.run([*compose, "down", "-v"], check=True, timeout=90)


if __name__ == "__main__":
    main()
