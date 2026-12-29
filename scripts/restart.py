import json
import subprocess
import time
from pathlib import Path
from uuid import uuid4

import httpx

CRASH_WORKER = """
import os
import time
from nexus.worker import app
from nexus.engine import Work

original = Work.evaluate
def stop_before_inbox(work):
    from celery import current_task
    node = work.plan.nodes[work.node_id]
    expected = 60 if node.type in ("compose_brief", "extract_tasks") else 10
    if current_task.request.timelimit[0] != expected:
        os._exit(43)
    if node.type == "inbox":
        time.sleep(1.6)
        os._exit(42)
    return original(work)

Work.evaluate = stop_before_inbox
app.worker_main(["worker", "--pool=solo", "--concurrency=1", "--without-mingle",
                 "--without-gossip"])
"""

STALLED_WORKER = """
import time
from nexus.worker import app
from nexus.engine import Work

original = Work.evaluate
def stall(work):
    if work.node_id == "start" and work.run["snapshot"]["day"] == "2026-01-07":
        time.sleep(45)
    return original(work)

Work.evaluate = stall
app.worker_main(["worker", "--concurrency=1", "--without-mingle", "--without-gossip"])
"""


def exercise(client: httpx.Client, compose: list[str]) -> None:
    def post(path: str, **data: object) -> dict[str, str]:
        result: dict[str, str] = client.post(path, json=data).raise_for_status().json()
        return result

    graph = json.loads(Path("examples/daily.json").read_text(encoding="utf-8"))
    draft = post("workflows", name="Recovery", graph=graph, idempotency_key="draft")
    version = post(
        f"workflows/{draft['id']}/publish", expected_revision=1, idempotency_key="publish"
    )
    start = f"versions/{version['id']}/runs"
    body = dict(
        idempotency_key="once",
        dispatch="background",
        mode="local",
        input_refs=[{"dataset": "synthetic-2026-W02-v1", "day": "2026-01-06"}],
    )
    receipt = post(start, **body)
    run = f"runs/{receipt['run_id']}"

    def read(suffix: str) -> list[dict[str, str]]:
        rows: list[dict[str, str]] = client.get(f"{run}/{suffix}").raise_for_status().json()
        return rows

    time.sleep(7)
    backlog = int(
        subprocess.check_output(
            [*compose, "exec", "-T", "redis", "redis-cli", "LLEN", "celery"],
            timeout=10,
        )
    )
    print(f"Waiting messages after seven seconds without a worker: {backlog}")
    crash = subprocess.run(
        [
            *compose,
            "run",
            "--rm",
            "-T",
            "--no-deps",
            "--entrypoint",
            ".venv/bin/python",
            "worker",
            "-B",
            "-c",
            CRASH_WORKER,
        ],
        timeout=75,
    )
    assert crash.returncode == 42, crash.returncode
    previous = read("steps")
    assert len(previous) == 8 and not read("inbox")
    last = read("attempts")[-1]
    assert last["node_id"] == "save" and last["status"] == "active"
    assert last["heartbeat_at"] > last["started_at"]
    assert post(start, **body) == receipt
    print("Worker exited after the Inbox claim and heartbeat. Eight committed steps, Inbox empty.")
    subprocess.run([*compose, "restart", "redis"], check=True, timeout=45)
    subprocess.run([*compose, "up", "-d", "--wait", "worker"], check=True, timeout=90)
    for _ in range(120):
        if client.get(run).raise_for_status().json()["status"] == "succeeded":
            break
        time.sleep(0.25)
    else:
        raise AssertionError("Run failed to recover")
    assert post(start, **body) == receipt
    attempts = read("attempts")
    steps = read("steps")
    inbox = read("inbox")
    assert len(attempts) == 10 and len(steps) == 9 and previous == steps[:-1]
    assert attempts[-2]["status"] == "expired" and attempts[-1]["status"] == "completed"
    assert len(inbox) == 1 and inbox[0]["brief"] == steps[-2]["output"]
    feed = client.get("inbox").raise_for_status().json()
    assert len(feed) == 1 and feed[0]["run_id"] == receipt["run_id"]
    detail = client.get(f"inbox/{receipt['run_id']}/save").raise_for_status().json()
    assert detail["brief"]["tasks"][0]["waiting_seconds"] == 49 * 3600
    assert detail["narrative"] and detail["simulated"]
    usage = client.get(f"{run}/usage").raise_for_status().json()
    assert usage["totals"]["model_calls"] == 2 and usage["totals"]["provider_calls"] == 0
    assert len([e for e in read("events") if e["node_id"] == "save"]) == 1
    print(f"{run} recovered. Same receipt, 9 steps, 10 attempts, one Inbox item.")
    override = {
        "services": {"worker": {"entrypoint": [".venv/bin/python", "-B", "-c", STALLED_WORKER]}}
    }
    subprocess.run(
        [*compose, "-f", "-", "up", "-d", "--no-deps", "--wait", "worker"],
        input=json.dumps(override),
        text=True,
        check=True,
        timeout=60,
    )
    stalled = post(
        start,
        **(
            body
            | {
                "idempotency_key": "stall",
                "input_refs": [{"dataset": "synthetic-2026-W02-v1", "day": "2026-01-07"}],
            }
        ),
    )
    blocked = f"runs/{stalled['run_id']}"
    for _ in range(60):
        if client.get(f"{blocked}/attempts").raise_for_status().json():
            break
        time.sleep(0.25)
    else:
        raise AssertionError("Worker never started the timeout probe")
    started = time.monotonic()
    other = post(start, **(body | {"idempotency_key": "next"}))
    for _ in range(80):
        if client.get(f"runs/{other['run_id']}/steps").raise_for_status().json():
            break
        time.sleep(0.25)
    else:
        raise AssertionError(f"Local handler still blocking after 20s, backlog={backlog}")
    elapsed = time.monotonic() - started
    assert 8 <= elapsed < 21, elapsed
    assert backlog == 1, backlog
    print(f"Another run advanced after {elapsed:.1f}s despite a stalled local handler.")


def main() -> None:
    compose = [
        "docker",
        "compose",
        "-p",
        f"nexus-proof-{uuid4().hex[:12]}",
        "-f",
        "compose.yaml",
        "-f",
        "compose.queue.yaml",
        "-f",
        "scripts/restart.compose.yaml",
        "--profile",
        "queue",
    ]
    try:
        subprocess.run(
            [*compose, "up", "-d", "--build", "--wait", "dispatcher"],
            check=True,
            timeout=240,
        )
        address = subprocess.check_output([*compose, "port", "api", "3730"], text=True).strip()
        assert address.startswith("127.0.0.1:")
        with httpx.Client(base_url=f"http://{address}/api/v1/", trust_env=False) as client:
            exercise(client, compose)
    except Exception:
        subprocess.run([*compose, "logs", "--tail", "20", "worker", "dispatcher"], timeout=20)
        raise
    finally:
        subprocess.run([*compose, "down", "-v", "--remove-orphans"], check=True, timeout=90)


if __name__ == "__main__":
    main()
