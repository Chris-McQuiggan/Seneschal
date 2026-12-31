"""Rooms from Home Assistant's registries (design 8, ADR-007).

A request's room is the Home Assistant area of the device that sent it, or of its satellite
entity when the device has none. Nothing else places a person: no presence, tracking or camera
entity is read. The core lists the area, floor, device and entity registries over the WebSocket
API as a non-admin user, and lists them again when Home Assistant reports a change.

The administrator may override a device's room in the panel (design 8). An override applies to
Seneschal's own tools only: requests delegated to Home Assistant carry the device, and HA uses its
own area for it.

The same registry rows tell which devices are satellites (they have an `assist_satellite` entity)
and which select entities set their wake words and assistants, by the entities' translation keys.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Protocol, cast

from pydantic import BaseModel, ConfigDict
from whenever import Instant

from seneschal.api import (
    AreaRef,
    FloorRef,
    Health,
    HomeAssistantError,
    HomeAssistantUnavailable,
    SatellitePlace,
    SatelliteState,
)
from seneschal.core.entity_states import DomainStates

log = logging.getLogger(__name__)

REGISTRY_EVENTS = (
    "area_registry_updated",
    "floor_registry_updated",
    "device_registry_updated",
    "entity_registry_updated",
)
DEBOUNCE_S = 1.0
ROOM_SETTINGS = "rooms"
# Translation keys of the selects Home Assistant gives a satellite: the first and second assistant
# (pipeline) and wake word. ESPHome-protocol satellites have all four; a Wyoming-protocol
# satellite has one assistant.
SATELLITE_SELECTS = ("pipeline", "pipeline_n", "wake_word", "wake_word_n")
#: A wake word select's option for none.
NO_WAKE_WORD = "no_wake_word"


class RoomSettings(BaseModel):
    """Rooms the administrator set for devices, overriding Home Assistant's areas for Seneschal's
    own tools."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    overrides: dict[str, str] = {}


class _Ha(Protocol):
    @property
    def connected(self) -> bool: ...

    async def command(self, type_: str, **payload: object) -> object: ...

    async def subscribe(
        self, handler: Callable[[dict[str, object]], None], type_: str, **payload: object
    ) -> None: ...

    def on_connect(self, callback: Callable[[], Awaitable[None]]) -> None: ...


@dataclass(frozen=True)
class Area:
    id: str
    name: str
    floor_id: str | None = None
    #: The other names Home Assistant knows it by ("lounge" for the living room).
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class Floor:
    id: str
    name: str
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class SatelliteEntities:
    """A satellite device's `assist_satellite` entity and its selects, by translation key."""

    device_id: str
    entity_id: str
    selects: dict[str, str]


def _rows(result: object) -> list[dict[str, object]]:
    if not isinstance(result, list):
        return []
    return [
        cast("dict[str, object]", r) for r in cast("list[object]", result) if isinstance(r, dict)
    ]


def _text(row: dict[str, object], key: str) -> str | None:
    value = row.get(key)
    return value if isinstance(value, str) and value else None


def _aliases(row: dict[str, object]) -> tuple[str, ...]:
    """A registry row's aliases, trimmed, without blanks and repeats, in order."""
    value = row.get("aliases")
    if not isinstance(value, list):
        return ()
    found = (a.strip() for a in cast("list[object]", value) if isinstance(a, str))
    return tuple(dict.fromkeys(a for a in found if a))


def spoken_names(places: Iterable[Area | Floor]) -> dict[str, str]:
    """Each name and alias, as said in any case, to its area or floor ID. A name two places
    share goes to the first by ID, and a place's own name wins over another's alias."""
    found: dict[str, str] = {}
    ordered = sorted(places, key=lambda p: p.id)
    for place in ordered:
        found.setdefault(place.name.casefold(), place.id)
    for place in ordered:
        for alias in place.aliases:
            found.setdefault(alias.casefold(), place.id)
    return found


