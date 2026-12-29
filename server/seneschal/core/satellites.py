"""Satellites: their rooms, wake words and the characters answering them (design 5.3, 7.4, 8).

Since Home Assistant 2025.10 an ESPHome-protocol satellite (Voice PE, other ESPHome devices,
Linux Voice Assistant) has two wake words, each with its own assistant (pipeline), set through
four select entities that a non-admin user may set. A Wyoming-protocol satellite has one
assistant select. `assist_satellite/set_wake_words` needs an administrator, so Seneschal uses the
selects, then reads them and the satellite's configuration back, and sets them again if Home
Assistant and the satellite disagree (seen once with Linux Voice Assistant, right after pairing).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from typing import Protocol, cast

from pydantic import BaseModel, ConfigDict

from seneschal.core.characters import Character
from seneschal.core.listening import Listening, ListeningMode
from seneschal.core.pipelines import PREFERRED
from seneschal.core.rooms import NO_WAKE_WORD, Rooms

log = logging.getLogger(__name__)

SETTLE_S = 1.0
ATTEMPTS = 3
#: Home Assistant's `AssistSatelliteEntityFeature.START_CONVERSATION`.
START_CONVERSATION = 2
# (slot, translation key of its wake word select, of its assistant select)
SLOTS = ((1, "wake_word", "pipeline"), (2, "wake_word_n", "pipeline_n"))


class _Ha(Protocol):
    async def command(self, type_: str, **payload: object) -> object: ...


class _Owners(Protocol):
    def owner(self, pipeline_name: str) -> Character | None: ...


class Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Choice(Model):
    """One option of a select. For an assistant: the character whose pipeline it is, if any."""

    value: str
    character_id: str | None = None
    character_name: str | None = None


class Select(Model):
    entity_id: str
    current: str | None
    options: tuple[Choice, ...]
    available: bool


class Slot(Model):
    """A wake word and the assistant that answers it."""

    index: int
    wake_word: Select | None
    assistant: Select | None


class AreaOut(Model):
    id: str
    name: str


class SatelliteOut(Model):
    device_id: str
    name: str
    entity_id: str
    online: bool
    ha_area: AreaOut | None
    room_override: str | None
    room: AreaOut | None
    slots: tuple[Slot, ...]
    #: Whether it listens for more after a reply (design 6.5), as the administrator set it.
    more: ListeningMode
    #: Whether it has a display, connected now, that can end that: what `auto` depends on.
    more_ends: bool


class Assignment(Model):
    """Options to choose; a slot left out (None) keeps its current option."""

    wake_word_1: str | None = None
    assistant_1: str | None = None
    wake_word_2: str | None = None
    assistant_2: str | None = None


class AssignmentResult(Model):
    satellite: SatelliteOut
    settled: bool


class SatelliteError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _dict(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


def _strings(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [v for v in cast("list[object]", value) if isinstance(v, str)]


class Satellites:
    def __init__(
        self,
        ha: _Ha,
        rooms: Rooms,
        owners: _Owners,
        listening: Listening | None = None,
        settle_s: float = SETTLE_S,
    ) -> None:
        self._ha = ha
        self._rooms = rooms
        self._owners = owners
        self._listening = listening if listening is not None else Listening()
        self._settle_s = settle_s
        self._lock = asyncio.Lock()

    async def _states(self) -> dict[str, dict[str, object]]:
        rows = await self._ha.command("get_states")
        states: dict[str, dict[str, object]] = {}
        for row in cast("list[object]", rows) if isinstance(rows, list) else []:
            entity_id = _dict(row).get("entity_id")
            if isinstance(entity_id, str):
                states[entity_id] = _dict(row)
        return states

    def _select(
        self, entity_id: str | None, states: Mapping[str, dict[str, object]], assistant: bool
    ) -> Select | None:
        if entity_id is None:
            return None
        state = states.get(entity_id, {})
        current = state.get("state")
        options = _strings(_dict(state.get("attributes")).get("options"))
        choices: list[Choice] = []
        for option in options:
            owner = self._owners.owner(option) if assistant and option != PREFERRED else None
            choices.append(
                Choice(
                    value=option,
                    character_id=owner.id if owner else None,
                    character_name=owner.name if owner else None,
                )
            )
        available = isinstance(current, str) and current not in ("unavailable", "unknown")
        return Select(
            entity_id=entity_id,
            current=current if available and isinstance(current, str) else None,
            options=tuple(choices),
            available=available,
        )

    def _describe(self, device_id: str, states: Mapping[str, dict[str, object]]) -> SatelliteOut:
        satellite = self._rooms.satellites[device_id]
        slots: list[Slot] = []
        for index, wake_key, assistant_key in SLOTS:
            wake = self._select(satellite.selects.get(wake_key), states, assistant=False)
            assistant = self._select(satellite.selects.get(assistant_key), states, assistant=True)
            if wake or assistant:
                slots.append(Slot(index=index, wake_word=wake, assistant=assistant))
        ha_area = self._rooms.ha_area(device_id)
        override = self._rooms.overrides.get(device_id)
        room = self._rooms.room_for(device_id, satellite.entity_id)
        return SatelliteOut(
            device_id=device_id,
            name=self._rooms.device_names.get(device_id, device_id),
            entity_id=satellite.entity_id,
            online=states.get(satellite.entity_id, {}).get("state") not in (None, "unavailable"),
            ha_area=AreaOut(id=ha_area.id, name=ha_area.name) if ha_area else None,
            room_override=override,
            room=AreaOut(id=room.id, name=room.name) if room else None,
            slots=tuple(slots),
            more=self._listening.mode(device_id),
            more_ends=self._listening.ends_itself(device_id),
        )

    async def list(self) -> list[SatelliteOut]:
        states = await self._states()
        found = [self._describe(d, states) for d in self._rooms.satellites]
        return sorted(found, key=lambda s: (s.name.casefold(), s.device_id))

    async def get(self, device_id: str) -> SatelliteOut:
        if device_id not in self._rooms.satellites:
            raise SatelliteError("not_found", "No such satellite.")
        return self._describe(device_id, await self._states())

    async def answering(self, device_id: str) -> tuple[Character | None, ...]:
        """Who answers each of a satellite's wake words, first one first; None for an assistant
        that is no character's."""
        satellite = self._rooms.satellites.get(device_id)
        if satellite is None:
            return ()
        states = await self._states()
        found: list[Character | None] = []
        for _index, _wake, key in SLOTS:
            if (select := satellite.selects.get(key)) is not None:
                option = states.get(select, {}).get("state")
                found.append(self._owners.owner(option) if isinstance(option, str) else None)
        return tuple(found)

    async def can_ask(self, entity_id: str) -> bool:
        """Whether a satellite can speak and then listen: those of Home Assistant's Wyoming
        integration only speak."""
        state = (await self._states()).get(entity_id, {})
        features = _dict(state.get("attributes")).get("supported_features")
        return not isinstance(features, int) or bool(features & START_CONVERSATION)

    def areas(self) -> list[AreaOut]:
        return sorted(
            (AreaOut(id=a.id, name=a.name) for a in self._rooms.areas.values()),
            key=lambda a: a.name.casefold(),
        )

    async def assign(self, device_id: str, assignment: Assignment) -> AssignmentResult:
        """Set the chosen options, then read them back and set any that did not hold again."""
        async with self._lock:
            return await self._assign(device_id, assignment)

    async def _assign(self, device_id: str, assignment: Assignment) -> AssignmentResult:
        satellite = self._rooms.satellites.get(device_id)
        if satellite is None:
            raise SatelliteError("not_found", "No such satellite.")
        chosen = {
            "wake_word": assignment.wake_word_1,
            "pipeline": assignment.assistant_1,
            "wake_word_n": assignment.wake_word_2,
            "pipeline_n": assignment.assistant_2,
        }
        states = await self._states()
        wanted: dict[str, str] = {}
        for key, option in chosen.items():
            if option is None:
                continue
            entity_id = satellite.selects.get(key)
            if entity_id is None:
                raise SatelliteError("no_such_slot", "This satellite has no such setting.")
            options = _strings(_dict(states.get(entity_id, {}).get("attributes")).get("options"))
            if option not in options:
                raise SatelliteError("unknown_option", f"'{option}' is not one of its options.")
            wanted[entity_id] = option
        wake_selects = [
            e for k in ("wake_word", "wake_word_n") if (e := satellite.selects.get(k)) in wanted
        ]
        pending = dict(wanted)
        for _ in range(ATTEMPTS):
            for entity_id, option in pending.items():
                await self._ha.command(
                    "call_service",
                    domain="select",
                    service="select_option",
                    service_data={"option": option},
                    target={"entity_id": entity_id},
                )
            await asyncio.sleep(self._settle_s)
            states = await self._states()
            pending = {e: o for e, o in wanted.items() if states.get(e, {}).get("state") != o}
            if (
                wake_selects
                and not pending
                and not await self._wake_words_agree(satellite.entity_id, satellite.selects, states)
            ):
                pending = {e: wanted[e] for e in wake_selects}
            if not pending:
                return AssignmentResult(satellite=self._describe(device_id, states), settled=True)
            log.info(
                "satellite %s: %d settings did not hold; setting again", device_id, len(pending)
            )
        log.warning("satellite %s: Home Assistant and the satellite still disagree", device_id)
        return AssignmentResult(satellite=self._describe(device_id, states), settled=False)

    async def _wake_words_agree(
        self, entity_id: str, selects: Mapping[str, str], states: Mapping[str, dict[str, object]]
    ) -> bool:
        """Whether the wake words the satellite reports active are those its selects show."""
        config = _dict(
            await self._ha.command("assist_satellite/get_configuration", entity_id=entity_id)
        )
        ids = {
            name: word_id
            for row in cast("list[object]", config.get("available_wake_words") or [])
            if isinstance(name := _dict(row).get("wake_word"), str)
            and isinstance(word_id := _dict(row).get("id"), str)
        }
        shown = {
            ids.get(str(states.get(e, {}).get("state")), "?")
            for k in ("wake_word", "wake_word_n")
            if (e := selects.get(k)) is not None
            and states.get(e, {}).get("state") not in (None, NO_WAKE_WORD)
        }
        return shown == set(_strings(config.get("active_wake_words")))
