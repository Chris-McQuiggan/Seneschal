"""The days of the year that go by a name, such as Christmas and Easter, and when they are."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from whenever import Date

from seneschal.api.days import easter

_THURSDAY, _SUNDAY = 4, 7


@dataclass(frozen=True)
class Feast:
    name: str
    #: Its day in a year.
    of: Callable[[int], Date]


def _on(month: int, day: int) -> Callable[[int], Date]:
    return lambda year: Date(year, month, day)


def _easter(days: int) -> Callable[[int], Date]:
    return lambda year: easter(year).add(days=days)


def _nth(month: int, weekday: int, nth: int) -> Callable[[int], Date]:
    def of(year: int) -> Date:
        first = Date(year, month, 1)
        ahead = (weekday - first.day_of_week().value) % 7
        return first.add(days=ahead + 7 * (nth - 1))

    return of


FEASTS: Final[dict[str, Feast]] = {
    "new_year": Feast("New Year's Day", _on(1, 1)),
    "burns": Feast("Burns Night", _on(1, 25)),
    "valentines": Feast("Valentine's Day", _on(2, 14)),
    "pancake_day": Feast("Pancake Day", _easter(-47)),
    "ash_wednesday": Feast("Ash Wednesday", _easter(-46)),
    "st_patricks": Feast("Saint Patrick's Day", _on(3, 17)),
    "mothers_day": Feast("Mother's Day", _easter(-21)),
    "april_fools": Feast("April Fools' Day", _on(4, 1)),
    "palm_sunday": Feast("Palm Sunday", _easter(-7)),
    "good_friday": Feast("Good Friday", _easter(-2)),
    "easter": Feast("Easter Sunday", _easter(0)),
    "easter_monday": Feast("Easter Monday", _easter(1)),
    "fathers_day": Feast("Father's Day", _nth(6, _SUNDAY, 3)),
    "halloween": Feast("Halloween", _on(10, 31)),
    "bonfire": Feast("Bonfire Night", _on(11, 5)),
    "thanksgiving": Feast("Thanksgiving", _nth(11, _THURSDAY, 4)),
    "christmas_eve": Feast("Christmas Eve", _on(12, 24)),
    "christmas": Feast("Christmas Day", _on(12, 25)),
    "boxing_day": Feast("Boxing Day", _on(12, 26)),
    "new_years_eve": Feast("New Year's Eve", _on(12, 31)),
}
#: Where English is spoken otherwise than in Britain, and the day is another one.
_ELSEWHERE: Final[dict[str, dict[str, Callable[[int], Date]]]] = {
    "mothers_day": dict.fromkeys(("us", "ca", "au", "nz"), _nth(5, _SUNDAY, 2)),
    "fathers_day": dict.fromkeys(("au", "nz"), _nth(9, _SUNDAY, 1)),
    "thanksgiving": {"ca": _nth(10, 1, 2)},
}


def feast(name: str, language: str) -> Feast | None:
    """A day by its name, as people of a language such as "en-US" keep it."""
    known = FEASTS.get(name)
    country = language.replace("_", "-").casefold().partition("-")[2]
    other = _ELSEWHERE.get(name, {}).get(country)
    return known if known is None or other is None else Feast(known.name, other)


def coming(day: Feast, today: Date, *, next_year: bool = False) -> Date:
    """The next time that it is, which may be today, or the one of next year."""
    this = day.of(today.year)
    return day.of(today.year + 1) if next_year or this < today else this


__all__ = ["FEASTS", "Feast", "coming", "feast"]
