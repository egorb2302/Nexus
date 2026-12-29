from datetime import date, datetime

import pytest

from nexus.database import StorageError
from nexus.wallclock import slot, upcoming, zone


@pytest.mark.parametrize(
    ("name", "day", "clock", "expected"),
    [
        ("America/New_York", "2026-03-08", "02:30", "2026-03-08T07:00:00Z"),
        ("America/New_York", "2026-11-01", "01:30", "2026-11-01T05:30:00Z"),
        ("Australia/Lord_Howe", "2026-10-04", "02:15", "2026-10-03T15:30:00Z"),
        ("Pacific/Apia", "2011-12-30", "11:00", "2011-12-30T10:00:00Z"),
        ("Africa/Monrovia", "1972-01-07", "00:00", "1972-01-07T00:44:30Z"),
        ("Asia/Kathmandu", "2026-01-06", "00:30", "2026-01-05T18:45:00Z"),
    ],
)
def test_local_slot(name: str, day: str, clock: str, expected: str) -> None:
    result = slot(date.fromisoformat(day), clock, zone(name))
    assert result.at == datetime.fromisoformat(expected)
    assert result.key == f"{day}|{clock}|{name}|first-fold-next-valid-v1"


def test_second_fold_does_not_repeat() -> None:
    next_time = upcoming(
        datetime.fromisoformat("2026-11-01T06:00:00Z"), "01:30", zone("America/New_York"), [7]
    )
    assert next_time.day == date(2026, 11, 8)


def test_weekend_excluded() -> None:
    result = upcoming(
        datetime.fromisoformat("2026-01-09T09:00:00Z"), "09:00", zone("UTC"), [1, 2, 3, 4, 5]
    )
    assert result.day == date(2026, 1, 12)


@pytest.mark.parametrize("name", ["Europe/NotHere", "../zone", "/UTC", "UTC+04:00"])
def test_bad_zone(name: str) -> None:
    with pytest.raises(StorageError) as error:
        zone(name)
    assert error.value.code == "invalid_timezone"
