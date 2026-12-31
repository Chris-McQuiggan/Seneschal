"""Which calendars there are, and what is read from them."""

from __future__ import annotations

from typing import Any

import pytest
from whenever import Date, ZonedDateTime

from seneschal.api import HomeAssistantError, HomeAssistantUnavailable
from seneschal.modules.skill_calendar import diary
from seneschal.modules.skill_calendar.diary import Can, Diary
from tests.fakes.calendars import CalendarsHa, event
from tests.fakes.host import FakeHost

ZONE = "Europe/London"
START = ZonedDateTime(2027, 3, 26, tz=ZONE)
END = ZonedDateTime(2027, 3, 30, tz=ZONE)


def home(**events: list[Any]) -> tuple[Diary, CalendarsHa, FakeHost]:
    """The calendars by the last part of their IDs."""
    host = FakeHost()
    ha = host.ha = CalendarsHa()
    for name, found in events.items():
        ha.calendar(f"calendar.{name}", name.title(), *found)
    return Diary(host), ha, host


async def test_events_come_in_order_with_whole_days_first() -> None:
    home_, _, _ = home(
        family=[
            event("Dentist", "2027-03-26T15:00:00+00:00", "2027-03-26T16:00:00+00:00"),
            event("Bins", "2027-03-26", "2027-03-27", location=" "),
        ],
        sam=[
            event(
                "Swimming",
                "2027-03-26T09:00:00+00:00",
                "2027-03-26T10:00:00+00:00",
                location="The pool",
            )
        ],
    )
    read = await home_.read(["calendar.family", "calendar.sam"], START, END)
    assert [(e.title, e.all_day, e.place) for e in read.events] == [
        ("Bins", True, None),
        ("Swimming", False, "The pool"),
        ("Dentist", False, None),
    ]
    assert read.missing == ()


async def test_days_are_those_of_the_household() -> None:
    home_, _, _ = home(
        family=[
            # The clocks go forward on the 28th: this day has 23 hours.
            event("Fair", "2027-03-28", "2027-03-29"),
            event("Party", "2027-03-27T22:00:00+00:00", "2027-03-28T02:00:00+01:00"),
            event("Film", "2027-03-29T19:00:00+00:00", "2027-03-29T23:00:00+00:00"),
        ]
    )
    party, fair, film = (await home_.read(["calendar.family"], START, END)).events
    days = [Date(2027, 3, n) for n in (26, 27, 28, 29, 30)]
    assert [fair.is_on(d) for d in days] == [False, False, True, False, False]
    assert [party.is_on(d) for d in days] == [False, True, True, False, False]
    assert [film.is_on(d) for d in days] == [False, False, False, True, False]  # until midnight
    assert film.start.hour == 20


async def test_a_slow_or_failing_calendar_does_not_keep_the_others_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(diary, "WAIT_S", 0.05)
    home_, ha, _ = home(family=[event("Bins", "2027-03-26", "2027-03-27")], slow=[], gone=[])
    ha.fail = {"calendar.slow": None, "calendar.gone": HomeAssistantError("not_found", "gone")}
    read = await home_.read(["calendar.slow", "calendar.family", "calendar.gone"], START, END)
    assert [e.title for e in read.events] == ["Bins"]
    assert read.missing == ("calendar.slow", "calendar.gone")
    with pytest.raises(HomeAssistantUnavailable):
        await home_.read(["calendar.slow"], START, END)
    with pytest.raises(HomeAssistantError):
        await home_.read(["calendar.gone"], START, END)


async def test_a_denied_calendar_is_neither_read_nor_offered() -> None:
    home_, ha, host = home(secret=[], family=[])
    ha.calendar("calendar.bin_days", None, features=None, state="unavailable")
    host.denied = {"calendar.secret"}
    found = await home_.all()
    assert [(c.name, c.here) for c in found] == [("bin days", False), ("Family", True)]
    assert Can.ADD in found[1].can
    assert Can.ADD not in found[0].can
    read = await home_.read(["calendar.secret", "calendar.family"], START, END)
    assert read.missing == ("calendar.secret",)


async def test_what_cannot_be_read_is_left_out() -> None:
    home_, _, _ = home(
        family=[
            event("", "2027-03-26", "2027-03-27"),
            event("No day", "soon", "later"),
            "nonsense",
            event("Reminder", "2027-03-26T10:00:00+00:00", "2027-03-26T10:00:00+00:00"),
        ]
    )
    (only,) = (await home_.read(["calendar.family"], START, END)).events
    at = only.start.to_instant()
    assert only.overlaps(at, at.add(hours=1))
    assert not only.overlaps(at.subtract(hours=1), at)
