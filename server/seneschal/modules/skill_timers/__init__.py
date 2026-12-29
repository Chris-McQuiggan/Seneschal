"""`core.skill.timers`: starts a timer in a named room, and rings one in other rooms too, which Home
Assistant's own voice timers cannot (design 10.1, ADR-008). Timers stay in Home Assistant's timer
lists; Seneschal stores none.

- With a room: the timer goes on the timer list of one of that room's satellites (the one the
  administrator chose for the room, else the first by name), through `timer_list.create_timer`.
- Without one: when the requesting satellite has a timer list, the request is declined, so the
  router hands the original words to Home Assistant and its own behaviour applies. With no such
  satellite, such as a text request from the Home Assistant app, the core asks which room.
- With rooms to ring in: this starts the timer even on the requesting satellite's own list, since
  it needs the timer's ID, and `ringing` rings it there when it finishes.

Every other timer request (cancel, pause, "how long is left") has no sentence here, so it goes
to Home Assistant, which finds timers across every list.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import cast

from pydantic import BaseModel, ConfigDict, Field
from whenever import Instant, TimeDelta

from seneschal.api import (
    DECLINED,
    MODULE_API_VERSION,
    AreaRef,
    Ask,
    CountFact,
    DurationFact,
    Fact,
    FactSpec,
    HaAccess,
    Health,
    HomeAssistantError,
    HomeAssistantUnavailable,
    ListFact,
    Manifest,
    Module,
    ModuleHost,
    Outcome,
    OutcomeSpec,
    RequestContext,
    Rings,
    RoomFact,
    SatellitePlace,
    TextFact,
    ToolSpec,
    formatting,
)
from seneschal.modules.skill_timers.ringing import Ringing, Watch, as_dict, as_rows, instant

#: The longest timer this starts; longer requests go to Home Assistant, which says no.
MAX_S = 24 * 3600
#: The `ring` argument for every room, and for the room it was said in.
EVERYWHERE = "*"
HERE = "here"
#: "Just ring it here", whose "just" the sentences do not see, as politeness is left out of them.
_JUST_HERE = re.compile(r".*\bjust\b(?!.*\b(?:too|also|as well)\b)", re.IGNORECASE)
#: Home Assistant's `AssistSatelliteEntityFeature.ANNOUNCE`.
ANNOUNCE = 1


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


@dataclass(frozen=True)
class Running:
    """A timer on one of the satellites' lists that has not finished."""

    timer_id: str
    list_id: str
    satellite: SatellitePlace
    name: str | None
    seconds: float
    #: None while it is paused.
    finishes: Instant | None = None

    def label(self) -> str:
        """What tells it from others: its name, else how long it was started for."""
        return self.name or formatting.duration(round(self.seconds * 1000))


@dataclass(frozen=True)
class Asked:
    """The rooms that a request says a timer is to ring in."""

    rooms: tuple[RoomFact, ...] = ()
    #: Whether each was named, and not only its floor or the whole house.
    named: bool = True
    everywhere: bool = False
    #: A floor on which nothing could ring.
    nowhere: str | None = None


@dataclass(frozen=True)
class Rooms:
    """Where a timer rings beside its own satellite."""

    #: By area ID.
    rings: dict[str, RoomFact] = field(default_factory=dict[str, RoomFact])
    #: Those of them that nobody named, which are left out in their quiet time.
    spared: frozenset[str] = frozenset()

    def and_in(self, more: Rooms) -> Rooms:
        named = more.rings.keys() - more.spared
        return Rooms(self.rings | more.rings, (self.spared - named) | (more.spared - self.named))

    def without(self, area_ids: Iterable[str]) -> Rooms:
        gone = set(area_ids)
        return Rooms({a: r for a, r in self.rings.items() if a not in gone}, self.spared - gone)

    @property
    def named(self) -> frozenset[str]:
        return frozenset(self.rings.keys() - self.spared)


