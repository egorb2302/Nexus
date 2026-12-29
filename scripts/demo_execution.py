import json
from pathlib import Path
from uuid import uuid4

import httpx

API = "http://127.0.0.1:3730/api/v1/"


def showcase(
    client: httpx.Client,
    name: str,
    *,
    missing: bool = False,
    partial: bool = False,
    cancel: bool = False,
) -> None:
    graph = json.loads(Path(f"examples/{name}.json").read_text(encoding="utf-8"))
    if partial:
        merge = next(node for node in graph["nodes"] if node["type"] == "merge")
        merge.update(version=2, config={"onCalendarError": "partial"})
    title = f"N04 {name} " + ("partial" if partial else "strict")
    flow = (
        client.post(
            "workflows",
            json={"name": title, "graph": graph, "idempotency_key": title.replace(" ", ".")},
        )
        .raise_for_status()
        .json()
    )
    version = (
        client.post(
            f"workflows/{flow['id']}/publish",
            json={"idempotency_key": "publish", "expected_revision": 1},
        )
        .raise_for_status()
        .json()
    )
    ref = {"dataset": "synthetic-2026-W02-v1", "day": "2026-01-06"}
    if missing:
        ref["unavailable"] = "calendar"
    receipt = (
        client.post(
            f"versions/{version['id']}/runs",
            json={"mode": "dry_run", "input_refs": [ref], "idempotency_key": uuid4().hex},
        )
        .raise_for_status()
        .json()
    )
    path = f"runs/{receipt['run_id']}"
    for action in ["step", "cancel"] if cancel else ["execute"]:
        client.post(f"{path}/{action}", json={"idempotency_key": action}).raise_for_status()
    run = client.get(path).raise_for_status().json()
    print(f"\n{title} / {run['status']} / {path}")
    for step in client.get(f"{path}/steps").raise_for_status().json():
        detail = step["error_code"] or step["port"] or ""
        print(f"  {step['node_id']:10} {step['status']:10} {detail}")
        if step["port"] == "brief":
            brief = step["output"]
            for item in brief["tasks"] + brief["events"]:
                print(f"    {item['source_ref']['item_id']} - {item['title']}")
    for warning in run["warnings"]:
        print(f"  Warning: {warning}")


def main() -> None:
    with httpx.Client(base_url=API, timeout=15, trust_env=False) as client:
        showcase(client, "morning")
        showcase(client, "branch")
        showcase(client, "morning", missing=True)
        showcase(client, "morning", missing=True, partial=True)
        showcase(client, "branch", cancel=True)


if __name__ == "__main__":
    main()
