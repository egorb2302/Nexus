import json
import subprocess
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx


def exercise(client: httpx.Client) -> None:
    def post(path: str, **body: object) -> dict[str, Any]:
        result: dict[str, Any] = (
            client.post(path, json={"idempotency_key": uuid4().hex, **body})
            .raise_for_status()
            .json()
        )
        return result

    def get(path: str) -> Any:
        return client.get(path).raise_for_status().json()

    def connect(kind: str, alias: str) -> str:
        row = post("sources", kind=kind, files=[alias])
        assert row["freshness"] == "fresh" and "files" not in row
        return str(row["id"])

    denied = client.post(
        "sources", json={"kind": "notes", "files": ["notSelected"], "idempotency_key": "denied"}
    )
    assert denied.status_code == 422 and "notSelected" not in denied.text
    notes = connect("notes", "deadline")
    calendar = connect("calendar", "team")
    free = connect("calendar", "free")
    meeting = connect("calendar", "meeting")
    assert get(f"sources/{free}/items") == []
    event = get(f"sources/{meeting}/items")[0]
    assert event["starts_at"] == "2026-01-06T11:00:00Z"
    assert get(f"sources/{calendar}/items")[0]["starts_at"] == event["starts_at"]
    print("Selected Markdown, JSON and ICS. Empty calendar valid. Unselected file denied.")
    graph = json.loads(Path("examples/daily.json").read_text(encoding="utf-8"))
    for node in graph["nodes"]:
        if node["type"] in {"read_calendar", "read_notes"}:
            ref = calendar if node["type"] == "read_calendar" else notes
            node.update(version=3 if ref == notes else 2, config={"sourceRef": ref})
        if node["type"] == "extract_tasks":
            node["version"] = 2
    workflow = post("workflows", name="Source demo", graph=graph)
    version = post(f"workflows/{workflow['id']}/publish", expected_revision=1)
    start = f"versions/{version['id']}/runs"
    body = dict(
        mode="local",
        dispatch="background",
        input_refs=[{"dataset": "connected", "day": "2026-01-06"}],
    )
    receipt = post(start, **body)
    run = f"runs/{receipt['run_id']}"
    for _ in range(120):
        if get(run)["status"] == "succeeded":
            break
        time.sleep(0.25)
    else:
        raise AssertionError("Connected run did not finish")
    inbox = get(f"{run}/inbox")
    assert len(inbox) == 1
    brief = inbox[0]["brief"]
    assert len(brief["tasks"]) == len(brief["events"]) == 1
    assert brief["tasks"][0]["source_ref"] == {
        "source_id": notes,
        "item_id": "deadline",
        "revision": 1,
    }
    assert brief["events"][0]["source_ref"]["source_id"] == calendar
    assert brief["events"][0]["starts_at"] == event["starts_at"]
    link = f"inbox/{receipt['run_id']}/save"
    task = get(link)["brief"]["tasks"][0]
    assert task["due_state"] == "overdue" and task["waiting_seconds"] == 49 * 3600
    origin = task["source_url"].removeprefix("/api/v1/")
    assert get(origin)["due_at"] == "2026-01-06T08:30:00Z"
    assert get("inbox")[0]["run_id"] == receipt["run_id"]
    print(f"{run} succeeded with {len(get(f'{run}/steps'))} steps. One task and one event.")
    usage = get(f"{run}/usage")
    assert usage["totals"]["model_calls"] == 2 and "prototype" not in str(usage).lower()
    post(f"sources/{notes}/revoke")
    assert get("inbox") == []
    for path in [
        f"sources/{notes}/items",
        f"{run}/steps",
        f"{run}/inbox",
        f"{run}/usage",
        link,
        origin,
    ]:
        assert client.get(path).status_code == 403
    assert client.post(start, json={**body, "idempotency_key": "after"}).status_code == 403
    deleted = client.delete(f"sources/{calendar}").raise_for_status().json()
    assert deleted["freshness"] == "revoked"
    print("Revocation denied history and a new run. Calendar removed.")


def main() -> None:
    compose = [
        "docker",
        "compose",
        "-p",
        f"nexus-sources-{uuid4().hex[:12]}",
        "-f",
        "compose.yaml",
        "-f",
        "compose.queue.yaml",
        "-f",
        "compose.sources.yaml",
        "-f",
        "scripts/restart.compose.yaml",
        "--profile",
        "queue",
    ]
    try:
        subprocess.run(
            [*compose, "up", "--build", "--wait", "worker", "dispatcher"], check=True, timeout=240
        )
        subprocess.run(
            [*compose, "exec", "-T", "worker", ".venv/bin/python", "-B", "-"],
            input=Path("scripts/probe_mount.py").read_bytes(),
            check=True,
            timeout=30,
        )
        mount = subprocess.check_output(
            [*compose, "exec", "-T", "api", "findmnt", "--noheadings", "-o", "OPTIONS", "/sources"],
            text=True,
            timeout=15,
        )
        assert "ro" in mount.strip().split(",")
        address = subprocess.check_output([*compose, "port", "api", "3730"], text=True).strip()
        assert address.startswith("127.0.0.1:")
        with httpx.Client(base_url=f"http://{address}/api/v1/", trust_env=False, timeout=10) as c:
            exercise(c)
    finally:
        subprocess.run([*compose, "down", "-v", "--remove-orphans"], check=True, timeout=90)


if __name__ == "__main__":
    main()
