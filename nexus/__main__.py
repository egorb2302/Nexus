import argparse
import json
import re
from dataclasses import asdict
from datetime import datetime

from .demo import REFERENCE, WEEK_ID, FrozenClock, RecordedModel, run_demo
from .domain import Preview, SourceRef

TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2})?"
    r"(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


def format_ref(ref: SourceRef) -> str:
    return f"{ref.source_id}/{ref.item_id}@{ref.revision}"


def readable(result: Preview) -> str:
    lines = [
        f"Nexus / DEMO / {WEEK_ID} / {RecordedModel.revision}",
        f"{result.as_of:%A, %d %b %Y at %H:%M:%S} UTC",
        "",
        f"Waiting over 48 hours ({len(result.tasks)})",
    ]
    for task in result.tasks:
        elapsed = int((result.as_of - task.waiting_since).total_seconds())
        hours, remainder = divmod(elapsed, 3600)
        minutes, seconds = divmod(remainder, 60)
        age = f"{hours}h {minutes:02}m {seconds:02}s"
        lines.append(f"  {age}  {task.title}  [{format_ref(task.source_ref)}]")
    lines.extend(["", f"Upcoming today ({len(result.meetings)})"])
    for event in result.meetings:
        lines.append(f"  {event.starts_at:%H:%M}  {event.title}  [{format_ref(event.source_ref)}]")
    lines.extend(["", "Simulated preview only. Nothing saved or sent."])
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m nexus", description="Offline Nexus demo")
    parser.add_argument(
        "--at", default=REFERENCE, help=f"YYYY-MM-DDTHH:MM[:SS] with Z or ±HH:MM ({REFERENCE})"
    )
    parser.add_argument("--json", action="store_true", help="Emit stable JSON for comparison")
    args = parser.parse_args()
    if not TIMESTAMP.fullmatch(args.at):
        parser.error("Expected YYYY-MM-DDTHH:MM[:SS] with Z or a valid signed HH:MM offset")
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
