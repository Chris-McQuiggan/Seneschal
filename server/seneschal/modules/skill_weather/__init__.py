"""`core.skill.weather`: what the weather will do, from the forecasts that Home Assistant has
(docs/modules/skill-weather.md). Nothing is kept of what is asked but the last question in each
place, in memory, for "and on Friday?"."""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace

from pydantic import BaseModel, ConfigDict, Field
from whenever import Instant, OffsetDateTime, TimeZoneNotFoundError

from seneschal.api import (
    DECLINED,
    Fact,
    Health,
    HomeAssistantError,
    HomeAssistantUnavailable,
    InstantFact,
    ListFact,
    Manifest,
    Module,
    ModuleHost,
    Outcome,
    RequestContext,
    SettingChoice,
    TextFact,
)
from seneschal.modules.skill_weather import answering
from seneschal.modules.skill_weather.answering import Asked, Outlook, Reply
from seneschal.modules.skill_weather.forecast import (
    SUN,
    Forecast,
    Row,
    Station,
    Stations,
    Stretch,
    attributes_of,
    name_of,
    number,
    text,
)
from seneschal.modules.skill_weather.judging import Daylight
from seneschal.modules.skill_weather.outcomes import MANIFEST
from seneschal.modules.skill_weather.when import FOLLOWING, TODAYS, Clock

#: How often the weather is looked at for the Health page, and how soon again when it cannot be.
CHECK_S = 900.0
CHECK_AGAIN_S = 60.0
AWAY_S = 10.0
#: How long "and on Friday?" is about the last question in a place. The core has its own limit.
REMEMBER_S = 120.0
#: The arguments that say when, those of them that say on which day, and the names among those
#: that are of more than one.
TIMES = ("day", "part", "hour", "minute", "half", "ahead", "within", "date", "month")
DATES = ("day", "date", "month")
SEVERAL = frozenset({"weekend", "next-weekend", "week", "next-week", "days"})
#: What the sentences call the place where the home is, in whatever words.
HERE = frozenset({"home", "outside"})
#: The sun entity's names for when it rises or sets, and for when it is light or dark.
SUNS = {"rises": ("next_rising", "next_dawn"), "sets": ("next_setting", "next_dusk")}
#: What is not part of a name.
_BETWEEN = re.compile(r"[^\w]+")

type Said = Mapping[str, object]


class WeatherSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    weather: str | None = Field(
        default=None,
        pattern=r"^weather\.[a-z0-9_]+$",
        title="Weather at home",
        description="Whose forecast is said. When not set, the one that Seneschal's world uses, "
        "else the first that has both hours and days.",
        json_schema_extra={"format": "module-choice"},
    )
    outside: str | None = Field(
        default=None,
        pattern=r"^sensor\.[a-z0-9_]+$",
        title="Thermometer outside",
        description="A temperature sensor of your own, for how warm it is outside now. When not "
        "set, the weather service says it.",
        json_schema_extra={"format": "module-choice"},
    )


