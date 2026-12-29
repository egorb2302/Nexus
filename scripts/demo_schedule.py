import json
import subprocess
import time
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx


def exercise(client: httpx.Client) -> None:
    def write(path: str, *, patch: bool = False, **body: object) -> dict[str, Any]:
        response = client.request(
            "PATCH" if patch else "POST", path, json={"idempotency_key": uuid4().hex, **body}
        )
        response.raise_for_status()
        result: dict[str, Any] = response.json()
        return result

    graph = json.loads(Path("examples/daily.json").read_text(encoding="utf-8"))
    draft = write("workflows", name="Schedule test", graph=graph)
    version = write(f"workflows/{draft['id']}/publish", expected_revision=1)
    manual = write(
        f"versions/{version['id']}/runs",
        mode="dry_run",
        trigger={"timezone": "America/New_York", "local_time": "02:30"},
        input_refs=[{"dataset": "synthetic-weekly-v1", "day": "2026-03-08"}],
    )
    run = f"runs/{manual['run_id']}"
    assert write(f"{run}/execute")["status"] == "succeeded"
    steps = client.get(f"{run}/steps").raise_for_status().json()
    assert steps[0]["output"]["occurred_at"] == "2026-03-08T07:00:00Z"
    assert client.get("inbox").raise_for_status().json() == []
    print("Manual test: New York 02:30 advanced to 03:00. Inbox empty.", flush=True)
    now = parsedate_to_datetime(client.get("schedules").raise_for_status().headers["date"])
    at = (now.astimezone(UTC) + timedelta(seconds=70)).replace(second=0, microsecond=0)
    schedule = write(
        "schedules",
        version_id=version["id"],
        timezone="UTC",
        weekdays=list(range(1, 8)),
        local_time=at.strftime("%H:%M"),
    )
    assert not schedule["enabled"] and schedule["next_at"] is None
    path = f"schedules/{schedule['id']}"
    active = write(path, patch=True, expected_revision=1, enabled=True)
    assert datetime.fromisoformat(active["next_at"]) == at
    print(f"Waiting for automatic trigger at {active['next_at']}", flush=True)
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        entries = client.get(f"{path}/history").raise_for_status().json()
        if entries and entries[0]["run_status"] in {"succeeded", "partial", "failed"}:
            break
        time.sleep(1)
    else:
        raise AssertionError("Scheduled Inbox delivery did not finish")
    (entry,) = entries
    assert entry["reason"] == "scheduled" and entry["run_status"] == "succeeded"
    run_id = entry["run_id"]
    (result,) = client.get("inbox").raise_for_status().json()
    assert result["run_id"] == run_id and result["simulated"]
    brief = client.get(f"inbox/{run_id}/save").raise_for_status().json()
    assert brief["trigger"]["occurrence_key"] == entry["occurrence_key"]
    assert datetime.fromisoformat(brief["brief"]["as_of"]) == at
    paused = write(path, patch=True, expected_revision=2, enabled=False)
    assert not paused["enabled"] and paused["next_at"] is None
    print(f"Scheduled run {run_id} succeeded. One local item. Paused. {entry['occurrence_key']}")


def main() -> None:
    compose = [
        "docker",
        "compose",
        "-p",
        f"nexus-clock-{uuid4().hex[:12]}",
        "-f",
        "compose.yaml",
        "-f",
        "compose.queue.yaml",
        "-f",
        "scripts/daily.compose.yaml",
        "--profile",
        "queue",
    ]
    try:
        subprocess.run(
            [*compose, "up", "--build", "--wait", "worker", "dispatcher"], check=True, timeout=240
        )
        address = subprocess.check_output([*compose, "port", "api", "3730"], text=True).strip()
        assert address.startswith("127.0.0.1:")
        with httpx.Client(base_url=f"http://{address}/api/v1/", trust_env=False, timeout=30) as c:
            exercise(c)
    finally:
        subprocess.run([*compose, "down", "-v", "--rmi", "local"], check=True, timeout=90)


if __name__ == "__main__":
    main()
