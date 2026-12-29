"""Which days and which meal a request is about. The words for them are in `sentences/`; those of
an answer to "for which day?" are here, and are English, like v1."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from whenever import Date, ZonedDateTime

from seneschal.api import DateFact, Fact, TextFact
from seneschal.modules.skill_mealie.kitchen import MEALS

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
#: The hour at which a meal is over: asked about later, with no day, it is the next day's.
OVER = {"breakfast": 11, "lunch": 15, "dinner": 22}
#: Several days at once, to what they are called.
SPANS = {"week": "week", "next-week": "next week", "weekend": "weekend", "days": "next few days"}


@dataclass(frozen=True)
class When:
    first: Date
    last: Date
    #: None for all the meals of a day.
    meal: str | None
    #: What several days are called; None for one day.
    span: str | None
    today: Date

    @classmethod
    def said(cls, day: str | None, meal: str | None, now: ZonedDateTime) -> When:
        """The days of a sentence's `day`, such as "friday", "friday/lunch", "today/night" or
        "week", from now in the household's time zone. An evening's meal is dinner."""
        today = now.date()
        name, _, part = (day or "").partition("/")
        meal = meal or ("dinner" if part == "night" else part) or None
        meal = meal if meal in MEALS else None
        first, last = _days(name, today)
        if not name and meal is not None and now.hour >= OVER.get(meal, 24):
            first = last = today.add(days=1)
        return cls(first, last, meal, SPANS.get(name), today)

    def facts(self) -> dict[str, Fact]:
        """The meal, and the day unless it is today."""
        facts: dict[str, Fact] = {}
        if self.meal is not None:
            facts["meal"] = TextFact(value=self.meal)
        if self.span is not None:
            facts["span"] = TextFact(value=self.span)
        elif self.first != self.today:
            facts["date"] = DateFact.of(self.first)
        return facts


def _days(name: str, today: Date) -> tuple[Date, Date]:
    """The first and the last day of what was said; today for anything else."""
    weekday = today.day_of_week().value  # Monday is 1
    monday = today.add(days=8 - weekday)
    match name:
        case "tomorrow":
            first = last = today.add(days=1)
        case "day-after":
            first = last = today.add(days=2)
        case "days":
            first, last = today, today.add(days=3)
        case "week":  # so that "this week" on a Sunday is not over
            first, last = today, today.add(days=6)
        case "next-week":
            first, last = monday, monday.add(days=6)
        case "weekend":
            first, last = today.add(days=max(0, 6 - weekday)), today.add(days=7 - weekday)
        case _ if name in DAYS:  # the next one, which may be today
            first = last = today.add(days=(DAYS.index(name) + 1 - weekday) % 7)
        case _ if name.removeprefix("next-") in DAYS:
            first = last = monday.add(days=DAYS.index(name.removeprefix("next-")))
        case _:
            first = last = today
    return first, last


def _answers() -> Mapping[str, str]:
    """The answers to "for which day?", with or without a meal: "Friday", "lunch on Friday"."""
    days = {"today": "today", "tomorrow": "tomorrow", "the day after tomorrow": "day-after"}
    evenings = {"tonight": "today/night", "this evening": "today/night"}
    for day in DAYS:
        days |= {day: day, f"this {day}": day, f"next {day}": f"next-{day}"}
    for day, value in days.items():
        evenings |= {f"{day} night": f"{value}/night", f"{day} evening": f"{value}/night"}
    meals = {m: m for m in ("breakfast", "lunch", "dinner")} | {"tea": "dinner", "supper": "dinner"}
    ways = days | evenings
    for day, value in days.items():
        for meal, kind in meals.items():
            both = (f"{day} {meal}", f"{day} for {meal}", f"{meal} {day}", f"{meal} on {day}")
            ways |= dict.fromkeys(both, f"{value}/{kind}")
    return {way: v for said, v in ways.items() for way in (said, f"for {said}")}


#: What may be answered to "for which day?", to the `day` it means.
ANSWERS = _answers()
