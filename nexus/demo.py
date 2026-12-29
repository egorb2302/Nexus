from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .domain import Meeting, Note, Preview, Snapshot, SourceRef, preview, utc

WEEK_ID = "synthetic-2026-W02-v1"
MONDAY = date(2026, 1, 5)
REFERENCE = "2026-01-06T09:00:00Z"


@dataclass(frozen=True)
class FrozenClock:
    instant: datetime

    def now(self) -> datetime:
        return utc(self.instant)


class RecordedModel:
    revision = "recorded-titles-v1"

    def title(self, text: str) -> str:
        answers = {
            "Waiting on my review of the draft launch checklist.": "Review the launch checklist",
            "The agenda for the design session needs my approval.": "Approve the design agenda",
            "I need to choose a date for the next demo.": "Choose a demo date",
            "Waiting for me to confirm the room booking.": "Confirm the room booking",
        }
        try:
            return answers[text]
        except KeyError:
            raise ValueError("No demo recording for this note") from None


def synthetic_day(day: date) -> Snapshot:
    index = (day - MONDAY).days
    if not 0 <= index < 7:
        raise ValueError("Demo week covers 2026-01-05 through 2026-01-11 UTC")

    a = Note(
        SourceRef("notes", "A", 1),
        "Waiting on my review of the draft launch checklist.",
        "waiting",
        datetime.fromisoformat("2026-01-04T08:00:00Z"),
    )
    b = Note(
        SourceRef("notes", "B", 1),
        "The agenda for the design session needs my approval.",
        "waiting",
        datetime.fromisoformat("2026-01-04T10:00:00Z"),
    )
    c = Note(
        SourceRef("notes", "C", 2),
        "The prototype is archived.",
        "done",
        datetime.fromisoformat("2026-01-01T10:00:00Z"),
    )
    d = Note(
        SourceRef("notes", "D", 1),
        "I need to choose a date for the next demo.",
        "waiting",
        datetime.fromisoformat("2026-01-05T07:00:00Z"),
    )
    e = Note(
        SourceRef("notes", "E", 1),
        "Waiting for me to confirm the room booking.",
        "waiting",
        datetime.fromisoformat("2026-01-08T06:00:00Z"),
    )
    notes = ((a, b), (a, a, b, c), (b, d), (d, e), (e,), (e,), ())[index]
    titles = (
        "Weekly planning",
        "Design review",
        "Prototype demo",
        "Research sync",
        "Weekly recap",
    )
    meetings: tuple[Meeting, ...] = ()
    if index < len(titles):
        start = datetime.fromisoformat("2026-01-05T11:00:00Z") + timedelta(days=index)
        meetings = (Meeting(SourceRef("calendar", day.isoformat(), 1), titles[index], start),)
    return Snapshot(notes, meetings)


def run_demo(clock: FrozenClock) -> Preview:
    now = clock.now()
    return preview(synthetic_day(now.date()), now, RecordedModel())
