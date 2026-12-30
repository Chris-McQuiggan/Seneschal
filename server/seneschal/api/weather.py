"""The weather in words, for English (design 6.1): "mostly cloudy, between 4 and 11 degrees, with
light rain from 3 pm until 7 pm". `formatting` says every other fact."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from whenever import Date, Instant

from seneschal.api import formatting
from seneschal.api.outcome import Sky, WeatherFact, WeatherItem, WeatherSpell

#: Each sky as "it is", and as what "there is".
_SKIES: Final[dict[Sky, tuple[str, str]]] = {
    "clear-night": ("clear", "clear skies"),
    "cloudy": ("cloudy", "clouds"),
    "exceptional": ("out of the ordinary", "unusual weather"),
    "fog": ("foggy", "fog"),
    "hail": ("hailing", "hail"),
    "lightning": ("thundery", "thunder"),
    "lightning-rainy": ("thundery and wet", "thunderstorms"),
    "partlycloudy": ("partly cloudy", "sunshine and clouds"),
    "pouring": ("pouring with rain", "heavy rain"),
    "rainy": ("raining", "rain"),
    "snowy": ("snowing", "snow"),
    "snowy-rainy": ("sleeting", "sleet"),
    "sunny": ("sunny", "sunshine"),
    "windy": ("windy", "wind"),
    "windy-variant": ("windy and cloudy", "wind and clouds"),
}
#: Those that differ after dark, and those that differ for longer than a moment.
_DARK: Final[dict[Sky, tuple[str, str]]] = {
    "partlycloudy": ("partly cloudy", "some clouds"),
    "sunny": ("clear", "clear skies"),
}
_LONGER: Final[dict[Sky, str]] = {
    "hail": "wet, with hail",
    "pouring": "very wet",
    "rainy": "rainy",
    "snowy": "snowy",
    "snowy-rainy": "wet and snowy",
}
_WHAT: Final = {
    "rain": "rain",
    "snow": "snow",
    "sleet": "sleet",
    "rain_or_snow": "rain or snow",
    "hail": "hail",
    "thunder": "thunder",
    "storm": "thunderstorms",
    "fog": "fog",
    "sun": "sunshine",
    "wind": "strong wind",
    "frost": "frost",
}
#: So little of it that there may be none.
_TRACE: Final = {"rain": "a few drops of rain", "snow": "a few flakes of snow"}
#: What it is like when all that is known is what there will be of it.
_WITH: Final = {"snow": "snowy", "fog": "foggy", "sun": "sunny", "thunder": "thundery"}
_WIND: Final = {
    "km/h": ("kilometre", "kilometres", " an hour"),
    "mph": ("mile", "miles", " an hour"),
    "m/s": ("metre", "metres", " a second"),
    "ft/s": ("foot", "feet", " a second"),
    "kn": ("knot", "knots", ""),
}
_SPANS: Final = {
    "weekend": "this weekend",
    "week": "this week",
    "next_week": "next week",
    "days": "over the next few days",
}
#: A spell that is only said to be at about a time, in milliseconds.
_SHORT_MS = 3_600_000


def weather(fact: WeatherFact, timezone: str, now: Instant | None, spec: str | None = None) -> str:
    """What it is like, as after "it is" or "it will be": "cloudy and 8 degrees". With `expect`,
    what there is, as after "expect", and when, where that is not today: "light rain from 3 pm until
    7 pm tomorrow". With `when`, only when that is: "on Friday evening". Several days are each
    named."""
    said = _Saying(fact, timezone, now or Instant.now())
    match spec:
        case "when":
            return said.when()
        case "expect":
            return said.expected()
        case _:
            return said.like()


@dataclass(frozen=True)
class _Saying:
    fact: WeatherFact
    timezone: str
    now: Instant

    @property
    def today(self) -> Date:
        return self.now.to_tz(self.timezone).date()  # pyright: ignore[reportUnknownMemberType]

    @property
    def place(self) -> str:
        return f" in {self.fact.place}" if self.fact.place else ""

    def like(self) -> str:
        each = self.fact.items
        named = self.fact.span is not None or len(each) > 1
        return _each(self._like(item, named and item.last is None) for item in each)

    def expected(self) -> str:
        said = {self._parts(item) for item in self.fact.items}
        if len(self.fact.items) > 1 and len(said) == 1:  # "no rain tonight or tomorrow"
            first, more = said.pop()
            none = any(s.amount == "none" for i in self.fact.items for s in i.spells)
            whens = [self._when(item) for item in self.fact.items]
            when = formatting.join(whens, "or" if none else "and")
            return f"{first} {when}{self.place}{more}"
        return _each(self._expected(item) for item in self.fact.items)

    def when(self) -> str:
        whens = [self._when(item) for item in self.fact.items]
        said = _SPANS[self.fact.span] if self.fact.span else formatting.join(whens)
        return said + self.place

    # One item.

    def _when(self, item: WeatherItem) -> str:
        if item.at_ms is not None:
            return formatting.instant(item.at_ms, self.timezone, self.now)
        day = item.date()
        if day is None:
            return "at the moment"
        if item.last is not None and self.fact.span is not None:
            return _SPANS[self.fact.span]
        near = formatting.relative(day, self.today)
        if item.last is not None:
            until = f"until {formatting.relative(Date.parse_iso(item.last), self.today)}"
            return until if near in {"today", "tomorrow"} else f"from {near} {until}"
        if near == "today" and item.part:
            return "tonight" if item.part == "night" else f"this {item.part}"
        if near not in {"yesterday", "today", "tomorrow"}:
            near = f"on {near}"
        return f"{near} {item.part}" if item.part else near

    def _like(self, item: WeatherItem, named: bool) -> str:
        sky, degrees, things = _sky(item), _degrees(item), self._things(item)
        if sky is None and degrees is None:
            first = item.spells[0].what if item.spells else None
            sky = _WITH.get(first, "wet") if first else None
        parts = [part for part in (sky, degrees) if part is not None]
        if not parts:
            return formatting.join(things) or "much the same"
        when = f" {self._when(item)}" if named else self.place if item.iso is None else ""
        if item.moment:  # "cloudy and 8 degrees"
            said = " and ".join(parts) + when
        else:
            said = ", ".join([parts[0] + when, *parts[1:]])
        return f"{said}, with {formatting.join(things)}" if things else said

    def _parts(self, item: WeatherItem) -> tuple[str, str]:
        """What there is that matters most, and all that there is besides."""
        spells = [self._spell(spell, item) for spell in item.spells]
        # Of wind, how strong it is says more than its name.
        sky = None if item.sky == "windy" and item.wind else _sky(item, noun=True)
        numbers = (_wind(item), _humidity(item), _uv(item), _degrees(item, noun=True))
        rest = [number for number in numbers if number]
        then = ""
        if sky and spells:
            first = item.spells[0]
            if first.from_ms is None and first.until_ms is not None and not first.chance:
                sky, then = formatting.join(spells), f", then {sky}"
            else:
                rest = [*spells, *rest]
        elif spells:
            sky = formatting.join(spells)
        if not sky:
            if not rest:
                return "much the same", ""
            sky, *rest = rest
        besides = " and" if item.moment else ", with"
        return sky, then + (f"{besides} {formatting.join(rest)}" if rest else "")

    def _expected(self, item: WeatherItem) -> str:
        first, more = self._parts(item)
        none = any(spell.amount == "none" for spell in item.spells)
        whole = item.at_ms is None and item.part is None and item.last is None
        # Of now and the rest of today that goes without saying, and some spells say when they are.
        now = whole and (item.iso is None or item.rest)
        said = (now and not none) or any(s.days or (none and s.until_ms) for s in item.spells)
        when = "" if said else self._when(item)
        return f"{first} {when}".rstrip() + self.place + more

    def _things(self, item: WeatherItem) -> list[str]:
        """What there is beside the sky and the degrees."""
        spells = [self._spell(spell, item) for spell in item.spells]
        return [*spells, *(p for p in (_wind(item), _humidity(item), _uv(item)) if p)]

    # Rain, snow and the like.

    def _spell(self, spell: WeatherSpell, item: WeatherItem) -> str:
        said = _WHAT[spell.what]
        if spell.amount == "none":
            said = f"no {said}"
        elif spell.amount == "trace":
            said = _TRACE.get(spell.what, f"a little {said}")
        elif spell.amount in {"light", "heavy"}:
            said = f"{spell.amount} {said}"
        if spell.chance is not None:
            an = str(spell.chance).startswith("8") or spell.chance in {11, 18}
            said = f"{'an' if an else 'a'} {spell.chance} percent chance of {said}"
        return said + self._time(spell, item)

    def _time(self, spell: WeatherSpell, item: WeatherItem) -> str:
        if spell.days:
            return f" {self._days([Date.parse_iso(day) for day in spell.days])}"
        if spell.lasting == "throughout":
            return f" {_throughout(item)}"
        start, stop = (
            formatting.instant(ms, self.timezone, self.now, "time") if ms is not None else None
            for ms in (spell.from_ms, spell.until_ms)
        )
        said = " on and off" if spell.lasting == "on_and_off" else ""
        if spell.from_ms is not None and spell.until_ms is not None:
            if spell.until_ms - spell.from_ms <= _SHORT_MS:
                return f" around {start}"
            return f"{said} from {start} until {stop}"
        if stop is not None:
            return f"{said} until {stop}"
        return f"{said} from {start}" if start is not None else said

    def _days(self, days: Sequence[Date]) -> str:
        """ "today and on Tuesday and Thursday"."""
        near = [formatting.relative(day, self.today) for day in days]
        close = [name for name in near if name in {"today", "tomorrow"}]
        others = [name for name in near if name not in close]
        named = [f"on {formatting.join(others)}"] if others else []
        return formatting.join([*close, *named])


def _each(said: Iterable[str]) -> str:
    items = list(said)
    return "; ".join([*items[:-1], f"and {items[-1]}"]) if items[1:] else "".join(items)


def _sky(item: WeatherItem, noun: bool = False) -> str | None:
    if item.sky is None:
        return None
    adjective, there_is = (_DARK if item.dark else {}).get(item.sky) or _SKIES[item.sky]
    if noun:
        return there_is
    if not item.moment:
        adjective = _LONGER.get(item.sky, adjective)
    return f"mostly {adjective}" if item.mostly else adjective


def _number(degrees: int) -> str:
    return f"minus {-degrees}" if degrees < 0 else str(degrees)


def _count(degrees: int) -> str:
    return f"{_number(degrees)} degree{'' if abs(degrees) == 1 else 's'}"


def _degrees(item: WeatherItem, noun: bool = False) -> str | None:
    if item.degrees is not None:
        return _count(item.degrees)
    of = "temperatures " if noun else ""
    if item.low is not None and item.high is not None:
        if item.high - item.low <= 2:
            return f"{of}around {_count(round((item.low + item.high) / 2))}"
        return f"{of}between {_number(item.low)} and {_count(item.high)}"
    if item.high is not None:
        return f"{'a high of' if noun else 'up to'} {_count(item.high)}"
    if item.low is not None:
        return f"{'a low of' if noun else 'down to'} {_count(item.low)}"
    return None


def _wind(item: WeatherItem) -> str | None:
    if item.wind is None:
        return None
    if item.wind == 0:
        return "no wind"
    one, more, every = _WIND.get(item.wind_unit or "", (item.wind_unit or "",) * 2 + ("",))
    speed = f"{item.wind} {one if item.wind == 1 else more}{every}".rstrip()
    return f"wind {'of' if item.moment else 'up to'} {speed}"


def _humidity(item: WeatherItem) -> str | None:
    return None if item.humidity is None else f"{item.humidity} percent humidity"


def _uv(item: WeatherItem) -> str | None:
    return None if item.uv is None else f"a UV index of {'' if item.moment else 'up to '}{item.uv}"


def _throughout(item: WeatherItem) -> str:
    if item.last is not None:
        return "every day"
    if item.part:
        return f"all {item.part}"
    return "for the rest of the day" if item.rest else "all day"
