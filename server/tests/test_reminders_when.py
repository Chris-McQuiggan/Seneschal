"""When an alarm or a reminder is for."""

from __future__ import annotations

import pytest
from whenever import Time, ZonedDateTime

from seneschal.modules.skill_reminders.when import PARTS, Missing, Reading, When, days_of, rule_for

ZONE = "Europe/London"
#: A Wednesday.
NOON = ZonedDateTime(2027, 1, 6, 12, tz=ZONE)
LATE = ZonedDateTime(2027, 1, 6, 22, tz=ZONE)


def read(said: dict[str, object], now: ZonedDateTime = NOON, *, alarm: bool = False) -> str:
    """The time that is meant, as "Thu 07:00", with its rule."""
    when = Reading(now, alarm=alarm).when(said)
    if isinstance(when, Missing):
        return when.value
    day = when.at.date()
    away = int(now.date().until(day, total="days"))
    name = day.day_of_week().name[:3].title() + (f" {day.day}" if away > 7 else "")
    return f"{name} {when.at.time().format_iso()[:5]}" + (f" {when.rule}" if when.rule else "")


@pytest.mark.parametrize(
    ("said", "alarm", "reminder"),
    [
        ({"hour": 7}, "Thu 07:00", "Wed 19:00"),
        ({"hour": 11}, "Thu 11:00", "Wed 23:00"),
        ({"hour": 3}, "Wed 15:00", "Wed 15:00"),
        ({"hour": 7, "half": "pm"}, "Wed 19:00", "Wed 19:00"),
        ({"hour": 7, "part": "evening"}, "Wed 19:00", "Wed 19:00"),
        ({"hour": 7, "part": "morning"}, "Thu 07:00", "Thu 07:00"),
        ({"hour": 19, "minute": 30}, "Wed 19:30", "Wed 19:30"),
        ({"hour": 8, "minute": -15}, "Thu 07:45", "Wed 19:45"),
        ({"hour": 12, "half": "pm"}, "Thu 12:00", "Thu 12:00"),
        ({"hour": 0}, "Thu 00:00", "Thu 00:00"),
        ({"hour": 0, "part": "tonight"}, "Thu 00:00", "Thu 00:00"),
        ({"hour": 1, "part": "tonight"}, "Thu 01:00", "Thu 01:00"),
        ({"hour": 11, "part": "tonight"}, "Wed 23:00", "Wed 23:00"),
        ({"hour": 7, "day": "tomorrow"}, "Thu 07:00", "half"),
        ({"hour": 6, "day": "tomorrow"}, "Thu 06:00", "half"),
        ({"hour": 6, "half": "am", "day": "tomorrow"}, "Thu 06:00", "Thu 06:00"),
        ({"hour": 6, "half": "pm", "day": "tomorrow"}, "Thu 18:00", "Thu 18:00"),
        ({"hour": 6, "part": "evening", "day": "tomorrow"}, "Thu 18:00", "Thu 18:00"),
        ({"hour": 18, "day": "tomorrow"}, "Thu 18:00", "Thu 18:00"),
        ({"hour": 2, "day": "tomorrow"}, "half", "half"),
        ({"hour": 12, "day": "tomorrow"}, "Thu 12:00", "Thu 12:00"),
        ({"hour": 7, "day": "today"}, "past", "Wed 19:00"),
        ({"hour": 9, "half": "am", "day": "today"}, "past", "past"),
        ({"hour": 7, "day": "friday"}, "Fri 07:00", "half"),
        ({"hour": 7, "date": 20}, "Wed 20 07:00", "half"),
        ({"hour": 7, "date": 31, "month": 6}, "day", "day"),
        ({"minutes": 20}, "Wed 12:20", "Wed 12:20"),
        ({"hours": 1, "minutes": 30}, "Wed 13:30", "Wed 13:30"),
        ({"day": "tomorrow"}, "time", "time"),
        ({}, "time", "time"),
        ({"part": "evening", "day": "tomorrow"}, "Thu 19:00", "Thu 19:00"),
        ({"part": "morning"}, "Thu 08:00", "Thu 08:00"),
        ({"part": "this-morning"}, "past", "past"),
        ({"part": "tonight"}, "Wed 20:00", "Wed 20:00"),
        ({"every": "day", "hour": 7}, "Thu 07:00 FREQ=DAILY", "half"),
        ({"every": "day", "hour": 7, "half": "pm"}, *["Wed 19:00 FREQ=DAILY"] * 2),
        (
            {"every": "weekdays", "hour": 7, "half": "am"},
            "Thu 07:00 FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR",
            "Thu 07:00 FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR",
        ),
        (
            {"every": "weekends", "hour": 9, "half": "am"},
            "Sat 09:00 FREQ=WEEKLY;BYDAY=SA,SU",
            "Sat 09:00 FREQ=WEEKLY;BYDAY=SA,SU",
        ),
        (
            {"every": "thursday,monday", "part": "evening"},
            "Thu 19:00 FREQ=WEEKLY;BYDAY=MO,TH",
            "Thu 19:00 FREQ=WEEKLY;BYDAY=MO,TH",
        ),
        # Later today, and next week when it is over.
        ({"every": "wednesday", "hour": 3, "half": "pm"}, *["Wed 15:00 FREQ=WEEKLY;BYDAY=WE"] * 2),
        ({"every": "wednesday", "hour": 9, "half": "am"}, *["Wed 09:00 FREQ=WEEKLY;BYDAY=WE"] * 2),
        ({"every": "day"}, "time", "time"),
        ({"every": "never", "hour": 7}, "day", "day"),
    ],
)
def test_what_is_said_at_noon(said: dict[str, object], alarm: str, reminder: str) -> None:
    assert (read(said, alarm=True), read(said)) == (alarm, reminder)


