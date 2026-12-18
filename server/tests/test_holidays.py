"""Reading the household's holidays from a Home Assistant calendar (design 5.5)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from whenever import Date

from seneschal.api import HomeAssistantError, HomeAssistantUnavailable
from seneschal.core.holidays import HolidayCalendar, holiday_id, windows

TODAY = Date(2027, 12, 20)


class StubHa:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []
        self.answer: object = None
        self.connected: list[Callable[[], Awaitable[None]]] = []

    async def command(self, type_: str, **payload: object) -> object:
        self.calls.append({"type": type_, **payload})
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def on_connect(self, callback: Callable[[], Awaitable[None]]) -> None:
        self.connected.append(callback)


def events(entity: str, *summaries: str) -> object:
    return {
        "response": {
            entity: {
                "events": [
                    {"start": "2027-12-25", "end": "2027-12-26", "summary": s} for s in summaries
                ]
            }
        }
    }


def test_read_a_year_at_a_time() -> None:
    """Asked for days over three years, the Holiday integration leaves out the middle one."""
    assert windows(TODAY) == [
        (Date(2027, 12, 13), Date(2028, 1, 1)),
        (Date(2028, 1, 1), Date(2029, 1, 1)),
        (Date(2029, 1, 1), Date(2029, 1, 23)),
    ]
    assert windows(Date(2027, 6, 1)) == [
        (Date(2027, 5, 25), Date(2028, 1, 1)),
        (Date(2028, 1, 1), Date(2028, 7, 5)),
    ]


def test_ids_from_names() -> None:
    assert holiday_id("Christmas Day") == "holiday.christmas_day"
    assert holiday_id("Saint Patrick's Day") == "holiday.saint_patricks_day"
    assert holiday_id("1. Mai") == "holiday.day_1_mai"
    assert holiday_id("x" * 100) == "holiday." + "x" * 48


async def test_reading_failing_and_clearing() -> None:
    ha = StubHa()
    entity: list[str | None] = ["calendar.holidays"]
    holidays = HolidayCalendar(ha, lambda: entity[0], lambda: TODAY)
    holidays.attach()
    assert ha.connected == [holidays.refresh]

    ha.answer = events("calendar.holidays", "Christmas Day")
    await holidays.refresh_if_stale()
    assert ha.calls[0] == {
        "type": "call_service",
        "domain": "calendar",
        "service": "get_events",
        "target": {"entity_id": "calendar.holidays"},
        "service_data": {
            "start_date_time": "2027-12-13T00:00:00",
            "end_date_time": "2028-01-01T00:00:00",
        },
        "return_response": True,
    }
    assert holidays.names == {"holiday.christmas_day": "Christmas Day"}
    assert holidays.read_for == ("calendar.holidays", TODAY)
    assert len(ha.calls) == 3
    # Not read again the same day.
    await holidays.refresh_if_stale()
    assert len(ha.calls) == 3

    # A failed read keeps the last holidays for the same calendar, and says why.
    ha.answer = HomeAssistantUnavailable("gone")
    await holidays.refresh()
    assert "gone" in holidays.problem
    assert holidays.names
    ha.answer = {"response": {}}
    await holidays.refresh()
    assert "no events" in holidays.problem
    assert holidays.names

    # Another calendar that cannot be read leaves none of the old one's.
    entity[0] = "calendar.other"
    ha.answer = HomeAssistantError("not_found", "no such entity")
    await holidays.refresh_if_stale()
    assert holidays.names == {}
    assert holidays.read_for is None
    ha.answer = events("calendar.other", "Boxing Day")
    await holidays.refresh_if_stale()
    assert holidays.problem == ""
    assert list(holidays.names) == ["holiday.boxing_day"]

    # A world with no calendar has no holidays, and no problem.
    entity[0] = None
    await holidays.refresh_if_stale()
    assert (holidays.days, holidays.names, holidays.problem) == ({}, {}, "")
    calls = len(ha.calls)
    await holidays.refresh_if_stale()
    assert len(ha.calls) == calls
