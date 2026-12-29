import argparse
import json
import subprocess
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx


def exercise(client: httpx.Client, scenario: str, hours: int) -> None:
    def post(path: str, **body: object) -> dict[str, Any]:
        result: dict[str, Any] = (
            client.post(path, json={"idempotency_key": uuid4().hex, **body})
            .raise_for_status()
            .json()
        )
        return result

    graph = json.loads(Path("examples/daily.json").read_text(encoding="utf-8"))
    next(n for n in graph["nodes"] if n["type"] == "filter_waiting")["config"]["hours"] = hours
    draft = post("workflows", name="Daily briefing", graph=graph)
    version = post(f"workflows/{draft['id']}/publish", expected_revision=1)
    ref = {"dataset": "synthetic-2026-W02-v1", "day": "2026-01-06"}
    if scenario == "calendar":
        ref["unavailable"] = "calendar"
    receipt = post(
        f"versions/{version['id']}/runs",
        mode="local",
        input_refs=[ref],
        model={"profile": "demo", "scenario": "unavailable" if scenario == "offline" else "normal"},
    )
    run = receipt["run_id"]
    state = post(f"runs/{run}/execute")
    assert post(f"runs/{run}/execute") == state
    assert len(client.get(f"runs/{run}/inbox").raise_for_status().json()) == 1
    url = f"inbox/{run}/save"
    row = client.get(url).raise_for_status().json()
    brief = row["brief"]
    assert row["simulated"] and row["status"] == state["status"]
    assert row["status"] == ("succeeded" if scenario == "normal" else "partial")
    expected = [k for k, wait in [("A", 49), ("B", 47)] if wait > hours]
    assert [t["source_ref"]["item_id"] for t in brief["tasks"]] == expected
    assert len(brief["events"]) == int(scenario != "calendar")
    assert client.get("inbox?limit=1").raise_for_status().json()[0]["run_id"] == run
    print(f"{scenario} | {client.base_url}{url}")
    print(f"{brief['as_of']} | Demo | {row['status']} | waiting > {hours} h")
    for item in [*brief["tasks"], *brief["events"]]:
        source = item["source_url"].removeprefix("/api/v1/")
        original = client.get(source).raise_for_status().json()
        ref = item["source_ref"]
        assert original["source_ref"] == ref
        when = item.get("starts_at") or f"{item['waiting_seconds'] // 3600} h"
        print(f"  {when} | {item['title']} | {ref['source_id']}/{ref['item_id']}@{ref['revision']}")
    for warning in row["warnings"]:
        print(f"  ! {warning}")


def main() -> None:
    parser = argparse.ArgumentParser()
    scenarios = ["normal", "offline", "calendar"]
    parser.add_argument("--scenario", choices=scenarios)
    parser.add_argument("--inspect", action="store_true")
    parser.add_argument("--hours", type=int, default=48)
    args = parser.parse_args()
    if args.hours < 1:
        parser.error("--hours must be positive")
    compose = [
        "docker",
        "compose",
        "-p",
        f"nexus-daily-{uuid4().hex[:12]}",
        "-f",
        "compose.yaml",
        "-f",
        "scripts/daily.compose.yaml",
        "--profile",
        "api",
    ]
    try:
        subprocess.run([*compose, "up", "--build", "--wait", "api"], check=True, timeout=240)
        address = subprocess.check_output([*compose, "port", "api", "3730"], text=True).strip()
        assert address.startswith("127.0.0.1:")
        with httpx.Client(base_url=f"http://{address}/api/v1/", trust_env=False, timeout=30) as c:
            assert c.get("inbox").raise_for_status().json() == []
            for scenario in [args.scenario] if args.scenario else scenarios:
                exercise(c, scenario, args.hours)
            if args.inspect:
                input(f"Inspect {c.base_url}inbox then press Enter to remove this demo. ")
    finally:
        subprocess.run([*compose, "down", "-v", "--rmi", "local"], check=True, timeout=90)


if __name__ == "__main__":
    main()
