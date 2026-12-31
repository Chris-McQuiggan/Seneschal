"""When an alarm or a reminder is for: a time, a day and the days that it repeats on, from what was
said."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import Final

from whenever import Date, Time, ZonedDateTime

from seneschal.api.days import WEEKDAYS, clock_time, named, numbered

#: At what hour each part of the day is, unless the administrator chose another time.
PARTS: Final[Mapping[str, Time]] = {
    "morning": Time(8),
    "lunchtime": Time(12),
    "afternoon": Time(15),
    "evening": Time(19),
    "night": Time(20),
}
#: The names of today's parts.
TODAYS: Final = {
    "this-morning": "morning",
    "this-afternoon": "afternoon",
    "this-evening": "evening",
    "tonight": "night",
}
#: The days that a name for several stands for.
REPEATS: Final = {
    "day": WEEKDAYS,
    "weekdays": WEEKDAYS[:5],
    "weekends": WEEKDAYS[5:],
}
#: An hour from here to eleven is in the morning for an alarm.
ALARM_MORNING = 5
#: Until when "one tonight" is after midnight.
NIGHT_ENDS = 5
#: How many days ahead a time is looked for: one week, and today's again.
_DAYS = 8


class Missing(Enum):
    """Why there is no time."""

    TIME = "time"
    #: Whether it is before or after noon, on another day than today.
    HALF = "half"
    #: It is over already.
    PAST = "past"
    #: No such day, such as the 31st of June.
    DAY = "day"


@dataclass(frozen=True)
class When:
    at: ZonedDateTime
    #: The calendar's rule for one that repeats.
    rule: str | None = None


@dataclass(frozen=True)
class Reading:
    """How times are read at one moment."""

    now: ZonedDateTime
    alarm: bool = False
    parts: Mapping[str, Time] = field(default_factory=lambda: PARTS)

    def when(self, said: Mapping[str, object]) -> When | Missing:
        """The time that was said: `hours`, `minutes` and `seconds` from now, or `hour` and
        `minute` with a `half` ("am") or a `part` of the day, on a `day` or a `date` of a `month`,
        or on `every` one of some days."""
        hours, minutes, seconds = (_number(said, n) for n in ("hours", "minutes", "seconds"))
        if hours or minutes or seconds:
            at = self.now.add(hours=hours, minutes=minutes, seconds=seconds)
            return When(at.replace_time(at.time().replace(nanosecond=0)))  # as a calendar keeps it
        if (every := _text(said, "every")) is not None:
            return self._repeated(said, repeated(every.split(",")))
        today, day = self.now.date(), self.day(said)
        if day is None and ("day" in said or "date" in said):
            return Missing.DAY
        if day is None and _text(said, "part") in TODAYS:
            day = today
        times = self._times(said, day)
        if not times:
            return Missing.TIME
        if len(times) > 1 and day not in {None, today}:
            return Missing.HALF
        days = [today, today.add(days=1)] if day is None else [day]
        coming = [at for on in days for time in times if (at := self._at(on, *time)) > self.now]
        return When(min(coming)) if coming else Missing.PAST

    def day(self, said: Mapping[str, object]) -> Date | None:
        """The day that is named; None when none is, or when there is no such day."""
        date, month, name = said.get("date"), said.get("month"), _text(said, "day")
        today = self.now.date()
        if isinstance(date, int):
            return numbered(date, month if isinstance(month, int) else None, today)
        return None if name is None else named(name, today)

    def _repeated(self, said: Mapping[str, object], days: tuple[str, ...]) -> When | Missing:
        if not days:
            return Missing.DAY
        # On other days than today, so that "every day at seven" does not depend on the hour.
        times = self._times(said, Date.MAX)
        if not times:
            return Missing.TIME
        if len(times) > 1:
            return Missing.HALF
        today = self.now.date()
        on = [today.add(days=n) for n in range(_DAYS)]
        [(hour, minute)] = times
        first = min(
            at
            for day in on
            if WEEKDAYS[day.day_of_week().value - 1] in days
            and (at := self._at(day, hour % 24, minute)) > self.now
        )
        return When(first, rule_for(days))

    def _times(self, said: Mapping[str, object], day: Date | None) -> list[tuple[int, int]]:
        """The hours and minutes that a time may be; more than one where the clock shows it twice.
        An hour of 24 or more is in the night after that day."""
        half, name = _text(said, "half"), _text(said, "part")
        part = TODAYS.get(name or "", name)
        hour, minute = clock_time(said)
        if hour is None:
            usual = self.parts.get(part or "")
            return [] if usual is None else [(usual.hour, usual.minute)]
        if half is not None and 1 <= hour <= 12:
            return [(hour % 12 + (12 if half == "pm" else 0), minute)]
        if hour == 0:
            return [(24, minute)] if day is not None else [(0, minute)]
        if hour > 12:
            return [(hour, minute)]
        early, late = hour % 12, hour % 12 + 12
        if part == "night" and early < NIGHT_ENDS:
            return [(early + 24, minute)]
        if part == "morning":
            return [(early, minute)]
        if part is not None:
            return [(late, minute)]
        if self.alarm and early >= ALARM_MORNING:
            return [(early, minute)]
        if hour == 12 and day not in {None, self.now.date()}:  # nobody says that of midnight
            return [(late, minute)]
        return [(early, minute), (late, minute)]

    def _at(self, day: Date, hour: int, minute: int) -> ZonedDateTime:
        on = day.add(days=hour // 24).at(Time(hour % 24, minute))
        zone = self.now.tz_id or "UTC"
        return on.assume_tz(zone)  # pyright: ignore[reportUnknownMemberType]


def rule_for(days: tuple[str, ...]) -> str:
    """The calendar's rule for what is on some days of every week."""
    if days == WEEKDAYS:
        return "FREQ=DAILY"
    return "FREQ=WEEKLY;BYDAY=" + ",".join(day[:2].upper() for day in days)


def days_of(rule: str, at: ZonedDateTime) -> tuple[str, ...]:
    """The days of the week that a rule means for what is first at a time; none for a rule that
    means anything else, such as every other week, or until some day."""
    split = (part.partition("=") for part in rule.upper().split(";") if part)
    parts = {name: value for name, _, value in split}
    freq, on = parts.pop("FREQ", ""), parts.pop("BYDAY", "")
    parts.pop("WKST", None)
    if parts.pop("INTERVAL", "1") != "1" or parts or freq not in {"DAILY", "WEEKLY"}:
        return ()
    if not on:
        return WEEKDAYS if freq == "DAILY" else (WEEKDAYS[at.day_of_week().value - 1],)
    named_ = set(on.split(","))
    days = tuple(day for day in WEEKDAYS if day[:2].upper() in named_)
    return days if len(days) == len(named_) else ()


def repeated(names: Iterable[str]) -> tuple[str, ...]:
    """The days of the week that some names stand for, in the week's order."""
    days = {day for name in names for day in REPEATS.get(name, (name,))}
    return tuple(day for day in WEEKDAYS if day in days)


def _text(said: Mapping[str, object], name: str) -> str | None:
    value = said.get(name)
    return value if isinstance(value, str) and value else None


def _number(said: Mapping[str, object], name: str) -> int:
    value = said.get(name)
    return value if isinstance(value, int) else 0
