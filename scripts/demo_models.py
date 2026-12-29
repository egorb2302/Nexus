import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx


def main() -> None:
    with httpx.Client(base_url="http://127.0.0.1:3730/api/v1/", trust_env=False, timeout=30) as c:

        def post(path: str, **body: object) -> dict[str, Any]:
            data: dict[str, Any] = (
                c.post(path, json={"idempotency_key": uuid4().hex, **body})
                .raise_for_status()
                .json()
            )
            return data

        graph = json.loads(Path("examples/morning.json").read_text(encoding="utf-8"))
        draft = post("workflows", name="Model checks", graph=graph)
        version = post(f"workflows/{draft['id']}/publish", expected_revision=1)
        for scenario, limit, status, calls in [
            ("normal", 5, "succeeded", 2),
            ("repair", 5, "succeeded", 3),
            ("invalid", 5, "partial", 3),
            ("unavailable", 5, "partial", 2),
            ("normal", 1, "failed", 1),
        ]:
            receipt = post(
                f"versions/{version['id']}/runs",
                model={"profile": "demo", "scenario": scenario, "max_calls": limit},
                mode="dry_run",
                input_refs=[{"dataset": "synthetic-2026-W02-v1", "day": "2026-01-06"}],
            )
            run = f"runs/{receipt['run_id']}"
            result = post(f"{run}/execute")
            usage = c.get(f"{run}/usage").raise_for_status().json()
            assert result["status"] == status and usage["totals"]["model_calls"] == calls
            assert usage["totals"]["provider_calls"] == usage["totals"]["cost_estimate_micros"] == 0
            print(f"{run} demo {scenario} limit={limit} {status} calls={calls} cost=0")
            print("  ", [entry["outcome"] for entry in usage["calls"]])


if __name__ == "__main__":
    main()
