"""What Home Assistant's weather entities say, in one form whatever the service: the weather now,
and stretches of time to come, which are hours, half days or days."""

from __future__ import annotations

import asyncio
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Final, cast, get_args

from whenever import Date, Instant, OffsetDateTime, TimeDelta, ZonedDateTime

from seneschal.api import HomeAssistantError, HomeAssistantUnavailable, ModuleHost, Sky

PLATFORM = "weather"
SUN = "sun.sun"
#: The kinds of forecast that Home Assistant has, by the feature that says an entity has them.
KINDS: Final = {"daily": 1, "hourly": 2, "twice_daily": 4}
SKIES: Final[frozenset[str]] = frozenset(get_args(Sky))
#: A stretch of an hourly forecast lasts until the next one begins, but no longer than this: some
#: services have an hour every three, six or twelve hours for days that are far off.
LONGEST = TimeDelta(hours=12)
#: When a half day is.
DAY_FROM, DAY_UNTIL = 6, 18
#: A date, or a date and a time with or without what it is ahead of UTC by.
_WRITTEN = re.compile(
    r"(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2})(?::\d{2}(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?",
    re.IGNORECASE,
)
_UTC = re.compile(r"Z|[+-]00:?00", re.IGNORECASE)

type Row = Mapping[str, object]


@dataclass(frozen=True)
class Units:
    """What a service's numbers are in, and what they are in those that the weather is judged by."""

    degrees: str = "°C"
    speed: str = "km/h"
    depth: str = "mm"

    def celsius(self, degrees: float) -> float:
        return (degrees - 32) * 5 / 9 if self.degrees == "°F" else degrees

    def kmh(self, speed: float) -> float:
        if self.speed == "Beaufort":  # the middle of each number of its scale
            return 3.01 * speed**1.5
        return speed * {"m/s": 3.6, "mph": 1.609344, "kn": 1.852, "ft/s": 1.09728}.get(
            self.speed, 1
        )

    def mm(self, depth: float) -> float:
        return depth * 25.4 if self.depth == "in" else depth


@dataclass(frozen=True)
class Stretch:
    """The weather of a stretch of time, in the service's units; None for what it does not say."""

    start: Instant
    end: Instant
    sky: Sky | None = None
    low: float | None = None
    high: float | None = None
    #: How much rain or snow falls in all of it.
    fall: float | None = None
    #: How likely that is, in percent.
    chance: int | None = None
    wind: float | None = None
    humidity: float | None = None
    uv: float | None = None
    #: Whether it is a day or half a day, and not an hour or a few.
    long: bool = False

    @property
    def hours(self) -> float:
        return (self.end - self.start).total("hours")

    def within(self, start: Instant, end: Instant) -> Stretch | None:
        """The part of it that is in a time, with an hour's share of its rain; None when none is."""
        first, last = max(self.start, start), min(self.end, end)
        if first >= last:
            return None
        fall = self.fall
        if fall is not None and not self.long:
            fall *= (last - first).total("hours") / self.hours
        return replace(self, start=first, end=last, fall=fall)


@dataclass(frozen=True)
class Station:
    """A weather entity."""

    entity_id: str
    name: str
    state: str
    attributes: Row = field(default_factory=dict[str, object])

    @property
    def units(self) -> Units:
        said = (text(self.attributes, f"{name}_unit") for name in ("temperature", "wind_speed"))
        degrees, speed = said
        depth = text(self.attributes, "precipitation_unit")
        return Units(degrees or "°C", speed or "km/h", depth or "mm")

    def has(self, kind: str) -> bool:
        features = self.attributes.get("supported_features")
        return isinstance(features, int) and bool(features & KINDS[kind])

    def now(self, at: Instant) -> Stretch | None:
        """The weather at the moment; None while the service says nothing."""
        degrees = number(self.attributes, "temperature")
        sky = _sky(self.state)
        if sky is None and degrees is None:
            return None
        return Stretch(
            start=at,
            end=at,
            sky=sky,
            low=degrees,
            high=degrees,
            wind=number(self.attributes, "wind_speed"),
            humidity=number(self.attributes, "humidity"),
            uv=number(self.attributes, "uv_index"),
        )


@dataclass(frozen=True)
class Half:
    """The day or the night of a date; the night is the one that begins on it."""

    date: Date
    daytime: bool
    weather: Stretch


