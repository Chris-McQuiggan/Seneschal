"""`skill.clock`: the time, the date and the day of the week, as typed facts in the household's
time zone, for the character to say in its own words."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from whenever import Instant, TimeZoneNotFoundError

from seneschal.api import (
    MODULE_API_VERSION,
    DateFact,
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
            id="skill.clock",
            version="0.1.0",
            api=MODULE_API_VERSION,
            kinds=("skill",),
            tools=(
                ToolSpec(
                    id="clock.time",
                    outcomes=("clock.time",),
                    read_only=True,
                    description="Say the time",
                ),
                ToolSpec(
                    id="clock.date",
                    outcomes=("clock.date",),
                    read_only=True,
                    description="Say the date",
                ),
                ToolSpec(
                    id="clock.day_of_week",
                    outcomes=("clock.day",),
                    read_only=True,
                    description="Say the day of the week",
                ),
            ),
            outcomes=(
                OutcomeSpec(
                    key="clock.time",
                    facts={
                        "now": FactSpec(type="instant", description="The time now"),
                        "zone": FactSpec(
                            type="text",
                            example=TextFact(value="Europe/London"),
                            description="The time zone it is said in",
                        ),
                    },
                ),
                OutcomeSpec(key="clock.date", facts={"date": FactSpec(type="date")}),
                OutcomeSpec(key="clock.day", facts={"date": FactSpec(type="date")}),
                OutcomeSpec(key="clock.error.unknown_tool"),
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
            local = now.to_tz(zone)  # pyright: ignore[reportUnknownMemberType]
        except TimeZoneNotFoundError:
            zone = "UTC"
            local = now.to_tz(zone)  # pyright: ignore[reportUnknownMemberType]
        facts_zone = TextFact(value=zone)
        if tool_id == "clock.time":
            return Outcome(key="clock.time", facts={"now": InstantFact.of(now), "zone": facts_zone})
        if tool_id == "clock.date":
            return Outcome(key="clock.date", facts={"date": DateFact.of(local.date())})
        if tool_id == "clock.day_of_week":
            return Outcome(key="clock.day", facts={"date": DateFact.of(local.date())})
        return Outcome(key="clock.error.unknown_tool", severity="error")
