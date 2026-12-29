"""A house for `core.skill.calls`: rooms on floors, satellites, and what is said on each."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from whenever import Instant

from seneschal.api import (
    Announced,
    AreaRef,
    FloorRef,
    Outcome,
    PersonRef,
    RequestContext,
    SatellitePlace,
    SatelliteState,
)
from seneschal.core.modules import NoPlaces
from seneschal.modules.skill_calls import CallsSettings, CallsSkill
from tests.fakes.host import FakeHost

HALL = RequestContext(
    character_id="isabeau",
    character_name="Isabeau",
    language="en",
    text="",
    conversation_id="c1",
    device_id="hall",
    satellite_id="assist_satellite.hall",
    area_id="hall",
)
CHAT = RequestContext(character_id="isabeau", language="en", text="", conversation_id="chat")
SAM = PersonRef(id="p1", name="Sam", source="voice")


def at(room: str) -> RequestContext:
    """A request made in another room."""
    satellite = f"assist_satellite.{room}"
    return HALL.model_copy(update={"device_id": room, "satellite_id": satellite, "area_id": room})


class Places(NoPlaces):
    """A hall and a kitchen with two satellites, a study upstairs, and an attic with none."""

    def __init__(self) -> None:
        self.states: dict[str, str] = {}
        #: When the quiet time that is on in a room ends.
        self.quiet: dict[str, Instant] = {}
        self.followers: list[Callable[[SatelliteState], None]] = []
        self.placed: list[tuple[str, str | None]] = [
            ("hall", "hall"),
            ("kitchen", "kitchen"),
            ("oven", "kitchen"),
            ("study", "study"),
        ]

    def areas(self) -> list[AreaRef]:
        floors = {"hall": "ground", "kitchen": "ground", "study": "first", "attic": "loft"}
        aliases = {"study": ("Office",)}
        return [
            AreaRef(id=n, name=n.capitalize(), aliases=aliases.get(n, ()), floor_id=f)
            for n, f in floors.items()
        ]

    def floors(self) -> list[FloorRef]:
        names = {"ground": "Downstairs", "first": "Upstairs", "loft": "Loft"}
        return [FloorRef(id=f, name=n) for f, n in names.items()]

    def quiet_until(self, area_id: str | None, at: Instant | None = None) -> Instant | None:
        return self.quiet.get(area_id or "")

    def satellites(self) -> list[SatellitePlace]:
        return [
            SatellitePlace(device_id=d, entity_id=f"assist_satellite.{d}", name=d, area_id=a)
            for d, a in self.placed
        ]

    def satellite_state(self, entity_id: str) -> str | None:
        return self.states.get(entity_id)

    def follow_satellites(self, callback: Callable[[SatelliteState], None]) -> Callable[[], None]:
        self.followers.append(callback)
        return lambda: self.followers.remove(callback)

    def become(self, entity_id: str, state: str) -> None:
        self.states[entity_id] = state
        for f in list(self.followers):
            f(SatelliteState(entity_id=entity_id, state=state))


class Speaking:
    """Records what is said where; each satellite answers as set."""

    def __init__(self) -> None:
        self.said: list[tuple[str, Outcome, bool]] = []
        self.results: dict[str, Announced] = {}
        self.hold: asyncio.Event | None = None

    async def _speak(self, entity_id: str, outcome: Outcome, urgent: bool) -> Announced:
        self.said.append((entity_id.removeprefix("assist_satellite."), outcome, urgent))
        if self.hold is not None:
            await self.hold.wait()
        return self.results.get(
            entity_id.removeprefix("assist_satellite."), Announced(result="said")
        )

    async def say(self, entity_id: str, outcome: Outcome, *, urgent: bool = False) -> Announced:
        return await self._speak(entity_id, outcome, urgent)

    async def ask(self, entity_id: str, outcome: Outcome) -> Announced:
        return await self._speak(entity_id, outcome, False)

    def heard(self) -> list[tuple[str, str]]:
        return [(where, o.key) for where, o, _ in self.said]

    def where(self) -> list[str]:
        return sorted(where for where, _, _ in self.said)


class House:
    def __init__(self, **settings: Any) -> None:
        self.host = FakeHost()
        self.places = Places()
        self.speaking = Speaking()
        self.host.where = self.places
        self.host.speaking = self.speaking
        self.skill = CallsSkill(self.host, CallsSettings(**settings))

    async def run(self, tool: str, context: RequestContext = HALL, **arguments: object) -> Outcome:
        return await self.skill.run(f"core.calls.{tool}", arguments, context)


async def settle() -> None:
    for _ in range(20):
        await asyncio.sleep(0)
