"""`core.skill.clock`: the time, the date and the day of the week in the household's time zone, the
time in other places, and how long it is until a day or a time, as typed facts for the character to
say in its own words."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from whenever import Date, Instant, TimeZoneNotFoundError, ZonedDateTime

from seneschal.api import (
    DECLINED,
    MODULE_API_VERSION,
    Ask,
    CountFact,
    DateFact,
    DurationFact,
    Fact,
    FactSpec,
    Health,
    InstantFact,
    Manifest,
    Module,
    ModuleHost,
    NoSettings,
    Outcome,
    OutcomeSpec,
    RequestContext,
    TextFact,
    ToolSpec,
)
from seneschal.api.days import clock_time, named, numbered
from seneschal.modules.skill_clock.feasts import coming, feast
from seneschal.modules.skill_clock.places import Place, place

_MINUTE_MS = 60_000
_PLACE = FactSpec(type="text", example=TextFact(value="Tokyo"), description="The city or country")
_WHAT = FactSpec(
    type="text",
    optional=True,
    example=TextFact(value="Christmas Day"),
    description="What the day is called, where it was asked about by a name",
)
_DATE = FactSpec(type="date", description="The day it is")
_DAY: dict[str, object] = {
    "day": "string?",
    "feast": "string?",
    "next": "string?",
    "date": "integer?",
    "month": "integer?",
}
_TIME: dict[str, object] = {"hour": "integer?", "minute": "integer?", "half": "string?"}
#: What "and in Paris?" can follow.
_PLACES = frozenset({"core.clock.elsewhere", "core.clock.which_city"})


def _text(arguments: Mapping[str, object], name: str) -> str | None:
    value = arguments.get(name)
    return value if isinstance(value, str) else None


def _whole(arguments: Mapping[str, object], name: str) -> int | None:
    value = arguments.get(name)
    return value if isinstance(value, int) else None


def _day(
    arguments: Mapping[str, object], today: Date, language: str
) -> tuple[Date, str | None] | None:
    """The day that a request is about, and what it is called."""
    if (name := _text(arguments, "feast")) is not None:
        found = feast(name, language)
        if found is None:
            return None
        return coming(found, today, next_year="next" in arguments), found.name
    if (date := _whole(arguments, "date")) is not None:
        on = numbered(date, _whole(arguments, "month"), today)
    else:
        on = named(_text(arguments, "day") or "", today)
    return None if on is None else (on, None)


def _elsewhere(there: Place, zone: str, now: Instant, today: Date) -> Outcome:
    """The time there, with the day where that is another one than here."""
    facts: dict[str, Fact] = {
        "place": TextFact(value=there.name),
        "now": InstantFact.of(now, zone),
    }
    if (date := _local(now, zone).date()) != today:
        facts["day"] = DateFact.of(date)
    return Outcome(key="core.clock.elsewhere", facts=facts)


def _difference(there: Place, zone: str, local: ZonedDateTime) -> Outcome:
    ahead = _local(local.to_instant(), zone).offset - local.offset
    ms = round(ahead.total("milliseconds"))
    facts: dict[str, Fact] = {"place": TextFact(value=there.name)}
    if ms == 0:
        return Outcome(key="core.clock.same_time", facts=facts)
    facts["difference"] = DurationFact(ms=abs(ms))
    return Outcome(key="core.clock.ahead" if ms > 0 else "core.clock.behind", facts=facts)


def _date_of(day: Date, what: str | None, today: Date) -> Outcome:
    facts: dict[str, Fact] = {"date": DateFact.of(day)}
    if what is not None:
        facts["what"] = TextFact(value=what)
    return Outcome(key=f"core.clock.{'is_today' if day == today else 'date_of'}", facts=facts)


def _until(day: Date, what: str | None, today: Date, *, weeks: bool) -> Outcome:
    if day == today:
        return _date_of(day, what, today)
    facts = dict(_date_of(day, what, today).facts)
    days = int(today.until(day, total="days"))
    if weeks and days >= 7:
        facts["weeks"] = CountFact(value=days // 7, unit="week")
        if days % 7:
            facts["days"] = CountFact(value=days % 7, unit="day")
        return Outcome(key="core.clock.weeks_until", facts=facts)
    facts["days"] = CountFact(value=days, unit="day")
    return Outcome(key="core.clock.days_until", facts=facts)


def _until_time(arguments: Mapping[str, object], local: ZonedDateTime) -> Outcome:
    """How long it is until a clock next shows a time: "six" is whichever six comes first."""
    hour, minute = clock_time(arguments)
    if hour is None:
        return Outcome(key=DECLINED)
    half = _text(arguments, "half")
    if half is not None and 1 <= hour <= 12:
        hours = {hour % 12 + (12 if half == "pm" else 0)}
    elif 1 <= hour <= 11 or (hour == 12 and arguments.get("minute") is not None):
        hours = {hour % 12, hour % 12 + 12}
    else:
        hours = {hour}
    days = (local.date(), local.date().add(days=1))
    times = [
        ZonedDateTime(d.year, d.month, d.day, h, minute, tz=local.tz_id or "UTC").to_instant()
        for d in days
        for h in hours
    ]
    now = local.to_instant()
    at = min(t for t in times if t > now)
    left = round((at - now).total("milliseconds"))
    whole = max(1, round(left / _MINUTE_MS)) * _MINUTE_MS
    return Outcome(
        key="core.clock.time_until",
        facts={"at": InstantFact.of(at), "left": DurationFact(ms=whole)},
    )


def _local(moment: Instant, zone: str) -> ZonedDateTime:
    return moment.to_tz(zone)  # pyright: ignore[reportUnknownMemberType]


class ClockSkill(Module[NoSettings]):
    settings_model = NoSettings

    def __init__(
        self, host: ModuleHost, settings: NoSettings, now: Callable[[], Instant] = Instant.now
    ) -> None:
        super().__init__(host, settings)
        self._now = now

    @classmethod
    def manifest(cls) -> Manifest:
        return Manifest(
            id="core.skill.clock",
            version="0.1.0",
            api=MODULE_API_VERSION,
            kinds=("skill",),
            tools=(
                ToolSpec(
                    id="core.clock.time",
                    outcomes=("core.clock.time",),
                    read_only=True,
                    description="Say the time",
                ),
                ToolSpec(
                    id="core.clock.date",
                    outcomes=("core.clock.date",),
                    read_only=True,
                    description="Say the date",
                ),
                ToolSpec(
                    id="core.clock.day_of_week",
                    outcomes=("core.clock.day",),
                    read_only=True,
                    description="Say the day of the week",
                ),
                ToolSpec(
                    id="core.clock.elsewhere",
                    arguments={"place": "string", "more": "string?"},
                    outcomes=("core.clock.elsewhere", "core.clock.which_city"),
                    read_only=True,
                    description="Say the time in another city or country",
                ),
                ToolSpec(
                    id="core.clock.difference",
                    arguments={"place": "string", "gap": "string?"},
                    outcomes=(
                        "core.clock.ahead",
                        "core.clock.behind",
                        "core.clock.same_time",
                        "core.clock.which_city",
                    ),
                    read_only=True,
                    description="Say how far ahead or behind another city or country is",
                ),
                ToolSpec(
                    id="core.clock.until",
                    arguments={**_DAY, **_TIME, "weeks": "string?"},
                    outcomes=(
                        "core.clock.days_until",
                        "core.clock.weeks_until",
                        "core.clock.time_until",
                        "core.clock.is_today",
                    ),
                    read_only=True,
                    description="Say how long it is until a day or a time",
                ),
                ToolSpec(
                    id="core.clock.date_of",
                    arguments=_DAY,
                    outcomes=("core.clock.date_of", "core.clock.is_today"),
                    read_only=True,
                    description="Say which day a date or a day such as Easter is",
                ),
                ToolSpec(
                    id="core.clock.year",
                    outcomes=("core.clock.year",),
                    read_only=True,
                    description="Say the year",
                ),
                ToolSpec(
                    id="core.clock.week",
                    outcomes=("core.clock.week",),
                    read_only=True,
                    description="Say the number of the week",
                ),
            ),
            outcomes=(
                OutcomeSpec(
                    key="core.clock.time",
                    facts={
                        "now": FactSpec(type="instant", description="The time now"),
                        "zone": FactSpec(
                            type="text",
                            example=TextFact(value="Europe/London"),
                            description="The time zone it is said in",
                        ),
                    },
                ),
                OutcomeSpec(key="core.clock.date", facts={"date": FactSpec(type="date")}),
                OutcomeSpec(key="core.clock.day", facts={"date": FactSpec(type="date")}),
                OutcomeSpec(
                    key="core.clock.elsewhere",
                    facts={
                        "place": _PLACE,
                        "now": FactSpec(type="instant", description="The time there"),
                        "day": FactSpec(
                            type="date",
                            optional=True,
                            description="The day there, where it is another one than here",
                        ),
                    },
                ),
                OutcomeSpec(
                    key="core.clock.which_city",
                    facts={"place": _PLACE},
                    description="A country has several times, so the character asks for a city",
                ),
                *(
                    OutcomeSpec(
                        key=key,
                        facts={
                            "place": _PLACE,
                            "difference": FactSpec(
                                type="duration", example=DurationFact(ms=9 * 3_600_000)
                            ),
                        },
                    )
                    for key in ("core.clock.ahead", "core.clock.behind")
                ),
                OutcomeSpec(key="core.clock.same_time", facts={"place": _PLACE}),
                OutcomeSpec(
                    key="core.clock.days_until",
                    facts={
                        "days": FactSpec(type="count", example=CountFact(value=12, unit="day")),
                        "what": _WHAT,
                        "date": _DATE,
                    },
                ),
                OutcomeSpec(
                    key="core.clock.weeks_until",
                    facts={
                        "weeks": FactSpec(type="count", example=CountFact(value=5, unit="week")),
                        "days": FactSpec(
                            type="count",
                            optional=True,
                            example=CountFact(value=3, unit="day"),
                            description="The days beside whole weeks",
                        ),
                        "what": _WHAT,
                        "date": _DATE,
                    },
                ),
                OutcomeSpec(
                    key="core.clock.time_until",
                    facts={
                        "left": FactSpec(type="duration"),
                        "at": FactSpec(type="instant", description="The time asked about"),
                    },
                ),
                OutcomeSpec(key="core.clock.is_today", facts={"what": _WHAT, "date": _DATE}),
                OutcomeSpec(key="core.clock.date_of", facts={"what": _WHAT, "date": _DATE}),
                OutcomeSpec(
                    key="core.clock.year",
                    facts={"year": FactSpec(type="text", example=TextFact(value="2027"))},
                ),
                OutcomeSpec(
                    key="core.clock.week",
                    facts={"week": FactSpec(type="count", example=CountFact(value=7))},
                ),
                OutcomeSpec(key="core.clock.error.unknown_tool"),
            ),
        )

    def health(self) -> Health:
        return Health.ok()

    async def run(
        self, tool_id: str, arguments: Mapping[str, object], context: RequestContext
    ) -> Outcome:
        now = self._now()
        zone = context.timezone
        try:
            local = _local(now, zone)
        except TimeZoneNotFoundError:
            zone = "UTC"
            local = _local(now, zone)
        facts_zone = TextFact(value=zone)
        if tool_id == "core.clock.time":
            return Outcome(
                key="core.clock.time", facts={"now": InstantFact.of(now), "zone": facts_zone}
            )
        if tool_id == "core.clock.date":
            return Outcome(key="core.clock.date", facts={"date": DateFact.of(local.date())})
        if tool_id == "core.clock.day_of_week":
            return Outcome(key="core.clock.day", facts={"date": DateFact.of(local.date())})
        if tool_id == "core.clock.year":
            return Outcome(key="core.clock.year", facts={"year": TextFact(value=str(local.year))})
        if tool_id == "core.clock.week":
            week = local.date().to_stdlib().isocalendar().week
            return Outcome(key="core.clock.week", facts={"week": CountFact(value=week)})
        if tool_id in {"core.clock.elsewhere", "core.clock.difference"}:
            return self._there(tool_id, arguments, context, local)
        if tool_id == "core.clock.until" and "hour" in arguments:
            return _until_time(arguments, local)
        if tool_id in {"core.clock.until", "core.clock.date_of"}:
            asked = _day(arguments, local.date(), context.language)
            if asked is None:
                return Outcome(key=DECLINED)
            day, what = asked
            if tool_id == "core.clock.until":
                return _until(day, what, local.date(), weeks="weeks" in arguments)
            return _date_of(day, what, local.date())
        return Outcome(key="core.clock.error.unknown_tool", severity="error")

    @staticmethod
    def _there(
        tool_id: str,
        arguments: Mapping[str, object],
        context: RequestContext,
        local: ZonedDateTime,
    ) -> Outcome:
        """The time in a place, or how far that is from here. A name that is no place known here
        may be for another skill, such as that of a room."""
        there = place(_text(arguments, "place") or "")
        if there is None or ("more" in arguments and context.after not in _PLACES):
            return Outcome(key=DECLINED)
        if there.zone is None:
            return Outcome(
                key="core.clock.which_city",
                facts={"place": TextFact(value=there.name)},
                ask=Ask(argument="place", words=True),
            )
        if tool_id == "core.clock.difference":
            return _difference(there, there.zone, local)
        return _elsewhere(there, there.zone, local.to_instant(), local.date())
