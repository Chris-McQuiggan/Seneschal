"""The days that people name, "tomorrow", "next Friday", "the 5th of March", and the times."""

from __future__ import annotations

import re
from collections.abc import Mapping

from whenever import Date

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
#: A day that has the same name every year, as "12-25": the names are the language's.
_FEAST = re.compile(r"(\d\d)-(\d\d)")
#: How many months ahead a date is looked for: the 29th of February may be years away.
_MONTHS = 48


def named(name: str, today: Date) -> Date | None:
    """The day that a sentence's name of one means: "today", "tomorrow", "day-after", "monday",
    which is the next one and never today, "next-monday", which is the one of next week, "12-25"
    and an ISO date. None for anything else."""
    weekday = today.day_of_week().value  # Monday is 1
    if name in {"today", "tomorrow", "day-after"}:
        return today.add(days=("today", "tomorrow", "day-after").index(name))
    if name in WEEKDAYS:
        return today.add(days=(WEEKDAYS.index(name) - weekday) % 7 + 1)
    if name.removeprefix("next-") in WEEKDAYS:
        return today.add(days=8 - weekday + WEEKDAYS.index(name.removeprefix("next-")))
    if feast := _FEAST.fullmatch(name):
        return numbered(int(feast[2]), int(feast[1]), today)
    try:
        return Date.parse_iso(name)
    except ValueError:
        return None


def numbered(day: int, month: int | None, today: Date) -> Date | None:
    """The next "5th", or "5th of March", which may be today. None when there is no such day."""
    first = today.replace(day=1)
    for n in range(_MONTHS):
        of = first.add(months=n)
        if month in {None, of.month}:
            try:
                date = of.replace(day=day)
            except ValueError:  # that month has no such day
                continue
            if date >= today:
                return date
    return None


def easter(year: int) -> Date:
    """Easter Sunday in the Gregorian calendar (the anonymous Gregorian algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    el = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * el) // 451
    month, day = divmod(h + el - 7 * m + 114, 31)
    return Date(year, month, day + 1)


def clock_time(said: Mapping[str, object], prefix: str = "") -> tuple[int | None, int]:
    """The hour and the minute that a tool was given, by those names after a prefix. "Quarter to
    four" is hour 4 and minute -15, which is of the hour before. No hour when none was said."""
    at, past = said.get(f"{prefix}hour"), said.get(f"{prefix}minute")
    if not isinstance(at, int):
        return None, 0
    past = past if isinstance(past, int) else 0
    if past < 0:
        return (at - 1) % 24 or 12, past + 60
    return at % 24, past


__all__ = ["WEEKDAYS", "clock_time", "easter", "named", "numbered"]