class WeatherSkill(Module[WeatherSettings]):
    settings_model = WeatherSettings

    def __init__(
        self, host: ModuleHost, settings: WeatherSettings, now: Callable[[], Instant] = Instant.now
    ) -> None:
        super().__init__(host, settings)
        self._stations = Stations(host)
        self._now = now
        self._watching: asyncio.Task[None] | None = None
        self._problem = ""
        #: Whether the home has any weather; None before it has been looked for.
        self._any: bool | None = None
        self._asked: dict[str, Asked] = {}
        #: What each weather entity is called, when it was last looked for.
        self._called: Mapping[str, tuple[str, ...]] = {}

    @classmethod
    def manifest(cls) -> Manifest:
        return MANIFEST

    # Running.

    async def start(self) -> None:
        self._watching = asyncio.create_task(self._watch())

    async def stop(self) -> None:
        if self._watching is not None:
            self._watching.cancel()
            await asyncio.gather(self._watching, return_exceptions=True)

    async def _watch(self) -> None:
        while True:
            wait = await self._check()
            await asyncio.sleep(wait)

    async def _check(self) -> float:
        """Look at the weather at home for the Health page; how long until the next look."""
        try:
            stations = self._found(await self._stations.states())
            self._called = await self._stations.names(stations) if stations else {}
            if stations or self.settings.weather:
                await self._forecast(self._home(stations, None), "UTC")
        except Reply:
            return CHECK_AGAIN_S
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            if not self.host.home_assistant.connected:  # which the core has said already
                return AWAY_S
            self.host.logger.info("the weather cannot be read: %s", err)
            return CHECK_AGAIN_S
        return CHECK_AGAIN_S if self._problem else CHECK_S

    def health(self) -> Health:
        if not self._any and not self.settings.weather:  # nothing to say about a home without any
            return Health.ok()
        if not self.host.home_assistant.connected:
            return Health.down("Home Assistant unreachable")
        return Health.degraded(self._problem) if self._problem else Health.ok()

    async def setting_choices(self, field: str) -> Sequence[SettingChoice]:
        states = await self._stations.states()
        found: list[tuple[str, str]] = []
        if field == "weather":
            found = [(station.name, station.entity_id) for station in self._found(states)]
        elif field == "outside":
            found = [
                (name_of(entity, row), entity)
                for entity, row in states.items()
                if entity.startswith("sensor.")
                and attributes_of(row).get("device_class") == "temperature"
            ]
        found.sort(key=lambda one: (one[0].casefold(), one[1]))
        return [SettingChoice(value=entity, name=name) for name, entity in found]

    def not_for(self, tool_id: str, arguments: Said, context: RequestContext) -> Outcome | None:
        """In a home without weather it is only asked about the sun. "And on Friday?" is about the
        weather only after the weather, and the study is a room, unless there is a forecast for a
        place of that name. How warm it is somewhere is only asked of it when there is one."""
        none = self._any is False and not self.settings.weather and tool_id != "core.weather.sun"
        follows = "again" in arguments and self._last(context) is None
        place = text(arguments, "place")
        room = False
        if place not in {None, *HERE} and _called(place, self._called) is None:
            room = "known" in arguments or self._is_room(place)
        return Outcome(key=DECLINED) if none or follows or room else None

    def _is_room(self, place: str | None) -> bool:
        """Whether a place is a room or a floor of the home, with or without a word before it."""
        asked = set(words(place or ""))
        rooms = (*self.host.places.areas(), *self.host.places.floors())
        names = (set(words(name)) for room in rooms for name in (room.name, *room.aliases))
        return any(name and name <= asked and len(asked) <= len(name) + 1 for name in names)

    async def run(self, tool_id: str, arguments: Said, context: RequestContext) -> Outcome:
        asked = self._meant(tool_id, arguments, context)
        if asked is None:
            return Outcome(key=DECLINED)
        try:
            states = await self._stations.states()
            outcome = await self._answer(asked, states, context)
        except Reply as reply:
            return reply.outcome
        except HomeAssistantUnavailable:
            if not self.host.home_assistant.connected:
                return Outcome(key="core.ha.unavailable", severity="error")
        except HomeAssistantError as err:
            self.host.logger.warning("the weather cannot be read: %s", err)
        else:
            self._remember(asked, context)
            return outcome
        return Outcome(key="core.weather.unavailable", severity="error")

    async def _answer(
        self, asked: Asked, states: Mapping[str, Row], context: RequestContext
    ) -> Outcome:
        if asked.tool == "core.weather.sun":
            return self._sun(asked, states, context)
        outlook = await self._outlook(asked, states, context)
        match asked.tool:
            case "core.weather.report":
                return answering.report(asked, outlook)
            case "core.weather.expect":
                return answering.expect(asked, outlook)
            case "core.weather.when":
                return answering.when(asked, outlook)
            case "core.weather.measure":
                return answering.measure(asked, outlook)
            case _:
                raise ValueError(f"unknown tool {asked.tool}")

    # What a question is about, and what was asked before it.

    def _last(self, context: RequestContext) -> Asked | None:
        if not (context.after or "").startswith("core.weather."):
            return None
        last = self._asked.get(_where(context) or "")
        return last if last is not None and time.monotonic() - last.at < REMEMBER_S else None

    def _remember(self, asked: Asked, context: RequestContext) -> None:
        now = time.monotonic()
        if (where := _where(context)) is not None:
            self._asked = {k: a for k, a in self._asked.items() if now - a.at < REMEMBER_S}
            self._asked[where] = replace(asked, at=now)

    def _meant(self, tool_id: str, arguments: Said, context: RequestContext) -> Asked | None:
        """A question with what it leaves out, which is as in the one before it: "will it rain?"
        after "what's the weather tomorrow?" is about tomorrow. None for one that is no question of
        its own when there was none before it."""
        last = self._last(context)
        times = {name: arguments[name] for name in TIMES if name in arguments}
        place = text(arguments, "place")
        if "again" in arguments:
            if last is None:
                return None
            if tool_id == "core.weather.report":
                times = _carried(last.times, times, self._clock(context))
                again = replace(last, times=times or last.times, place=place or last.place)
                if last.tool == "core.weather.when" and times:
                    # "When will it rain?" "And on Friday?"
                    return replace(again, tool="core.weather.expect", more={})
                return again
        more = {name: arguments[name] for name in ("stops", "light", "whole") if name in arguments}
        asked = Asked(tool_id, text(arguments, "what") or "", times, place, more)
        elsewhere = place is not None and place not in HERE
        if last is None or tool_id in {"core.weather.report", "core.weather.sun"} or elsewhere:
            return asked
        place = place or last.place
        if tool_id == "core.weather.when":
            return replace(asked, place=place)
        then: Said = {} if last.times.get("day") == "now" else last.times
        times = _carried(then, times, self._clock(context)) or then
        return replace(asked, times=times, place=place)

    # Whose weather.

    def _found(self, states: Mapping[str, Row]) -> list[Station]:
        stations = self._stations.among(states)
        self._any = bool(stations)
        return stations

    def _home(self, stations: Sequence[Station], context: RequestContext | None) -> Station:
        """The weather at home. Raises `Reply` when the one that was chosen is not there."""
        chosen = self.settings.weather
        if chosen is not None:
            station = next((s for s in stations if s.entity_id == chosen), None)
            if station is None:
                self._problem = f"{chosen} is not there, or is denied"
                raise Reply("core.weather.unavailable", severity="error")
            return station
        if not stations:
            raise Reply(DECLINED)
        named = context.world.weather if context is not None and context.world else None
        known = [s for s in stations if s.entity_id == named]
        both = [s for s in stations if s.has("hourly") and (s.has("daily") or s.has("twice_daily"))]
        return (known or both or list(stations))[0]

    async def _place(
        self, name: str, stations: Sequence[Station], home: Station
    ) -> tuple[Station, str]:
        """The weather of a place by its name, and what to call that. Raises `Reply` when there is
        none for it."""
        self._called = await self._stations.names(stations)
        if (found := _called(name, self._called)) is not None:
            entity, called = found
            return next(one for one in stations if one.entity_id == entity), called
        facts: dict[str, Fact] = {"place": TextFact(value=name)}
        if others := [one.name for one in stations if one.entity_id != home.entity_id]:
            facts["places"] = ListFact(items=tuple(others))
        raise Reply("core.weather.unknown_place", severity="warning", facts=facts, yields=True)

    async def _forecast(self, station: Station, zone: str) -> Forecast:
        """What is to come; nothing when the service does not say, and the Health page says so."""
        self._problem = ""
        try:
            forecast = await self._stations.forecast(station, zone)
        except HomeAssistantUnavailable:
            if not self.host.home_assistant.connected:
                raise
            forecast = Forecast(station.units)
        except HomeAssistantError as err:
            self.host.logger.warning("no forecast from %s: %s", station.entity_id, err)
            forecast = Forecast(station.units)
        if not forecast:
            self._problem = f"{station.entity_id} gives no forecast"
        return forecast

    async def _outlook(
        self, asked: Asked, states: Mapping[str, Row], context: RequestContext
    ) -> Outlook:
        stations = self._found(states)
        station = home = self._home(stations, context)
        away: str | None = None
        if asked.place is not None and asked.place not in HERE:
            station, called = await self._place(asked.place, stations, home)
            away = called if station.entity_id != home.entity_id else None
        clock = self._clock(context)
        now = station.now(clock.at)
        if away is None and (warmth := self._outside(states, station)) is not None:
            now = replace(now or Stretch(clock.at, clock.at), low=warmth, high=warmth)
        rises, sets = (_moment(states, SUNS[name][0]) for name in ("rises", "sets"))
        light = Daylight.of(clock.zone, rises, sets)
        return Outlook(station, away, now, await self._forecast(station, clock.zone), clock, light)

    def _outside(self, states: Mapping[str, Row], station: Station) -> float | None:
        """What the home's own thermometer says, in the degrees of the weather."""
        row = states.get(self.settings.outside or "", {})
        if (degrees := number(row, "state")) is None:
            return None
        unit, wanted = text(attributes_of(row), "unit_of_measurement"), station.units.degrees
        if unit == wanted or unit not in {"°C", "°F"}:
            return degrees
        return (degrees - 32) * 5 / 9 if unit == "°F" else degrees * 9 / 5 + 32

    def _clock(self, context: RequestContext) -> Clock:
        now = self._now()
        try:
            return Clock(now.to_tz(context.timezone))  # pyright: ignore[reportUnknownMemberType]
        except TimeZoneNotFoundError:
            return Clock(now.to_tz("UTC"))  # pyright: ignore[reportUnknownMemberType]

    # The sun.

    def _sun(self, asked: Asked, states: Mapping[str, Row], context: RequestContext) -> Outcome:
        """When it rises or sets next. While today's is still to come, tomorrow's is said to be at
        the same time, from which it is a minute or two."""
        rises = asked.what == "rises"
        clock = self._clock(context)
        at, light = (_moment(states, name) for name in SUNS["rises" if rises else "sets"])
        if at is None:
            raise Reply("core.weather.unknown", severity="warning")
        if asked.times.get("day") == "tomorrow" and clock.date_of(at) == clock.today:
            at, light = at.add(hours=24), light and light.add(hours=24)
        facts: dict[str, Fact] = {"at": InstantFact.of(at)}
        if light is not None and "light" in asked.more:
            facts["light" if rises else "dark"] = InstantFact.of(light)
        return Outcome(key=f"core.weather.{'sunrise' if rises else 'sunset'}", facts=facts)