@dataclass(frozen=True)
class Forecast:
    """All that a service says of what is to come, in order. Empty where it has none of a kind."""

    units: Units = Units()
    hours: tuple[Stretch, ...] = ()
    halves: tuple[Half, ...] = ()
    days: tuple[tuple[Date, Stretch], ...] = ()

    def __bool__(self) -> bool:
        return bool(self.hours or self.halves or self.days)

    def last(self, zone: str) -> Date | None:
        """The last day that it says something of."""
        ends = [day for day, _ in self.days] + [half.date for half in self.halves]
        if self.hours:
            last = self.hours[-1].start.to_tz(zone)  # pyright: ignore[reportUnknownMemberType]
            ends.append(last.date())
        return max(ends, default=None)


def text(row: Row, name: str) -> str | None:
    value = row.get(name)
    return value.strip() or None if isinstance(value, str) else None


def number(row: Row, name: str) -> float | None:
    value = row.get(name)
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        found = float(value)
    except ValueError:
        return None
    return found if math.isfinite(found) else None


def rows(value: object) -> list[Row]:
    if not isinstance(value, list):
        return []
    each = cast("list[object]", value)
    return [row for one in each if (row := inside(one))]


def _sky(value: object) -> Sky | None:
    return cast("Sky", value) if isinstance(value, str) and value in SKIES else None


def _stretch(row: Row, start: Instant, end: Instant, *, long: bool = False) -> Stretch:
    high = number(row, "temperature")
    chance = number(row, "precipitation_probability")
    return Stretch(
        start=start,
        end=end,
        sky=_sky(row.get("condition")),
        low=number(row, "templow"),
        high=high,
        fall=number(row, "precipitation"),
        # Some say -99 for not knowing.
        chance=round(chance) if chance is not None and 0 <= chance <= 100 else None,
        wind=number(row, "wind_speed"),
        humidity=number(row, "humidity"),
        uv=number(row, "uv_index"),
        long=long,
    )


