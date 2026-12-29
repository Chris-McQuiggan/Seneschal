"""`core.skill.timers`: starts a timer in a named room, which Home Assistant's own voice timers
cannot (design 10.1, ADR-008). Timers stay in Home Assistant's timer lists; Seneschal stores none.

- With a room: the timer goes on the timer list of one of that room's satellites (the one the
  administrator chose for the room, else the first by name), through `timer_list.create_timer`.
- Without one: when the requesting satellite has a timer list, the request is declined, so the
  router hands the original words to Home Assistant and its own behaviour applies. With no such
  satellite, such as a text request from the Home Assistant app, the core asks which room.

Every other timer request (cancel, pause, "how long is left") has no sentence here, so it goes
to Home Assistant, which finds timers across every list.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast

from pydantic import BaseModel, ConfigDict, Field
from whenever import TimeDelta

from seneschal.api import (
    DECLINED,
    MODULE_API_VERSION,
    DurationFact,
    Fact,
    FactSpec,
    HaAccess,
    Health,
    HomeAssistantError,
    HomeAssistantUnavailable,
    Manifest,
    Module,
    ModuleHost,
    Outcome,
    OutcomeSpec,
    RequestContext,
    RoomFact,
    SatellitePlace,
    TextFact,
    ToolSpec,
)

#: The longest timer this starts; longer requests go to Home Assistant, which says no.
MAX_S = 24 * 3600


class TimersSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Per room (area ID), the satellite (device ID) whose timer list holds timers started there
    #: by name. A room not named uses its first satellite with a timer list, by name.
    room_timer_satellite: dict[str, str] = Field(default_factory=dict[str, str])


def seconds(arguments: Mapping[str, object]) -> int:
    """The timer's length from its `hours`, `minutes` and `seconds` arguments."""
    total = 0
    for name, scale in (("hours", 3600), ("minutes", 60), ("seconds", 1)):
        value = arguments.get(name)
        if isinstance(value, int | float) and not isinstance(value, bool):
            total += round(value * scale)
    return total


def clock(total: int) -> str:
    """A length as Home Assistant's `HH:MM:SS`."""
    return f"{total // 3600:02d}:{total % 3600 // 60:02d}:{total % 60:02d}"


class TimersSkill(Module[TimersSettings]):
    settings_model = TimersSettings

    def __init__(self, host: ModuleHost, settings: TimersSettings) -> None:
        super().__init__(host, settings)

    @classmethod
    def manifest(cls) -> Manifest:
        room = FactSpec(type="room", description="The room the timer is in")
        return Manifest(
            id="core.skill.timers",
            version="0.1.0",
            api=MODULE_API_VERSION,
            kinds=("skill",),
            tools=(
                ToolSpec(
                    id="core.timers.start",
                    arguments={
                        "hours": "integer?",
                        "minutes": "integer?",
                        "seconds": "integer?",
                        "name": "string?",
                        "room": "string?",
                    },
                    outcomes=(
                        "core.timer.started",
                        "core.timer.no_timer_list",
                        "core.timer.failed",
                        "core.ask.room",
                        "core.room.unknown",
                    ),
                    description="Start a timer, in another room too",
                ),
            ),
            outcomes=(
                OutcomeSpec(
                    key="core.timer.started",
                    description="A timer was started in a room the request named",
                    facts={
                        "duration": FactSpec(type="duration", description="How long it runs"),
                        "name": FactSpec(
                            type="text",
                            optional=True,
                            example=TextFact(value="pasta"),
                            description="Its name, when it was given one",
                        ),
                        "room": room,
                    },
                ),
                OutcomeSpec(
                    key="core.timer.no_timer_list",
                    description="The room named has no satellite that can hold timers",
                    facts={"room": room},
                ),
                OutcomeSpec(
                    key="core.timer.failed",
                    description="Home Assistant could not start the timer",
                    facts={"room": room},
                ),
            ),
            ha=HaAccess(
                domains=("timer_list",),
                actions=("timer_list.create_timer",),
                commands=("assist_satellite/get_configuration",),
            ),
        )

    def health(self) -> Health:
        if not self.host.home_assistant.connected:
            return Health.down("Home Assistant unreachable")
        return Health.ok()

    async def run(
        self, tool_id: str, arguments: Mapping[str, object], context: RequestContext
    ) -> Outcome:
        total = seconds(arguments)
        if tool_id != "core.timers.start" or not 0 < total <= MAX_S:
            return Outcome(key=DECLINED)
        room = arguments.get("room")
        try:
            if not isinstance(room, str) or not room:
                if await self._own_list(context) is not None:
                    return Outcome(key=DECLINED)
                return Outcome(key="core.ask.room", continue_conversation=True)
            return await self._start(room, total, arguments.get("name"))
        except HomeAssistantUnavailable:
            return Outcome(key="core.ha.unavailable", severity="error")

    async def _own_list(self, context: RequestContext) -> str | None:
        """The requesting satellite's timer list, if it has one."""
        entity = context.satellite_id
        if entity is None and context.device_id is not None:
            entity = next(
                (
                    s.entity_id
                    for s in self.host.places.satellites()
                    if s.device_id == context.device_id
                ),
                None,
            )
        return await self._timer_list(entity) if entity else None

    async def _timer_list(self, entity_id: str) -> str | None:
        try:
            config = await self.host.home_assistant.command(
                "assist_satellite/get_configuration", entity_id=entity_id
            )
        except HomeAssistantError as err:
            self.host.logger.info("no configuration for a satellite: %s", err)
            return None
        if not isinstance(config, dict):
            return None
        found = cast("dict[str, object]", config).get("timer_list_entity_id")
        return found if isinstance(found, str) and found else None

    def _candidates(self, area_id: str) -> list[SatellitePlace]:
        """The room's satellites, the administrator's choice first."""
        chosen = self.settings.room_timer_satellite.get(area_id)
        found = [s for s in self.host.places.satellites() if s.area_id == area_id]
        return sorted(found, key=lambda s: s.device_id != chosen)

    async def _start(self, area_id: str, total: int, name: object) -> Outcome:
        area = next((a for a in self.host.places.areas() if a.id == area_id), None)
        if area is None:
            return Outcome(key="core.room.unknown", severity="warning")
        room = RoomFact(area_id=area.id, name=area.name)
        timer_list = None
        for satellite in self._candidates(area_id):
            timer_list = await self._timer_list(satellite.entity_id)
            if timer_list is not None:
                break
        if timer_list is None:
            return Outcome(key="core.timer.no_timer_list", severity="warning", facts={"room": room})
        data: dict[str, object] = {"duration": clock(total)}
        if isinstance(name, str) and name.strip():
            data["name"] = name.strip()
        try:
            await self.host.home_assistant.command(
                "call_service",
                domain="timer_list",
                service="create_timer",
                service_data=data,
                target={"entity_id": timer_list},
            )
        except HomeAssistantError as err:
            self.host.logger.warning("a timer could not be started: %s", err)
            return Outcome(key="core.timer.failed", severity="error", facts={"room": room})
        facts: dict[str, Fact] = {
            "duration": DurationFact.of(TimeDelta(seconds=total)),
            "room": room,
        }
        if "name" in data:
            facts["name"] = TextFact(value=str(data["name"]))
        return Outcome(key="core.timer.started", facts=facts)