def _carried(last: Said, times: Mapping[str, object], clock: Clock) -> dict[str, object]:
    """Times that go by those of the question before: "and the day after?", and "in the evening?"
    after one about Friday."""
    if times.get("day") == FOLLOWING:
        when = clock.said(last) or clock.unsaid()
        return {**times, "day": when.periods[-1].date.add(days=1).format_iso()}
    if times.get("part") in TODAYS or not times.keys() & {"part", "hour"} or times.keys() & DATES:
        return dict(times)
    if last.get("day") in SEVERAL:
        return dict(times)
    return {**{name: last[name] for name in DATES if name in last}, **times}


def words(name: str) -> tuple[str, ...]:
    """The words of a place's name, whatever is between them."""
    return tuple(word for word in _BETWEEN.split(name.casefold()) if word)


def _called(place: str | None, names: Mapping[str, Sequence[str]]) -> tuple[str, str] | None:
    """The weather entity that somebody means by a place, and what to call the place: as they do,
    or else by all of its name. "Vancouver" is "Vancouver Forecast", and "York" may turn out to be
    "New York", which people then hear."""
    if not (asked := words(place or "")) or place is None:
        return None
    found: list[tuple[int, int, str, str]] = []
    for entity, given in names.items():
        for name in given:
            called = words(name)
            if called[: len(asked)] == asked:
                found.append((0, len(called), entity, place))
            elif set(asked) < set(called):
                found.append((1, len(called), entity, name))
    _, _, entity, name = min(found, default=(0, 0, "", ""))
    return (entity, name) if entity else None


def _where(context: RequestContext) -> str | None:
    """What was last asked there is known by: the satellite, else the conversation."""
    return context.device_id or context.satellite_id or context.conversation_id


def _moment(states: Mapping[str, Row], name: str) -> Instant | None:
    """One of the sun entity's times."""
    written = text(attributes_of(states.get(SUN, {})), name)
    try:
        return OffsetDateTime.parse_iso(written).to_instant() if written else None
    except ValueError:
        return None
