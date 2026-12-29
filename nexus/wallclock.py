from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import cache
from zoneinfo import ZoneInfo, available_timezones

from .database import StorageError

POLICY = "first-fold-next-valid-v1"


@cache
def zones() -> frozenset[str]:
    return frozenset(available_timezones())


def zone(name: str) -> ZoneInfo:
    if name not in zones():
        raise StorageError(422, "invalid_timezone", "Choose an IANA time zone")
    return ZoneInfo(name)


def resolve(day: date, clock: str, tz: ZoneInfo) -> datetime:
    wall = datetime.combine(day, time.fromisoformat(clock))
    for minutes in range(1441):
        instant = wall.replace(tzinfo=tz, fold=0).astimezone(UTC)
        if instant.astimezone(tz).replace(tzinfo=None) == wall:
            if minutes:
                for seconds in range(59, 0, -1):
                    earlier = instant - timedelta(seconds=seconds)
                    if earlier.astimezone(tz).replace(tzinfo=None) == wall - timedelta(
                        seconds=seconds
                    ):
                        return earlier
            return instant
        wall += timedelta(minutes=1)
    raise StorageError(422, "invalid_time", "Cannot resolve the selected time")


@dataclass(frozen=True)
class Slot:
    day: date
    at: datetime
    key: str


def slot(day: date, clock: str, tz: ZoneInfo) -> Slot:
    return Slot(day, resolve(day, clock, tz), f"{day}|{clock}|{tz.key}|{POLICY}")


def following(day: date, clock: str, tz: ZoneInfo, weekdays: list[int]) -> Slot:
    while day.isoweekday() not in weekdays:
        day += timedelta(days=1)
    return slot(day, clock, tz)


def upcoming(now: datetime, clock: str, tz: ZoneInfo, weekdays: list[int]) -> Slot:
    current = following(now.astimezone(tz).date(), clock, tz, weekdays)
    if current.at <= now:
        return following(current.day + timedelta(days=1), clock, tz, weekdays)
    return current
