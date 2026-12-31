from pathlib import Path

import pytest

from nexus.pilot import report


def sheet() -> list[str]:
    return Path("learning/N12/pilot.csv").read_text(encoding="utf-8").splitlines()


def test_blank_and_partial_week_never_claim_usefulness() -> None:
    data = sheet()
    assert "Recorded 0/7" in report(data)
    for slot in range(1, 8):
        data[slot] = f"{slot},2026-01-0{slot},,,,,,,"
    assert "Planned 7/7" in report(data)
    assert "Recorded 0/7" in report(data)
    assert "Safety data pending" in report(data)
    for slot in range(1, 6):
        data[slot] = f"{slot},2026-01-0{slot},1,1,1,3,0,100,0"
    assert "incomplete" in report(data)
    assert "Recorded 5/7" in report(data)
    data[6] = "6,2026-01-06,0,0,0,5,0,0,0"
    data[7] = "7,2026-01-07,0,0,0,5,0,0,1"
    result = report(data)
    assert "delivered 5/7, useful 5/7" in result
    assert "target (5/7) met" in result
    assert "100.00 micros" in result
    assert "Unauthorized actions reported 1" in result
    data[1] = "1,2026-01-01,1,0,1,3,0,,0"
    assert "target (5/7) missed" in report(data)
    assert "briefing unknown" in report(data)


@pytest.mark.parametrize(
    "row",
    [
        "2,2026-01-01,1,1,0,0,0,0,0",
        "2,2026-01-02,0,1,0,0,0,0,0",
        "2,2026-01-02,1,1,0,0,-1,0,0",
        "2,2026-01-02,1,1,0,0,0,0",
        "2,,1,1,0,0,0,0,0",
    ],
)
def test_invalid_pilot_data(row: str) -> None:
    data = sheet()
    data[1] = "1,2026-01-01,1,1,0,0,0,0,0"
    data[2] = row
    with pytest.raises(ValueError):
        report(data)
