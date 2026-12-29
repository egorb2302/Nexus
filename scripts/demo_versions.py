import json
from pathlib import Path
from typing import Any

import httpx

API = "http://127.0.0.1:3730/api/v1/"


def main() -> None:
    with httpx.Client(base_url=API, timeout=10, trust_env=False) as client:

        def post(path: str, key: str, **body: Any) -> dict[str, Any]:
            response = client.post(path, json={"idempotency_key": key, **body})
            response.raise_for_status()
            return dict(response.json())

        graph = json.loads(Path("examples/brief.json").read_text(encoding="utf-8"))
        draft = post("workflows", "n03.demo.v1", graph=graph, name="N03 demo")
        base = f"workflows/{draft['id']}"
        first = post(f"{base}/publish", "publish.1", expected_revision=1)
        run = post(
            f"versions/{first['id']}/runs",
            "tuesday",
            mode="dry_run",
            input_refs=[{"dataset": "synthetic-2026-W02-v1", "day": "2026-01-06"}],
        )
        graph["nodes"][2]["config"]["limit"] = 2
        updated = client.put(
            f"{base}/draft",
            json={"graph": graph, "expected_revision": 1, "idempotency_key": "edit.2"},
        )
        updated.raise_for_status()
        second = post(f"{base}/publish", "publish.2", expected_revision=2)
        diff = (
            client.get(f"versions/{first['id']}/compare/{second['id']}").raise_for_status().json()
        )
        saved = client.get(f"runs/{run['run_id']}").raise_for_status().json()
        print(f"Workflow {draft['id']}")
        print(f"Run {saved['run_id']} ({saved['status']})")
        print(f"v1 limit in snapshot: {saved['graph']['nodes'][2]['config']['limit']}")
        print(f"v2 limit: {updated.json()['graph']['nodes'][2]['config']['limit']}")
        print(f"Changed nodes: {diff['nodes_changed']}")


if __name__ == "__main__":
    main()
