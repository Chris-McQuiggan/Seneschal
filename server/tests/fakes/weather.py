"""A home with a weather service, whose forecasts it gives as Home Assistant does, and the weather
skill asked about them in words."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from functools import cache
from importlib import resources
from typing import Any, Self

from whenever import Date, Instant, ZonedDateTime, patch_current_time

from seneschal.api import DECLINED, HomeAssistantError, Outcome, RequestContext
from seneschal.core.responder import plain_reply
from seneschal.modules.intent_templates import IntentTemplatesSettings, TemplateIntents
from seneschal.modules.skill_weather import WeatherSettings, WeatherSkill
from tests.fakes.host import FakeHa, FakeHost
from tests.fakes.house import HALL, Places, settle

ZONE = "Europe/London"
#: Twenty past ten on a Wednesday.
NOW = ZonedDateTime(2027, 1, 6, 10, 20, tz=ZONE)
HOME = "weather.home"

type Row = dict[str, Any]


@cache
def sentences() -> TemplateIntents:
    text = resources.files("seneschal.modules.skill_weather") / "sentences/en.json"
    matcher = TemplateIntents(FakeHost(), IntentTemplatesSettings())
    tools = {tool.id: tool for tool in WeatherSkill.manifest().tools}
    assert matcher.load_sentences({"weather": {"en": text.read_text()}}, tools) == ()
    return matcher


class Hours:
    """An hourly forecast from midnight: the same weather all along, but where it is another."""

    def __init__(self, first: Date, days: int = 3, step: int = 1, **usual: object) -> None:
        self.step, self.first = step, first
        self.usual = {"condition": "cloudy", "temperature": 16, "wind_speed": 10, **usual}
        self.changes: list[tuple[int, int, int, Row]] = []
        self.many = days * 24 // step

    def over(self, day: int, first: int, last: int, **what: object) -> Self:
        """From one hour until another of a day of the month."""
        self.changes.append((day, first, last, what))
        return self

    def rows(self, zone: str = ZONE) -> list[Row]:
        found: list[Row] = []
        midnight = ZonedDateTime(self.first.year, self.first.month, self.first.day, tz=zone)
        for n in range(self.many):
            at = midnight.add(hours=n * self.step)  # by the clock, a day may have 23 or 25
            row = {"datetime": at.to_instant().format_iso(), **self.usual}
            for day, first, last, what in self.changes:
                if day == at.day and first <= at.hour < last:
                    row |= what
            found.append(row)
        return found


def days(first: Date, *each: Mapping[str, object], at: str = "T12:00:00+00:00") -> list[Row]:
    """A daily forecast, whose entries are written as services do: `at` that time of the day."""
    usual = {"condition": "cloudy", "temperature": 16, "templow": 16, "wind_speed": 10}
    return [
        {"datetime": first.add(days=n).format_iso() + at, **usual, **one}
        for n, one in enumerate(each)
    ]


def halves(first: Date, *each: Mapping[str, object], offset: str = "+00:00") -> list[Row]:
    """A forecast of half days, beginning with a day."""
    usual = {"condition": "cloudy", "temperature": 16, "wind_speed": 10}
    return [
        {
            "datetime": f"{first.add(days=n // 2).format_iso()}T{6 + n % 2 * 12:02}:00:00{offset}",
            "is_daytime": n % 2 == 0,
            **usual,
            **one,
        }
        for n, one in enumerate(each)
    ]


class WeatherHa(FakeHa):
    def __init__(self) -> None:
        super().__init__()
        self.states: dict[str, Row] = {}
        self.forecasts: dict[str, dict[str, Sequence[Row]]] = {}
        self.aliases: dict[str, list[str | None]] = {}
        #: Commands and kinds of forecast that fail.
        self.fail: dict[str, Exception] = {}

    def weather(
        self,
        entity: str = HOME,
        name: str = "Forecast Home",
        state: str = "cloudy",
        forecasts: Mapping[str, Sequence[Row]] | None = None,
        **attributes: object,
    ) -> None:
        self.forecasts[entity] = dict(forecasts or {})
        features = {"daily": 1, "hourly": 2, "twice_daily": 4}
        self.states[entity] = {
            "entity_id": entity,
            "state": state,
            "attributes": {
                "friendly_name": name,
                "supported_features": sum(features[kind] for kind in self.forecasts[entity]),
                "temperature": 16,
                "temperature_unit": "°C",
                "wind_speed": 10,
                "wind_speed_unit": "km/h",
                "precipitation_unit": "mm",
                **attributes,
            },
        }

    def sun(self, now: ZonedDateTime, rises: str = "08:05", sets: str = "16:05") -> None:
        """The sun entity, at a time: when the sun rises and sets next, and half an hour before and
        after that."""

        def following(clock: str, minutes: int = 0) -> str:
            hour, minute = map(int, clock.split(":"))
            at = ZonedDateTime(now.year, now.month, now.day, hour, minute, tz=now.tz_id or ZONE)
            at = at.add(minutes=minutes)
            return (at if at > now else at.add(days=1)).to_instant().format_iso()

        times = {
            "next_rising": following(rises),
            "next_dawn": following(rises, -35),
            "next_setting": following(sets),
            "next_dusk": following(sets, 35),
        }
        self.states["sun.sun"] = {"entity_id": "sun.sun", "state": "up", "attributes": times}

    async def command(self, type_: str, **payload: object) -> object:
        await super().command(type_, **payload)
        data: dict[str, Any] = payload
        if type_ in self.fail:
            raise self.fail[type_]
        if type_ == "get_states":
            return list(self.states.values())
        if type_ == "config/entity_registry/get_entries":
            return {e: {"aliases": self.aliases.get(e, [None])} for e in data["entity_ids"]}
        assert (type_, data["service"]) == ("call_service", "get_forecasts")
        entity, kind = data["target"]["entity_id"], data["service_data"]["type"]
        if kind in self.fail:
            raise self.fail[kind]
        if kind not in self.forecasts[entity]:
            raise HomeAssistantError("service_validation_error", "forecast_not_supported")
        return {"response": {entity: {"forecast": self.forecasts[entity][kind]}}}


class Asking:
    """The weather skill at a time, asked in words. Each question follows the one before."""

    def __init__(self, ha: WeatherHa, now: ZonedDateTime = NOW, **settings: object) -> None:
        self.ha, self.now = ha, now
        self.host = FakeHost()
        self.host.ha, self.host.where = ha, Places()
        if "sun.sun" not in ha.states:
            ha.sun(now)
        given = WeatherSettings.model_validate(settings)
        self.skill = WeatherSkill(self.host, given, now=self._instant)
        self.after: str | None = None

    def _instant(self) -> Instant:
        return self.now.to_instant()

    async def looked(self) -> Self:
        """Once it has looked at the weather, as it does when it starts and now and then."""
        await self.skill.start()
        await settle()
        await self.skill.stop()
        return self

    async def outcome(self, text: str, context: RequestContext = HALL) -> Outcome | None:
        """What comes of a sentence; None when it is not for the weather."""
        about = {"text": text, "timezone": self.now.tz_id, "after": self.after}
        context = context.model_copy(update=about)
        for recognize in (sentences().recognize, sentences().recognize_last):
            for found in recognize(text, context):
                if self.skill.not_for(found.tool_id, found.arguments, context) is not None:
                    continue
                outcome = await self.skill.run(found.tool_id, found.arguments, context)
                if outcome.key != DECLINED:
                    self.after = outcome.key
                    return outcome
        return None

    async def key(self, text: str) -> str:
        """The name of what comes of it."""
        outcome = await self.outcome(text)
        assert outcome is not None, text
        return outcome.key.removeprefix("core.weather.")

    async def say(self, text: str, context: RequestContext = HALL) -> str:
        """What is answered, without a character."""
        outcome = await self.outcome(text, context)
        assert outcome is not None, text
        with patch_current_time(self.now.to_instant(), keep_ticking=False):
            return plain_reply(outcome, self.now.tz_id or "UTC")
