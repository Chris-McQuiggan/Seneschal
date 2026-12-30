"""Which times a request is about. The words for them are in `sentences/`."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal, cast

from whenever import Date, Instant, ZonedDateTime

from seneschal.api import PartOfDay
from seneschal.modules.skill_weather.forecast import moment

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
#: The hours of each part of a day; 24 and more are of the next day.
PARTS: Final[dict[PartOfDay, tuple[int, int]]] = {
    "morning": (6, 12),
    "afternoon": (12, 18),
    "evening": (18, 22),
    "night": (18, 30),
}
#: The names of today's parts, which are today's whatever day was spoken of before.
TODAYS: Final[dict[str, PartOfDay]] = {
    "this-morning": "morning",
    "this-afternoon": "afternoon",
    "this-evening": "evening",
    "tonight": "night",
}
#: From this hour, what is left of the day is the night, and people ask about tomorrow too.
LATE = 20
#: The names of days that no forecast goes to, such as next month, and how many days those are.
FAR, FAR_DAYS = "far", 60
#: A day that has the same name every year, as "12-25": the names are the language's.
_FEAST = re.compile(r"(\d\d)-(\d\d)")
#: The name of the day after the one that was spoken of last.
FOLLOWING = "following"

type Span = Literal["weekend", "week", "next_week", "days"]


@dataclass(frozen=True)
class Period:
    """A moment, a day, or a part of one."""

    start: Instant
    end: Instant
    #: The day it is said to be on: a night's is the one that it begins on, but for one that has
    #: begun already it is today.
    date: Date
    part: PartOfDay | None = None
    #: Whether it is what is left of today.
    rest: bool = False
    #: Whether it is now, and not another moment.
    now: bool = False
    #: Whether it is only the next hour or few, which are of the rest of today too.
    soon: bool = False

    @property
    def moment(self) -> bool:
        return self.start == self.end


@dataclass(frozen=True)
class When:
    periods: tuple[Period, ...]
    #: What several days are called.
    span: Span | None = None


class Clock:
    """Now, at home, and what people call the times from then on."""

    def __init__(self, now: ZonedDateTime) -> None:
        self.now = now
        self.at = now.to_instant()
        self.today = now.date()
        self.zone = now.tz_id or "UTC"

    def said(self, arguments: Mapping[str, object]) -> When | None:
        """The times that a sentence's `day`, `part`, `hour`, `ahead` and the like name: None when
        it names none."""
        day, named = _text(arguments, "day"), _text(arguments, "part")
        part = TODAYS.get(named or "") or cast("PartOfDay | None", named)
        if (ahead := _whole(arguments, "ahead")) is not None:
            return When((self._moment(self.at.add(minutes=ahead)),))
        if (within := _whole(arguments, "within")) is not None:
            until = self.at.add(minutes=within)
            return When((Period(self.at, until, self.today, rest=True, soon=True),))
        if (hour := _whole(arguments, "hour")) is not None:
            minute, half = _whole(arguments, "minute") or 0, _text(arguments, "half")
            return When((self._hour(day, part, hour, minute, half),))
        if (date := _whole(arguments, "date")) is not None:
            return When((self.day(self._dated(date, _whole(arguments, "month"))),))
        if day == "now":
            return When((Period(self.at, self.at, self.today, now=True),))
        if day == "today" and part is None:
            return When((self.night(),) if self.now.hour >= LATE else (self.rest(),))
        if part is not None:
            if day is None and named == "morning" and self.now.hour >= PARTS["morning"][0]:
                day = "tomorrow"  # today's is "this morning"
            return When((self._part(day, part),))
        return None if day is None else self._days(day)

    def unsaid(self) -> When:
        """What people ask about who name no time: the rest of the day, and late in the evening the
        night and tomorrow."""
        if self.now.hour >= LATE:
            return When((self.night(), self.day(self.today.add(days=1))))
        return When((self.rest(),))

    # Each of them.

    def rest(self) -> Period:
        return Period(self.at, moment(self.today, 24, self.zone), self.today, rest=True)

    def night(self) -> Period:
        return self._part("today", "night")

    def day(self, date: Date) -> Period:
        if date == self.today:
            return self.rest()
        return Period(moment(date, 0, self.zone), moment(date, 24, self.zone), date)

    def date_of(self, at: Instant) -> Date:
        return at.to_tz(self.zone).date()  # pyright: ignore[reportUnknownMemberType]

    def _moment(self, at: Instant) -> Period:
        return Period(at, at, self.date_of(at))

    def _part(self, day: str | None, part: PartOfDay) -> Period:
        """A part of a day: of the next day that has it, where today's is over."""
        date = self.today if day in {None, "today"} else self.date(day or "")
        first, last = PARTS[part]
        if date == self.today and part == "night" and self.now.hour < last - 24:
            return Period(self.at, moment(date, last - 24, self.zone), date, part)
        start, end = moment(date, first, self.zone), moment(date, last, self.zone)
        if end <= self.at:
            date = date.add(days=1)
            start, end = moment(date, first, self.zone), moment(date, last, self.zone)
        return Period(max(start, self.at), end, date, part)

    def _hour(
        self, day: str | None, part: PartOfDay | None, hour: int, minute: int, half: str | None
    ) -> Period:
        """The time a clock shows: "at five" is the next five o'clock that people are up at."""
        if part is not None and half is None:
            half = "am" if part == "morning" else "pm"
        if half is not None and hour <= 12:
            hours = [hour % 12 + (12 if half == "pm" else 0)]
        elif 1 <= hour <= 12:
            hours = [hour % 12, hour % 12 + 12]
        else:
            hours = [hour]
        usual = next((h for h in hours if 7 <= h < 19), hours[0])
        date = self.today if day in {None, "today", "now"} else self.date(day or "")
        at = [moment(date, h, self.zone).add(minutes=minute) for h in hours]
        if date != self.today:
            return self._moment(at[hours.index(usual)])
        if (left := next((one for one in at if one > self.at), None)) is not None:
            return self._moment(left)
        tomorrow = moment(date.add(days=1), usual, self.zone)
        return self._moment(tomorrow.add(minutes=minute))

    def date(self, name: str) -> Date:
        """The day of a name: "monday" is the next one, and "next-monday" the one of next week."""
        today = self.today.day_of_week().value  # Monday is 1
        if name == "tomorrow":
            return self.today.add(days=1)
        if name == "day-after":
            return self.today.add(days=2)
        if name in WEEKDAYS:
            return self.today.add(days=(WEEKDAYS.index(name) - today) % 7 + 1)
        if name.removeprefix("next-") in WEEKDAYS:
            named = WEEKDAYS.index(name.removeprefix("next-"))
            return self.today.add(days=8 - today + named)
        if name == FAR:
            return self.today.add(days=FAR_DAYS)
        if feast := _FEAST.fullmatch(name):
            return self._dated(int(feast[2]), int(feast[1]))
        try:
            return Date.parse_iso(name)
        except ValueError:
            return self.today

    def _dated(self, day: int, month: int | None) -> Date:
        """The next "5th", or "5th of March"."""
        first = self.today.replace(day=1)
        for n in range(48):  # the 29th of February may be years away
            of = first.add(months=n)
            if month in {None, of.month}:
                try:
                    date = of.replace(day=day)
                except ValueError:  # that month has no such day
                    continue
                if date >= self.today:
                    return date
        return self.today.add(days=FAR_DAYS)

    def _days(self, name: str) -> When:
        today = self.today.day_of_week().value
        late = self.now.hour >= LATE
        match name:
            case "next-weekend":
                saturday = self.today.add(days=13 - today)
                return When((self.day(saturday), self.day(saturday.add(days=1))))
            case "weekend":
                saturday = self.today.add(days=6 - today)
                days = [saturday, saturday.add(days=1)]
                left = [day for day in days if day > self.today or (day == self.today and not late)]
                if not left:  # late on a Sunday
                    left = [day.add(days=7) for day in days]
                return When(tuple(self.day(day) for day in left), span="weekend")
            case "week":
                first = self.today.add(days=1) if late else self.today
                return self._several(first, 7, "week")
            case "next-week":
                return self._several(self.today.add(days=8 - today), 7, "next_week")
            case "days":
                return self._several(self.today.add(days=1), 3, "days")
            case _:
                return When((self.day(self.date(name)),))

    def _several(self, first: Date, many: int, span: Span) -> When:
        return When(tuple(self.day(first.add(days=n)) for n in range(many)), span=span)


def _text(arguments: Mapping[str, object], name: str) -> str | None:
    value = arguments.get(name)
    return value if isinstance(value, str) and value else None


def _whole(arguments: Mapping[str, object], name: str) -> int | None:
    value = arguments.get(name)
    return value if isinstance(value, int) else None