class Rooms:
    def __init__(self, ha: _Ha, debounce_s: float = DEBOUNCE_S) -> None:
        self._ha = ha
        self._debounce_s = debounce_s
        self.areas: dict[str, Area] = {}
        self.floors: dict[str, Floor] = {}
        self._device_area: dict[str, str] = {}
        self._entity_area: dict[str, str] = {}
        self._entity_device: dict[str, str] = {}
        #: Each registered entity's integration (`moon`), to offer entities by integration.
        self.platforms: dict[str, str] = {}
        self.device_names: dict[str, str] = {}
        self.satellites: dict[str, SatelliteEntities] = {}
        #: Each entity that can be sent a notification, to its device's name.
        self.notifiers: dict[str, str] = {}
        self.overrides: dict[str, str] = {}
        self._loaded = False
        self.problem = ""
        self._pending: asyncio.Task[None] | None = None
        #: Set by a change; the registries are read again until none came while reading.
        self._stale = False
        #: Called when the areas' names change, so sentences naming rooms can follow.
        self.on_areas_changed: Callable[[], None] = lambda: None
        #: Called when the registries were read or a room was set, so any device may be in
        #: another room, or have another name.
        self.on_places_read: Callable[[], None] = lambda: None

    def attach(self) -> None:
        """List the registries, and follow their changes, on every connection."""
        self._ha.on_connect(self._connected)

    async def _connected(self) -> None:
        # Followed first, so that a change made while the registries are read is not missed.
        for event in REGISTRY_EVENTS:
            try:
                await self._ha.subscribe(self._changed, "subscribe_events", event_type=event)
            except (HomeAssistantError, HomeAssistantUnavailable) as err:
                log.warning("cannot follow %s: %s", event, err)
        await self.refresh()

    def _changed(self, _event: dict[str, object]) -> None:
        self._stale = True
        if self._pending is None or self._pending.done():
            self._pending = asyncio.create_task(self._refresh_soon())

    async def _refresh_soon(self) -> None:
        while self._stale:
            await asyncio.sleep(self._debounce_s)
            self._stale = False
            await self.refresh()

    async def close(self) -> None:
        if self._pending is not None:
            self._pending.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._pending

    async def refresh(self) -> bool:
        try:
            areas = _rows(await self._ha.command("config/area_registry/list"))
            floors = _rows(await self._ha.command("config/floor_registry/list"))
            devices = _rows(await self._ha.command("config/device_registry/list"))
            entities = await self._ha.command("config/entity_registry/list_for_display")
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            self.problem = f"registries unavailable: {err}"
            log.warning("could not read Home Assistant's registries: %s", err)
            return False
        before = self.areas
        self.areas = {
            a: Area(a, _text(row, "name") or a, _text(row, "floor_id"), _aliases(row))
            for row in areas
            if (a := _text(row, "area_id"))
        }
        before_floors = self.floors
        self.floors = {
            f: Floor(f, _text(row, "name") or f, _aliases(row))
            for row in floors
            if (f := _text(row, "floor_id"))
        }
        self._device_area = {
            d: a for row in devices if (d := _text(row, "id")) and (a := _text(row, "area_id"))
        }
        listed = (
            _rows(cast("dict[str, object]", entities).get("entities"))
            if isinstance(entities, dict)
            else []
        )
        self._entity_area = {
            e: a for row in listed if (e := _text(row, "ei")) and (a := _text(row, "ai"))
        }
        self._entity_device = {
            e: d for row in listed if (e := _text(row, "ei")) and (d := _text(row, "di"))
        }
        self.platforms = {
            e: p for row in listed if (e := _text(row, "ei")) and (p := _text(row, "pl"))
        }
        self.device_names = {
            d: _text(row, "name_by_user") or _text(row, "name") or d
            for row in devices
            if (d := _text(row, "id"))
        }
        self.satellites = _satellites(listed)
        self.notifiers = {
            e: self.device_names.get(self._entity_device.get(e, ""), "") or _text(row, "en") or e
            for row in listed
            if (e := _text(row, "ei")) and e.startswith("notify.")
        }
        self._loaded = True
        self.problem = ""
        if self.areas != before or self.floors != before_floors:
            try:
                self.on_areas_changed()
            except Exception:
                log.exception("following the areas' new names failed")
        self._places_read()
        log.info(
            "rooms: %d areas, %d devices with an area", len(self.areas), len(self._device_area)
        )
        return True

    def _places_read(self) -> None:
        try:
            self.on_places_read()
        except Exception:
            log.exception("following where devices are failed")

    def room_for(self, device_id: str | None, satellite_id: str | None) -> Area | None:
        """The area of the requesting device; else of its satellite entity, or that entity's
        device. None when neither has one."""
        owner = self._entity_device.get(satellite_id) if satellite_id else None
        for device in (device_id, owner):
            if device and (override := self.areas.get(self.overrides.get(device, ""))):
                return override
        area_id: str | None = None
        if device_id:
            area_id = self._device_area.get(device_id)
        if area_id is None and satellite_id:
            area_id = self._entity_area.get(satellite_id)
            if area_id is None and owner:
                area_id = self._device_area.get(owner)
        return self.areas.get(area_id) if area_id else None

    def beside(self, device_id: str, domain: str) -> list[str]:
        """The entities of a domain that are a satellite's own or in its room, such as the media
        players people hear when they talk to it."""
        satellite = self.satellites.get(device_id)
        room = self.room_for(device_id, satellite.entity_id if satellite else None)
        return sorted(
            e
            for e in self._entity_device.keys() | self._entity_area.keys()
            if e.startswith(f"{domain}.")
            and (
                self._entity_device.get(e) == device_id
                or (room is not None and self.room_for(None, e) == room)
            )
        )

    def ha_area(self, device_id: str) -> Area | None:
        """The area Home Assistant gives a device, or its satellite entity; overrides aside."""
        area_id = self._device_area.get(device_id)
        satellite = self.satellites.get(device_id)
        if area_id is None and satellite is not None:
            area_id = self._entity_area.get(satellite.entity_id)
        return self.areas.get(area_id) if area_id else None

    def entity_area(self, entity_id: str) -> str | None:
        """An entity's own area, else its device's, as Home Assistant has it."""
        own = self._entity_area.get(entity_id)
        return own or self._device_area.get(self._entity_device.get(entity_id, ""))

    def area_refs(self) -> list[AreaRef]:
        """Every area, for modules (`seneschal.api.Places`)."""
        return [
            AreaRef(id=a.id, name=a.name, aliases=a.aliases, floor_id=a.floor_id)
            for a in self.areas.values()
        ]

    def satellite_places(self) -> list[SatellitePlace]:
        """Every satellite with the room Seneschal gives it, overrides included, by name."""
        found = [
            SatellitePlace(
                device_id=device_id,
                entity_id=s.entity_id,
                name=self.device_names.get(device_id, device_id),
                area_id=room.id if (room := self.room_for(device_id, s.entity_id)) else None,
            )
            for device_id, s in self.satellites.items()
        ]
        return sorted(found, key=lambda p: (p.name.casefold(), p.device_id))

    def set_overrides(self, settings: RoomSettings) -> None:
        self.overrides = dict(settings.overrides)
        self._places_read()

    def health(self) -> Health:
        missing = sorted(a for a in self.overrides.values() if self._loaded and a not in self.areas)
        if self.problem:
            return Health.degraded(self.problem)
        if not self._loaded:
            return Health(
                state="degraded", reason="registries not read yet", because="home_assistant"
            )
        if missing:
            return Health.degraded(
                "a room override names an area Home Assistant no longer has: " + ", ".join(missing)
            )
        return Health.ok()


