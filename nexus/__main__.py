import argparse
import json
from dataclasses import asdict
from datetime import datetime

from .demo import REFERENCE, WEEK_ID, FrozenClock, RecordedModel, run_demo
from .domain import Preview, SourceRef


def format_ref(ref: SourceRef) -> str:
    return f"{ref.source_id}/{ref.item_id}@{ref.revision}"


def readable(result: Preview) -> str:
    lines = [
        f"Nexus / DEMO / {WEEK_ID} / {RecordedModel.revision}",
        f"{result.as_of:%A, %d %b %Y at %H:%M} UTC",
        "",
        f"Waiting over 48 hours ({len(result.tasks)})",
    ]
    for task in result.tasks:
        hours = (result.as_of - task.waiting_since).total_seconds() // 3600
        lines.append(f"  {hours:.0f}h  {task.title}  [{format_ref(task.source_ref)}]")
    lines.extend(["", f"Upcoming today ({len(result.meetings)})"])
    for event in result.meetings:
        lines.append(f"  {event.starts_at:%H:%M}  {event.title}  [{format_ref(event.source_ref)}]")
    lines.extend(["", "Simulated preview only. Nothing saved or sent."])
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m nexus", description="Offline Nexus demo")
    parser.add_argument(
        "--at", default=REFERENCE, help=f"ISO 8601 with offset (default {REFERENCE})"
    )
    parser.add_argument("--json", action="store_true", help="Emit stable JSON for comparison")
    args = parser.parse_args()
    try:
        result = run_demo(FrozenClock(datetime.fromisoformat(args.at)))
    except (ValueError, OverflowError) as error:
        parser.error(str(error))
    if args.json:
        data = {
            "mode": "demo",
            "simulated": True,
            "dataset": WEEK_ID,
            "model": RecordedModel.revision,
            **asdict(result),
        }
        print(json.dumps(data, default=datetime.isoformat, sort_keys=True, indent=2))
    else:
        print(readable(result))


if __name__ == "__main__":
    main()
