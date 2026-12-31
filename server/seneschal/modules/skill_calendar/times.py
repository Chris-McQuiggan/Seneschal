"""Which days and times a request about a calendar means."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal, cast

from whenever import Date, Time, ZonedDateTime

from seneschal.api import formatting
from seneschal.api.days import clock_time, named, numbered
from seneschal.modules.skill_calendar.diary import Slot

type Part = Literal["morning", "afternoon", "evening", "night"]

#: The hours of each part of a day; 24 and more are of the next day.
PARTS: Final[dict[Part, tuple[int, int]]] = {
    "morning": (5, 12),
    "afternoon": (12, 18),
    "evening": (17, 24),
    "night": (18, 28),
}
#: The names of today's parts, and what they are called when they are said back.
TODAYS: Final[dict[str, Part]] = {
    "this-morning": "morning",
    "this-afternoon": "afternoon",
    "this-evening": "evening",
    "tonight": "night",
}
MONTHS: Final = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
#: What several days are called.
SPANS: Final = {
    "weekend": "this weekend",
    "next-weekend": "next weekend",
    "week": "this week",
    "next-week": "next week",
    "days": "in the next few days",
    "next-month": "next month",
    "month": "this month",
}
#: "At one" to "at six" are in the afternoon, unless it is said.
AFTERNOON = 6
#: How long something is that nobody said the length of, in minutes.
USUAL = 60


@dataclass(frozen=True)
class Window:
    """The time that a question is about."""

    start: ZonedDateTime
    end: ZonedDateTime
    #: As it is said: "on Friday evening".
    phrase: str
    #: Whether it is of today, some of which is over.
    today: bool = False
    #: Whether it is more than one day.
    several: bool = False


class Clock:
    def __init__(self, now: ZonedDateTime) -> None:
        self.now = now
        self.today = now.date()
        self.zone = now.tz_id or "UTC"

    def midnight(self, day: Date) -> ZonedDateTime:
        return self.at(day, 0)

    def at(self, day: Date, hour: int, minute: int = 0) -> ZonedDateTime:
        on = day.add(days=hour // 24).at(Time(hour % 24, minute))
        return on.assume_tz(self.zone)  # pyright: ignore[reportUnknownMemberType]

    def _days(self, said: Mapping[str, object]) -> tuple[Date, Date] | None:
        """The first and the last day that a request names; None when it names none."""
        name = said.get("day")
        if isinstance(date := said.get("date"), int):
            month = said.get("month")
            on = numbered(date, month if isinstance(month, int) else None, self.today)
            return None if on is None else (on, on)
        if isinstance(month := said.get("month"), int):  # "in March"
            year = self.today.year + (month < self.today.month)
            first = Date(year, month, 1)
            return max(first, self.today), first.add(months=1).subtract(days=1)
        if not isinstance(name, str):
            return (self.today, self.today) if said.get("part") else None
        weekday = self.today.day_of_week().value  # Monday is 1
        monday = self.today.subtract(days=weekday - 1)
        match name:
            case "weekend":
                return max(monday.add(days=5), self.today), monday.add(days=6)
            case "next-weekend":
                return monday.add(days=12), monday.add(days=13)
            case "week":
                return self.today, self.today.add(days=6)
            case "next-week":
                return monday.add(days=7), monday.add(days=13)
            case "days":
                return self.today.add(days=1), self.today.add(days=3)
            case "month":
                first = self.today.replace(day=1).add(months=1)
                return self.today, first.subtract(days=1)
            case "next-month":
                first = self.today.replace(day=1).add(months=1)
                return first, first.add(months=1).subtract(days=1)
            case _:
                on = named(name, self.today)
                return None if on is None else (on, on)

    def window(self, said: Mapping[str, object]) -> Window | None:
        """The time that a question is about; None when it names none."""
        if (at := self._at_times(said)) is not None:
            return at
        days = self._days(said)
        if days is None:
            return None
        first, last = days
        name = str(said.get("part") or "")
        part = TODAYS.get(name) or cast("Part | None", name or None)
        start, end = self.midnight(first), self.midnight(last.add(days=1))
        if part is not None and first == last:
            begins, ends = PARTS[part]
            start, end = self.at(first, begins), self.at(first, ends)
            if end <= self.now and "day" not in said and "date" not in said:
                # "What's on in the morning?", in the afternoon.
                first = first.add(days=1)
                start, end = self.at(first, begins), self.at(first, ends)
        today = first == self.today
        if today and start < self.now < end:
            start = self.now
        phrase = SPANS.get(str(said.get("day"))) or self.phrase(first, part)
        if "month" in said and "date" not in said:
            phrase = f"in {MONTHS[first.month - 1]}"
        return Window(start, end, phrase, today, several=first != last)

    def _at_times(self, said: Mapping[str, object]) -> Window | None:
        """The time that a question is about when it says one: "at three on Friday" is an hour then,
        and "after six" the rest of the day. None when it says none, or is about several days."""
        if clock_time(said)[0] is None:
            return None
        first, last = self._days(said) or (self.today, self.today)
        slot = self.slot(said, (first, first))
        if slot is None or slot.all_day or first != last:
            return None
        onwards = said.get("onwards") is not None
        if not onwards and slot.end <= self.now and not {"day", "date", "part"} & set(said):
            first = first.add(days=1)  # "am I free at nine?", in the evening
            slot = self.slot(said, (first, first)) or slot
        end = self.midnight(first.add(days=1)) if onwards else slot.end
        start = formatting.clock(slot.start.hour, slot.start.minute)
        times = f"at {start}"
        if onwards:
            times = f"after {start}"
        elif clock_time(said, "to_")[0] is not None or said.get("length"):
            times = f"from {start} to {formatting.clock(end.hour, end.minute)}"
        return Window(slot.start, end, f"{self.phrase(first)} {times}")

    def phrase(self, day: Date, part: Part | None = None) -> str:
        """A day, or a part of it, as it is said after what is on: "tomorrow morning"."""
        if part is not None and day == self.today:
            return "tonight" if part == "night" else f"this {part}"
        called = formatting.relative(day, self.today)
        whole = f"{called} {part}" if part else called
        return whole if called in {"today", "tomorrow", "yesterday"} else f"on {whole}"

    # What is to be added.

    def day(self, said: Mapping[str, object]) -> tuple[Date, Date] | None:
        return self._days(said)

    def slot(self, said: Mapping[str, object], days: tuple[Date, Date]) -> Slot | None:
        """The time that something new takes; None when it is not said."""
        first, last = days
        if said.get("all_day"):
            return Slot(self.midnight(first), self.midnight(last.add(days=1)), all_day=True)
        hour, minute = clock_time(said)
        if hour is None:
            return None
        half, name = _text(said, "half"), _text(said, "part")
        part = TODAYS.get(name or "", name)
        if half is None and part is not None:
            half = "am" if part == "morning" else "pm"
        to_hour, to_minute = clock_time(said, "to_")
        to_half = _text(said, "to_half")
        start = self._starts(first, (hour, minute), half)
        if to_hour is not None and half is None and to_half is not None:
            # "From seven to nine in the evening" says it for both, "from ten to one pm" does not.
            both = self._starts(first, (hour, minute), to_half)
            if both < self._ends(both, (to_hour, to_minute), to_half) < both.add(hours=12):
                start = both
        if to_hour is not None:
            return Slot(start, self._ends(start, (to_hour, to_minute), to_half))
        length = said.get("length")
        return Slot(start, start.add(minutes=length if isinstance(length, int) else USUAL))

    def _starts(self, day: Date, clock: tuple[int, int], half: str | None) -> ZonedDateTime:
        hour, minute = clock
        if half is not None and 1 <= hour <= 12:
            return self.at(day, hour % 12 + (12 if half == "pm" else 0), minute)
        if 1 <= hour <= AFTERNOON:
            hour += 12
        at = self.at(day, hour, minute)
        if half is None and hour < 12 and at < self.now:  # "at nine", said at noon
            later = self.at(day, hour + 12, minute)
            return later if later > self.now else at
        return at

    def _ends(
        self, start: ZonedDateTime, clock: tuple[int, int], half: str | None
    ) -> ZonedDateTime:
        """The first such time after the start: "until two" is in the night for a party at ten."""
        hour, minute = clock
        if half is not None and 1 <= hour <= 12:
            hours = [hour % 12 + (12 if half == "pm" else 0)]
        elif hour <= 12:
            hours = [hour % 12, hour % 12 + 12]
        else:
            hours = [hour]
        day = start.date()
        ends = [self.at(day, h + more, minute) for more in (0, 24) for h in hours]
        return min(at for at in ends if at > start)


def _text(said: Mapping[str, object], name: str) -> str | None:
    value = said.get(name)
    return value if isinstance(value, str) and value else None