def _satellites(entities: list[dict[str, object]]) -> dict[str, SatelliteEntities]:
    """Satellite devices and their selects. A satellite entity without a device has no selects
    to find, so it is left out."""
    found: dict[str, SatelliteEntities] = {}
    for row in entities:
        entity_id, device_id = _text(row, "ei"), _text(row, "di")
        if entity_id and device_id and entity_id.startswith("assist_satellite."):
            found.setdefault(device_id, SatelliteEntities(device_id, entity_id, {}))
    for row in entities:
        entity_id, device_id, key = _text(row, "ei"), _text(row, "di"), _text(row, "tk")
        satellite = found.get(device_id or "")
        if (
            satellite is not None
            and entity_id
            and entity_id.startswith("select.")
            and key in SATELLITE_SELECTS
        ):
            satellite.selects.setdefault(key, entity_id)
    return found


class RoomPlaces:
    """The rooms and satellites as modules see them (`seneschal.api.Places`)."""

    def __init__(
        self,
        rooms: Rooms,
        states: DomainStates | None = None,
        quiet: Callable[[str | None, Instant], Instant | None] = lambda _area, _at: None,
        timers_on: Callable[[], Iterable[str]] = tuple,
    ) -> None:
        self._rooms = rooms
        #: The satellites, by device ID, that hold their rooms' timers.
        self._timers_on = timers_on
        self._states = states
        self._quiet = quiet

    def areas(self) -> list[AreaRef]:
        return self._rooms.area_refs()

    def floors(self) -> list[FloorRef]:
        floors = self._rooms.floors.values()
        return [FloorRef(id=f.id, name=f.name, aliases=f.aliases) for f in floors]

    def satellites(self) -> list[SatellitePlace]:
        chosen = set(self._timers_on())
        places = self._rooms.satellite_places()
        return sorted(places, key=lambda place: place.device_id not in chosen)

    def quiet_until(self, area_id: str | None, at: Instant | None = None) -> Instant | None:
        return self._quiet(area_id, at or Instant.now())

    def room_of(self, entity_id: str) -> str | None:
        return self._rooms.entity_area(entity_id)

    def satellite_state(self, entity_id: str) -> str | None:
        return self._states.states.get(entity_id) if self._states else None

    def follow_satellites(self, callback: Callable[[SatelliteState], None]) -> Callable[[], None]:
        if self._states is None:
            return lambda: None
        return self._states.followers.follow(callback)