def test_what_is_said_late() -> None:
    assert read({"hour": 7}, LATE) == "Thu 07:00"
    assert read({"hour": 11}, LATE) == "Wed 23:00"
    assert read({"part": "tonight"}, LATE) == "past"
    assert read({"part": "evening"}, LATE) == "Thu 19:00"


def test_the_clocks_change() -> None:
    before = ZonedDateTime(2027, 3, 27, 22, tz=ZONE)
    when = Reading(before, alarm=True).when({"hour": 7})
    assert isinstance(when, When)
    assert when.at == ZonedDateTime(2027, 3, 28, 7, tz=ZONE)
    # Eight hours is eight hours, whatever the clock shows.
    when = Reading(before).when({"hours": 8})
    assert isinstance(when, When)
    assert when.at == ZonedDateTime(2027, 3, 28, 7, tz=ZONE)


def test_a_part_of_the_day_at_another_time() -> None:
    parts = {**PARTS, "evening": Time(18, 30)}
    when = Reading(NOON, parts=parts).when({"part": "evening"})
    assert isinstance(when, When)
    assert when.at.time() == Time(18, 30)


@pytest.mark.parametrize(
    ("rule", "days"),
    [
        ("FREQ=DAILY", "mo tu we th fr sa su"),
        ("FREQ=WEEKLY;BYDAY=SA,MO", "mo sa"),
        ("FREQ=WEEKLY;INTERVAL=1;WKST=MO;BYDAY=TU", "tu"),
        ("FREQ=WEEKLY", "we"),
        # Not by days of the week alone.
        ("FREQ=WEEKLY;INTERVAL=2;BYDAY=TU", ""),
        ("FREQ=DAILY;COUNT=5", ""),
        ("FREQ=WEEKLY;BYDAY=TU;UNTIL=20270601T000000", ""),
        ("FREQ=MONTHLY;BYDAY=1MO", ""),
        ("FREQ=WEEKLY;BYDAY=1MO", ""),
        ("FREQ=MONTHLY", ""),
        ("", ""),
    ],
)
def test_the_days_of_a_rule(rule: str, days: str) -> None:
    found = days_of(rule, NOON)
    assert " ".join(day[:2] for day in found) == days
    if found:
        assert days_of(rule_for(found), NOON) == found
