from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal, Protocol


@dataclass(frozen=True)
class SourceRef:
    source_id: str
    item_id: str
    revision: int


@dataclass(frozen=True)
class Note:
    source_ref: SourceRef
    text: str
    status: Literal["waiting", "done"]
    waiting_since: datetime


@dataclass(frozen=True)
class Meeting:
    source_ref: SourceRef
    title: str
    starts_at: datetime


@dataclass(frozen=True)
class Snapshot:
    notes: tuple[Note, ...]
    meetings: tuple[Meeting, ...]


@dataclass(frozen=True)
class Task:
    source_ref: SourceRef
    title: str
    waiting_since: datetime
    status: Literal["waiting"] = "waiting"
    confidence_basis: str = "explicit_status"


@dataclass(frozen=True)
class Preview:
    as_of: datetime
    tasks: tuple[Task, ...]
    meetings: tuple[Meeting, ...]


class TitleModel(Protocol):
    def title(self, text: str) -> str: ...


def utc(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("An explicit UTC offset is required")
    return value.astimezone(UTC)


def preview(snapshot: Snapshot, as_of: datetime, model: TitleModel) -> Preview:
    now = utc(as_of)
    seen: dict[SourceRef, Note | Meeting] = {}
    waiting: list[Note] = []
    meetings: list[Meeting] = []
    items: tuple[Note | Meeting, ...] = (*snapshot.notes, *snapshot.meetings)
    for item in items:
        ref = item.source_ref
        if ref in seen:
            if seen[ref] != item:
                raise ValueError("Conflicting records for one source revision")
            continue
        seen[ref] = item
        if isinstance(item, Note):
            if item.status == "waiting" and now - utc(item.waiting_since) > timedelta(hours=48):
                waiting.append(item)
        else:
            start = utc(item.starts_at)
            if start.date() == now.date() and start >= now:
                meetings.append(Meeting(ref, item.title, start))

    waiting.sort(key=lambda note: utc(note.waiting_since))
    meetings.sort(key=lambda meeting: meeting.starts_at)
    tasks = tuple(
        Task(note.source_ref, model.title(note.text), utc(note.waiting_since))
        for note in waiting[:5]
    )
    return Preview(now, tasks, tuple(meetings))