def moment(day: Date, hour: int, zone: str) -> Instant:
    """An hour of a day at home; 24 and more are of the next day."""
    day = day.add(days=hour // 24)
    return ZonedDateTime(day.year, day.month, day.day, hour % 24, tz=zone).to_instant()


def _date(written: str, zone: str) -> Date | None:
    """The day that an entry is for. Some services start every day at midnight in UTC, wherever the
    home is, and as a moment that is the evening before in America: it is the date that they name.
    So it is for one that says how far from UTC it is: that is the time where the weather is."""
    if (m := _WRITTEN.fullmatch(written)) is None:
        return None
    day, clock, offset = m.groups()
    try:
        if offset and _UTC.fullmatch(offset) and clock != "00:00":
            at = OffsetDateTime.parse_iso(written.replace(" ", "T")).to_instant()
            return at.to_tz(zone).date()  # pyright: ignore[reportUnknownMemberType]
        return Date.parse_iso(day)
    except ValueError:
        return None


def _instant(written: str, zone: str) -> Instant | None:
    """The moment that an hour begins. One that does not say how far from UTC it is, is in the time
    at home."""
    if (m := _WRITTEN.fullmatch(written)) is None or m.group(2) is None:
        return None
    try:
        if m.group(3):
            return OffsetDateTime.parse_iso(written.replace(" ", "T")).to_instant()
        hour, minute = map(int, m.group(2).split(":"))
        day = Date.parse_iso(m.group(1))
        return moment(day, hour, zone).add(minutes=minute)
    except ValueError:
        return None


def hours_of(entries: Iterable[Row], zone: str) -> tuple[Stretch, ...]:
    starts = {
        at: row
        for row in entries
        if (at := _instant(text(row, "datetime") or "", zone)) is not None
    }
    found: list[Stretch] = []
    step = TimeDelta(hours=1)
    order = sorted(starts)
    for n, start in enumerate(order):
        if n + 1 < len(order):
            step = min(order[n + 1] - start, LONGEST)
        one = _stretch(starts[start], start, start + step)
        low = one.high if one.low is None else one.low
        found.append(replace(one, low=low))
    return tuple(found)


def days_of(entries: Iterable[Row], zone: str) -> tuple[tuple[Date, Stretch], ...]:
    found: dict[Date, Stretch] = {}
    for row in entries:
        if (day := _date(text(row, "datetime") or "", zone)) is not None:
            start, end = moment(day, 0, zone), moment(day, 24, zone)
            found.setdefault(day, _stretch(row, start, end, long=True))
    return tuple(sorted(found.items()))


def halves_of(entries: Iterable[Row], zone: str) -> tuple[Half, ...]:
    """Half days. A day's temperature is its highest, and a night's its lowest."""
    found: dict[tuple[Date, bool], Half] = {}
    for row in entries:
        day = _date(text(row, "datetime") or "", zone)
        daytime = row.get("is_daytime")
        if day is None or not isinstance(daytime, bool):
            continue
        first, last = (DAY_FROM, DAY_UNTIL) if daytime else (DAY_UNTIL, 24 + DAY_FROM)
        one = _stretch(row, moment(day, first, zone), moment(day, last, zone), long=True)
        if not daytime and one.low is None:
            one = replace(one, low=one.high, high=None)
        found.setdefault((day, daytime), Half(day, daytime, one))
    return tuple(found[key] for key in sorted(found, key=lambda k: (k[0], not k[1])))


class Stations:
    """The weather entities that the administrator lets Seneschal use."""

    def __init__(self, host: ModuleHost) -> None:
        self._host = host

    async def states(self) -> dict[str, Row]:
        """Everything that Home Assistant has, by entity."""
        found = rows(await self._host.home_assistant.command("get_states"))
        return {entity: row for row in found if (entity := text(row, "entity_id"))}

    def among(self, states: Mapping[str, Row]) -> list[Station]:
        """The weather entities among them, by ID."""
        return [
            Station(
                entity_id=entity,
                name=name_of(entity, states[entity]),
                state=text(states[entity], "state") or "",
                attributes=attributes_of(states[entity]),
            )
            for entity in sorted(states)
            if entity.startswith(f"{PLATFORM}.") and self._host.may_control(entity)
        ]

    async def forecast(self, station: Station, zone: str) -> Forecast:
        """What a service says is to come. Raises `HomeAssistantError` when it gives none of what it
        has, and `HomeAssistantUnavailable`."""
        kinds = [kind for kind in KINDS if station.has(kind)]
        if "daily" in kinds and "twice_daily" in kinds:
            kinds.remove("twice_daily")
        answers = await asyncio.gather(
            *(self._entries(station, kind) for kind in kinds), return_exceptions=True
        )
        failed = [answer for answer in answers if isinstance(answer, BaseException)]
        if failed and len(failed) == len(answers):
            raise failed[0]
        given = {
            kind: answer
            for kind, answer in zip(kinds, answers, strict=True)
            if not isinstance(answer, BaseException)
        }
        for err in failed:
            if not isinstance(err, HomeAssistantError | HomeAssistantUnavailable):
                raise err
            self._host.logger.info("part of a forecast cannot be read: %s", err)
        return Forecast(
            units=station.units,
            hours=hours_of(given.get("hourly", ()), zone),
            halves=halves_of(given.get("twice_daily", ()), zone),
            days=days_of(given.get("daily", ()), zone),
        )

    async def _entries(self, station: Station, kind: str) -> list[Row]:
        answer = await self._host.home_assistant.command(
            "call_service",
            domain=PLATFORM,
            service="get_forecasts",
            service_data={"type": kind},
            target={"entity_id": station.entity_id},
            return_response=True,
        )
        return rows(
            inside(inside(inside(answer).get("response")).get(station.entity_id)).get("forecast")
        )

    async def names(self, stations: Sequence[Station]) -> dict[str, tuple[str, ...]]:
        """What each is called, with its aliases."""
        ids = [station.entity_id for station in stations]
        entries = await self._host.home_assistant.command(
            "config/entity_registry/get_entries", entity_ids=ids
        )
        found: dict[str, tuple[str, ...]] = {}
        for station in stations:
            aliases = inside(inside(entries).get(station.entity_id)).get("aliases")
            each = cast("list[object]", aliases) if isinstance(aliases, list) else []
            others = [alias for alias in each if isinstance(alias, str) and alias.strip()]
            found[station.entity_id] = (station.name, *others)
        return found


def inside(value: object) -> Row:
    return cast("Row", value) if isinstance(value, Mapping) else {}


def attributes_of(state: Row) -> Row:
    return inside(state.get("attributes"))


def name_of(entity: str, state: Row) -> str:
    known = text(attributes_of(state), "friendly_name")
    return known or entity.partition(".")[2].replace("_", " ")
