"""Satellites and rooms, as `core.skill.calls` speaks of them."""

from __future__ import annotations

import re
from collections.abc import Iterable

from seneschal.api import (
    AreaRef,
    FloorRef,
    ListFact,
    Places,
    RequestContext,
    RoomFact,
    SatellitePlace,
)

_ITS = re.compile(r"(?:the|my|our) ", re.IGNORECASE)


def own_satellite(places: Places, context: RequestContext) -> SatellitePlace | None:
    """The satellite a request came from."""
    return next(
        (
            s
            for s in places.satellites()
            if s.entity_id == context.satellite_id
            or (context.device_id is not None and s.device_id == context.device_id)
        ),
        None,
    )


def area(places: Places, area_id: str | None) -> AreaRef | None:
    return next((a for a in places.areas() if a.id == area_id), None)


def room_fact(places: Places, area_id: str | None) -> RoomFact | None:
    found = area(places, area_id)
    return None if found is None else RoomFact(area_id=found.id, name=found.name)


def floor_fact(places: Places, floor_id: str | None) -> RoomFact | None:
    """A floor, named as a room is. It is none: a line that asks whether it is a certain room must
    not take it for one."""
    found = next((f for f in places.floors() if f.id == floor_id), None)
    return None if found is None else RoomFact(area_id="", name=found.name)


def floor_named(places: Places, said: str) -> FloorRef | None:
    return next((f for f in places.floors() if _is_called(f, said)), None)


def place_named(places: Places, said: str) -> RoomFact:
    """A place as somebody said it: a room or a floor when it is one that Home Assistant knows, and
    otherwise what they called it, such as "shed" for "the shed and I can't get up"."""
    whole = _ITS.sub("", said.strip(), count=1)
    name = whole
    for name in (whole, re.split(r" and |, ", whole, maxsplit=1)[0]):
        if (room := next((a for a in places.areas() if _is_called(a, name)), None)) is not None:
            return RoomFact(area_id=room.id, name=room.name)
        if (floor := floor_named(places, name)) is not None:
            return RoomFact(area_id="", name=floor.name)
    return RoomFact(area_id="", name=name)


def _is_called(place: AreaRef | FloorRef, said: str) -> bool:
    return said.casefold() in {name.casefold() for name in (place.name, *place.aliases)}


def called(places: Places, satellite: SatellitePlace) -> str:
    """What a satellite is called: its room."""
    found = area(places, satellite.area_id)
    return found.name if found else satellite.name


def place(context: RequestContext) -> str | None:
    """Where a request was made: "cancel" is for what was asked for there."""
    return context.device_id or context.satellite_id or context.conversation_id


def names(found: Iterable[str]) -> ListFact:
    """Names in order, each once."""
    return ListFact(items=tuple(dict.fromkeys(found)))