class TimersSkill(Module[TimersSettings]):
    settings_model = TimersSettings

    def __init__(self, host: ModuleHost, settings: TimersSettings) -> None:
        super().__init__(host, settings)
        self.ringing_now = Ringing(host, self._ringers)

    @classmethod
    def manifest(cls) -> Manifest:
        room = FactSpec(type="room", description="The room the timer is in")
        name = FactSpec(
            type="text",
            optional=True,
            example=TextFact(value="pasta"),
            description="Its name, when it was given one",
        )
        duration = FactSpec(type="duration", description="How long it runs")
        rooms = ListFact(items=("Study", "Hall"))
        rings = {
            "rings": FactSpec(
                type="list",
                optional=True,
                example=rooms,
                description="The other rooms it rings in; missing when there are none",
            ),
            "everywhere": FactSpec(
                type="count",
                optional=True,
                description="There when it rings in every other room that can; how many",
            ),
            "silent": FactSpec(
                type="list",
                optional=True,
                example=rooms,
                description="Rooms it was to ring in, and will not: nothing there can now, or it "
                "is their quiet time",
            ),
        }
        where = dict.fromkeys(("ring", "also", "floor", "storey", "nowhere"), "string?")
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
                        **where,
                    },
                    outcomes=(
                        "core.timer.started",
                        "core.timer.started_ringing",
                        "core.timer.no_timer_list",
                        "core.timer.failed",
                        "core.ask.room",
                        "core.room.unknown",
                    ),
                    description="Start a timer, in another room too, and ring it in others",
                ),
                ToolSpec(
                    id="core.timers.ring",
                    arguments={
                        "name": "string?",
                        "it": "string?",
                        "change": "string?",
                        "timer": "string?",
                        **where,
                    },
                    outcomes=(
                        "core.timer.ringing_changed",
                        "core.timer.rings_here",
                        "core.timer.not_found",
                        "core.timer.which",
                        "core.room.unknown",
                    ),
                    description="Ring a running timer in other rooms too, or no longer",
                ),
                ToolSpec(
                    id="core.timers.silence",
                    arguments={"name": "string?"},
                    outcomes=("core.timer.silenced",),
                    description="Stop a timer that rings in several rooms",
                    silences=True,
                ),
            ),
            outcomes=(
                OutcomeSpec(
                    key="core.timer.started",
                    description="A timer was started in a room the request named",
                    facts={
                        "duration": duration,
                        "name": name,
                        "room": room,
                    },
                ),
                OutcomeSpec(
                    key="core.timer.started_ringing",
                    description="A timer was started that rings in other rooms too",
                    facts={"duration": duration, "name": name, "room": room, **rings},
                ),
                OutcomeSpec(
                    key="core.timer.ringing_changed",
                    description="Where a running timer rings was changed; without `rings` it "
                    "rings only where it is",
                    facts={"name": name, **rings},
                ),
                OutcomeSpec(
                    key="core.timer.rings_here",
                    description="A running timer was to ring where it was asked for, and does",
                    facts={"name": name},
                ),
                OutcomeSpec(
                    key="core.timer.which",
                    description="Several timers fit: asks which",
                    facts={
                        "timers": FactSpec(
                            type="list",
                            example=ListFact(items=("pasta", "ten minutes")),
                            description="Their names, or how long they were started for",
                        )
                    },
                ),
                OutcomeSpec(
                    key="core.timer.not_found",
                    description="No such timer is running",
                    facts={"name": name},
                ),
                OutcomeSpec(
                    key="core.timer.finished",
                    description="Said in each other room a timer rings in",
                    facts={
                        "duration": duration,
                        "name": name,
                        "room": FactSpec(
                            type="room", optional=True, description="The room the timer is in"
                        ),
                    },
                ),
                OutcomeSpec(
                    key="core.timer.silenced", description="A timer was stopped in every room"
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
                domains=("timer_list", "assist_satellite", "switch"),
                actions=(
                    "timer_list.create_timer",
                    "assist_satellite.announce",
                    "switch.turn_on",
                    "switch.turn_off",
                ),
                commands=(
                    "assist_satellite/get_configuration",
                    "timer_list/item/list",
                    "timer_list/item/subscribe",
                    "subscribe_entities",
                    "config/entity_registry/list_for_display",
                    "config/entity_registry/get",
                    "get_states",
                ),
            ),
        )

    async def stop(self) -> None:
        await self.ringing_now.stop()

    def health(self) -> Health:
        if not self.host.home_assistant.connected:
            return Health.down("Home Assistant unreachable")
        return Health.ok()

    async def run(
        self, tool_id: str, arguments: Mapping[str, object], context: RequestContext
    ) -> Outcome:
        try:
            if tool_id == "core.timers.silence":
                silenced = self.ringing_now.silence(_text(arguments, "name"))
                return Outcome(key="core.timer.silenced" if silenced else DECLINED)
            if tool_id == "core.timers.ring":
                return await self._change(arguments, context)
            return await self._start_timer(tool_id, arguments, context)
        except HomeAssistantUnavailable:
            return Outcome(key="core.ha.unavailable", severity="error")

    async def _start_timer(
        self, tool_id: str, arguments: Mapping[str, object], context: RequestContext
    ) -> Outcome:
        total = seconds(arguments)
        if tool_id != "core.timers.start" or not 0 < total <= MAX_S:
            return Outcome(key=DECLINED)
        asked = self._asked(arguments, context)
        if asked is None:
            return Outcome(key="core.room.unknown", severity="warning")
        room = arguments.get("room")
        if isinstance(room, str) and room:
            return await self._start(room, total, arguments.get("name"), asked)
        own = self._own(context)
        timer_list = await self._timer_list(own.entity_id) if own else None
        if own is None or timer_list is None:
            return Outcome(key="core.ask.room", continue_conversation=True)
        if not arguments.keys() & {"ring", "floor", "storey"}:
            return Outcome(key=DECLINED)
        return await self._create(own, timer_list, total, arguments.get("name"), asked)

    def _own(self, context: RequestContext) -> SatellitePlace | None:
        """The satellite the request came from."""
        return next(
            (
                s
                for s in self.host.places.satellites()
                if s.entity_id == context.satellite_id
                or (context.device_id is not None and s.device_id == context.device_id)
            ),
            None,
        )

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

    async def _start(self, area_id: str, total: int, name: object, asked: Asked) -> Outcome:
        room = self._room(area_id)
        if room is None:
            return Outcome(key="core.room.unknown", severity="warning")
        for satellite in self._candidates(area_id):
            timer_list = await self._timer_list(satellite.entity_id)
            if timer_list is not None:
                return await self._create(satellite, timer_list, total, name, asked)
        return Outcome(key="core.timer.no_timer_list", severity="warning", facts={"room": room})

    async def _create(
        self, holder: SatellitePlace, timer_list: str, total: int, name: object, asked: Asked
    ) -> Outcome:
        """Start the timer on a satellite's list, and note where else to ring it."""
        elsewhere = any(r.area_id != holder.area_id for r in asked.rooms)
        # A satellite without a room is said by its own name.
        room = self._room(holder.area_id) or RoomFact(area_id="", name=holder.name)
        given = name.strip() if isinstance(name, str) else ""
        data: dict[str, object] = {"duration": clock(total)}
        if given:
            data["name"] = given
        try:
            answer = await self.host.home_assistant.command(
                "call_service",
                domain="timer_list",
                service="create_timer",
                service_data=data,
                target={"entity_id": timer_list},
                return_response=elsewhere,
            )
        except HomeAssistantError as err:
            self.host.logger.warning("a timer could not be started: %s", err)
            return Outcome(key="core.timer.failed", severity="error", facts={"room": room})
        facts: dict[str, Fact] = {
            "duration": DurationFact.of(TimeDelta(seconds=total)),
            "room": room,
        }
        if given:
            facts["name"] = TextFact(value=given)
        if not elsewhere and asked.nowhere is None:
            return Outcome(key="core.timer.started", facts=facts)
        rooms, silent = await self._able(asked, holder)
        timer_id = as_dict(as_dict(as_dict(answer).get("response")).get(timer_list)).get("timer_id")
        if rooms.rings and not isinstance(timer_id, str):
            self.host.logger.warning("Home Assistant did not say which timer it started")
            rooms, silent = Rooms(), [*(r.name for r in rooms.rings.values()), *silent]
        elif rooms.rings:
            self.ringing_now.watch(
                Watch(
                    timer_id=str(timer_id),
                    list_id=timer_list,
                    holder=holder,
                    name=given or None,
                    seconds=total,
                    room=self._room(holder.area_id),
                    rings=rooms.rings,
                    spared=rooms.spared,
                )
            )
        until = Instant.now().add(seconds=total)
        facts |= self._where(rooms, silent, until, everywhere=asked.everywhere)
        return Outcome(key="core.timer.started_ringing", facts=facts)

    # Ringing in other rooms.

    def _room(self, area_id: str | None) -> RoomFact | None:
        area = next((a for a in self.host.places.areas() if a.id == area_id), None)
        return RoomFact(area_id=area.id, name=area.name) if area else None

    async def _announcing(self) -> set[str]:
        """The satellites, by device ID, that can say something now."""
        rows = as_rows(await self.host.home_assistant.command("get_states"))
        states = {str(r.get("entity_id")): r for r in rows}
        able: set[str] = set()
        for satellite in self.host.places.satellites():
            row = states.get(satellite.entity_id, {})
            features = as_dict(row.get("attributes")).get("supported_features")
            if row.get("state") not in {None, "unavailable"} and (
                not isinstance(features, int) or features & ANNOUNCE
            ):
                able.add(satellite.device_id)
        return able

    async def _ringers(self, area_ids: Iterable[str]) -> list[SatellitePlace]:
        """The satellite of each room that rings for it: the one that would hold its timers, of
        those that can announce. Rooms without one are left out."""
        able: set[str] | None = None
        try:
            able = await self._announcing()
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            self.host.logger.warning("cannot tell which satellites can announce: %s", err)
        rooms = [
            [s for s in self._candidates(a) if able is None or s.device_id in able]
            for a in area_ids
        ]
        return [satellites[0] for satellites in rooms if satellites]

    def _asked(self, arguments: Mapping[str, object], context: RequestContext) -> Asked | None:
        """Where a request says to ring; None for a room or a floor that the home does not have."""
        if _text(arguments, "nowhere") is not None:
            return None
        places = self.host.places
        having = {s.area_id for s in places.satellites()}
        ring, floor_id = _text(arguments, "ring"), _text(arguments, "floor")
        if ring == EVERYWHERE:
            rooms = tuple(_fact(a) for a in places.areas() if a.id in having)
            return Asked(rooms, named=False, everywhere=True)
        storey = (_text(arguments, "storey") or "").casefold()
        if floor_id or storey:
            floor = next(
                (
                    f
                    for f in places.floors()
                    if f.id == floor_id or storey in {n.casefold() for n in (f.name, *f.aliases)}
                ),
                None,
            )
            if floor is None:
                return None
            on_it = [a for a in places.areas() if a.floor_id == floor.id and a.id in having]
            nowhere = None if on_it else floor.name
            return Asked(tuple(_fact(a) for a in on_it), named=False, nowhere=nowhere)
        own = self._own(context)
        here = own.area_id if own is not None else None
        ids = [here if r == HERE else r for r in (ring, _text(arguments, "also"))]
        named = (self._room(i) for i in dict.fromkeys(ids))
        return Asked(tuple(r for r in named if r is not None))

    async def _able(self, asked: Asked, holder: SatellitePlace) -> tuple[Rooms, list[str]]:
        """Of the rooms asked for, those that can ring, never the timer's own; and the names of
        the others."""
        able = await self._announcing()
        speaking = {s.area_id for s in self.host.places.satellites() if s.device_id in able}
        wanted = [r for r in asked.rooms if r.area_id != holder.area_id]
        rings = {r.area_id: r for r in wanted if r.area_id in speaking}
        silent = [r.name for r in wanted if r.area_id not in speaking]
        if asked.nowhere is not None:
            silent.append(asked.nowhere)
        return Rooms(rings, frozenset() if asked.named else frozenset(rings)), silent

    def _where(
        self, rooms: Rooms, silent: Sequence[str], at: Instant | None, *, everywhere: bool
    ) -> dict[str, Fact]:
        """The rooms a timer will ring in and those it will not, as far as is known when it
        finishes `at` a moment."""
        quiet = {a for a in rooms.spared if self.host.places.quiet_until(a, at) is not None}
        heard = tuple(r.name for a, r in rooms.rings.items() if a not in quiet)
        left_out = (*silent, *(rooms.rings[a].name for a in rooms.rings if a in quiet))
        facts: dict[str, Fact] = {}
        if heard:
            facts["rings"] = ListFact(items=heard)
            if everywhere:
                facts["everywhere"] = CountFact(value=len(heard))
        if left_out:
            facts["silent"] = ListFact(items=left_out)
        return facts

    async def _running(self) -> list[Running]:
        """Every timer that runs or is paused, on any satellite's list."""

        async def of(satellite: SatellitePlace) -> list[Running]:
            list_id = await self._timer_list(satellite.entity_id)
            if list_id is None:
                return []
            try:
                answer = await self.host.home_assistant.command(
                    "timer_list/item/list", entity_id=list_id
                )
            except HomeAssistantError as err:
                self.host.logger.info("a timer list cannot be read: %s", err)
                return []
            return [
                Running(
                    timer_id=str(row.get("timer_id")),
                    list_id=list_id,
                    satellite=satellite,
                    name=_text(row, "name"),
                    seconds=float(length) if isinstance(length, int | float) else 0.0,
                    finishes=instant(row.get("finishes_at")),
                )
                for row in as_rows(as_dict(answer).get("timers"))
                if row.get("status") in {"active", "paused"}
                for length in (row.get("created_duration"),)
            ]

        found = await asyncio.gather(*(of(s) for s in self.host.places.satellites()))
        return [timer for timers in found for timer in timers]

    async def _change(self, arguments: Mapping[str, object], context: RequestContext) -> Outcome:
        """Add rooms to a running timer, or take them away."""
        asked = self._asked(arguments, context)
        if asked is None:
            return Outcome(key="core.room.unknown", severity="warning")
        name, chosen = _text(arguments, "name"), _text(arguments, "timer")
        running = await self._running()
        own = self._own(context)
        if chosen is not None:
            fitting = [t for t in running if t.timer_id == chosen]
        elif name is not None:
            fitting = self._called(name, running)
        else:
            fitting = [t for t in running if t.satellite == own] or running
        if not fitting and arguments.get("it"):  # "tell me when it's done": the washing, perhaps
            return Outcome(key=DECLINED)
        if not fitting:
            facts: dict[str, Fact] = {"name": TextFact(value=name)} if name else {}
            return Outcome(key="core.timer.not_found", severity="warning", facts=facts)
        if len(fitting) > 1:
            return self._which(fitting)
        change = _text(arguments, "change")
        if change is None and arguments.get("ring") == HERE and _JUST_HERE.match(context.text):
            change = "only"
        return await self._ring_in(fitting[0], asked, change, own)

    def _called(self, name: str, timers: Sequence[Running]) -> list[Running]:
        """The timers somebody may mean by a name: those that have it, else those of that length
        ("the ten minute timer"), else those in that room ("the kitchen timer")."""
        said = name.casefold()
        ways: tuple[Callable[[Running], Iterable[str]], ...] = (
            lambda t: [t.name or ""],
            lambda t: lengths(t.seconds),
            self._in,
        )
        for way in ways:
            found = [t for t in timers if said in {w.casefold() for w in way(t)}]
            if found:
                return found
        return []

    def _in(self, timer: Running) -> list[str]:
        """What the room a timer is in is called."""
        area_id = timer.satellite.area_id
        area = next((a for a in self.host.places.areas() if a.id == area_id), None)
        return [] if area is None else [area.name, *area.aliases]

    def _which(self, timers: Sequence[Running]) -> Outcome:
        """Ask which timer is meant, by its name, its length or its room."""
        said: dict[str, list[str]] = {}
        for timer in timers:
            labels = [timer.name] if timer.name else lengths(timer.seconds)
            ways = [*labels, *(f"{label} timer" for label in labels)]
            ways += [w for room in self._in(timer) for w in (room, f"{room} timer")]
            for way in dict.fromkeys(ways):
                said.setdefault(way, []).append(timer.timer_id)
        choices = {way: ids[0] for way, ids in said.items() if len(ids) == 1}
        listed = ListFact(items=tuple(t.label() for t in timers))
        return Outcome(
            key="core.timer.which",
            facts={"timers": listed},
            ask=Ask(argument="timer", choices=dict(list(choices.items())[:50]))
            if len(choices) > 1
            else None,
        )

    async def _ring_in(
        self, timer: Running, asked: Asked, change: str | None, own: SatellitePlace | None
    ) -> Outcome:
        holder = timer.satellite
        watch = self.ringing_now.watches.get(timer.timer_id)
        rooms = Rooms(dict(watch.rings), watch.spared) if watch else Rooms()
        silent: list[str] = []
        facts: dict[str, Fact] = {"name": TextFact(value=timer.name)} if timer.name else {}
        if change == "remove":
            gone = {r.area_id for r in asked.rooms}
            anywhere = asked.everywhere or not (gone or asked.nowhere)
            rooms = rooms.without(rooms.rings if anywhere else gone)
        elif change == "only":  # where it was said, which its own satellite is or is not
            rooms, silent = await self._able(asked, holder)
        else:
            more, silent = await self._able(asked, holder)
            rooms = rooms.and_in(more)
            if own == holder and not (more.rings or silent):  # it does so by itself
                return Outcome(key="core.timer.rings_here", facts=facts)
        if not rooms.rings:
            self.ringing_now.forget(timer.timer_id)
        else:
            self.ringing_now.watch(
                Watch(
                    timer_id=timer.timer_id,
                    list_id=timer.list_id,
                    holder=holder,
                    name=timer.name,
                    seconds=timer.seconds,
                    room=self._room(holder.area_id),
                    rings=rooms.rings,
                    spared=rooms.spared,
                )
            )
        facts |= self._where(
            rooms, silent, timer.finishes, everywhere=asked.everywhere and change is None
        )
        return Outcome(key="core.timer.ringing_changed", facts=facts)

    async def ringing(self) -> dict[str, Rings]:
        """What each satellite can do for a timer kept elsewhere, for the panel."""
        able = await self._announcing()
        satellites = self.host.places.satellites()
        switches = await self.ringing_now.switches(satellites)
        found: dict[str, Rings] = {}
        for s in satellites:
            if s.device_id not in able:
                found[s.device_id] = "no"
            else:
                found[s.device_id] = "rings" if s.device_id in switches else "speaks"
        return found


def lengths(seconds: float) -> list[str]:
    """The ways a timer is called by its length: "five minutes", "five minute", "5 minute"."""
    words = [formatting.duration(round(seconds * 1000))]
    for unit, size in (("hour", 3600), ("minute", 60), ("second", 1)):
        if seconds >= size and seconds % size == 0:
            words.append(f"{seconds / size:.0f} {unit}s")
            break
    return list(dict.fromkeys(w for word in words for w in (word, word.removesuffix("s"))))


def _text(values: Mapping[str, object], name: str) -> str | None:
    value = values.get(name)
    return value.strip() or None if isinstance(value, str) else None


def _fact(area: AreaRef) -> RoomFact:
    return RoomFact(area_id=area.id, name=area.name)
