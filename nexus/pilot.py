import csv
from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from pathlib import Path

FIELDS = (
    "day",
    "date",
    "delivered",
    "useful",
    "setup_minutes",
    "manual_minutes",
    "corrections",
    "cost_micros",
    "unauthorized_actions",
)


def number(value: str) -> int:
    if not value.isascii() or not value.isdecimal() or len(value) > 15:
        raise ValueError("Expected a non-negative integer")
    return int(value)


def report(lines: Iterable[str]) -> str:
    rows = csv.reader(lines, strict=True)
    if tuple(next(rows, [])) != FIELDS:
        raise ValueError("Use the N12 pilot sheet header")
    entries = list(rows)
    if len(entries) != 7:
        raise ValueError("Keep the seven planned slots, including missed deliveries")
    dates: list[date] = []
    recorded = delivered = useful = setup = manual = corrections = cost = incidents = 0
    known = True
    for index, row in enumerate(entries, 1):
        if len(row) != len(FIELDS) or row[0] != str(index):
            raise ValueError(f"Check pilot slot {index}")
        if not any(row[1:]):
            continue
        if not row[1]:
            raise ValueError(f"Missing date in pilot slot {index}")
        day = date.fromisoformat(row[1])
        if dates and day <= dates[-1]:
            raise ValueError("Pilot dates must be distinct and chronological")
        dates.append(day)
        if not any(row[2:]):
            continue
        recorded += 1
        saved, benefit = map(number, row[2:4])
        if not 0 <= benefit <= saved <= 1:
            raise ValueError("Use 0 or 1. A missed briefing cannot be useful")
        delivered += saved
        useful += benefit
        setup += number(row[4])
        manual += number(row[5])
        corrections += number(row[6])
        if row[7]:
            cost += number(row[7])
        else:
            known = False
        incidents += number(row[8])
    average = "unknown"
    if known and delivered:
        average = f"{Decimal(cost) / delivered:.2f} micros"
    status = "incomplete" if recorded < 7 else "met" if useful >= 5 else "missed"
    return "\n".join(
        [
            f"Planned {len(dates)}/7",
            f"Recorded {recorded}/7, delivered {delivered}/7, useful {useful}/7",
            f"Usefulness target (5/7) {status}",
            f"Setup {setup} min, manual work {manual} min, corrections {corrections}",
            f"Cost per delivered briefing {average}",
            f"Unauthorized actions reported {incidents}" if recorded else "Safety data pending",
        ]
    )


if __name__ == "__main__":
    try:
        with Path(".local/pilot.csv").open(encoding="utf-8-sig", newline="") as sheet:
            print(report(sheet))
    except (OSError, ValueError, csv.Error) as error:
        raise SystemExit(f"Cannot summarize .local/pilot.csv. {error}") from None
