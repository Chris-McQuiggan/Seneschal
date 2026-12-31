"""`core.skill.timers`: the timers of the home's satellites, asked for as people ask for them
(docs/modules/skill-timers.md). They live in Home Assistant's timer lists; Seneschal stores none
(design 10.1, ADR-008).

- `sentences/` understands the ways to say it. Home Assistant's own agent does it, told in words
  that it has (`words`), for the timer that is meant (`lists`, `changing`).
- A timer for a room that is named goes on the timer list of one of that room's satellites, the one
  the administrator chose for the room or else the first by name, through
  `timer_list.create_timer`: Home Assistant's own voice timers cannot.
- With rooms to ring in, this starts the timer so even on the requesting satellite's own list, since
  it needs the timer's ID, and `ringing` rings it there when it finishes.
- A request from no satellite with a timer list, such as a text from the Home Assistant app, is
  asked which room.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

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
    HaAccess,
    Health,
    HomeAssistantError,
    HomeAssistantUnavailable,
    ListFact,
    Manifest,
    Module,
    ModuleHost,
    Outcome,
    RequestContext,
    Rings,
    RoomFact,
    SatellitePlace,
    TextFact,
)
from seneschal.modules.skill_timers.changing import STARTED, Again, Changing, done, seconds, text
from seneschal.modules.skill_timers.lists import Timer, TimerLists, clock
from seneschal.modules.skill_timers.outcomes import OUTCOMES, TOOLS
from seneschal.modules.skill_timers.ringing import Ringing, Watch, as_dict, as_rows
from seneschal.modules.skill_timers.words import MOST, words_for

#: The longest timer this starts: as many hours as Home Assistant's sentences take.
MAX_S = MOST * 3600
#: The `ring` argument for every room, and for the room it was said in.
EVERYWHERE = "*"
HERE = "here"
RINGING_CHANGED = "core.timer.ringing_changed"
#: "Just ring it here", whose "just" the sentences do not see, as politeness is left out of them.
_JUST_HERE = re.compile(r".*\bjust\b(?!.*\b(?:too|also|as well)\b)", re.IGNORECASE)
#: Home Assistant's `AssistSatelliteEntityFeature.ANNOUNCE`.
ANNOUNCE = 1


class TimersSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Per room (area ID), the satellite (device ID) whose timer list holds timers started there
    #: by name. A room not named uses its first satellite with a timer list, by name.
    room_timer_satellite: dict[str, str] = Field(default_factory=dict[str, str])
    snooze: int = Field(
        default=9,
        ge=1,
        le=120,
        title="Snooze for (minutes)",
        description='After how long a timer or an alarm rings again when somebody says "snooze".',
    )


@dataclass(frozen=True)
class Asked:
    """The rooms that a request says a timer is to ring in."""

    rooms: tuple[RoomFact, ...] = ()
    #: Those of them, by area ID, that nobody named, but only their floor or the whole house.
    spared: frozenset[str] = frozenset()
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
        self._lists = TimerLists(host)
        self._changing = Changing(
            host, self._lists, self._start_like, self.ringing_now.hush, settings.snooze * 60
        )

    @classmethod
    def manifest(cls) -> Manifest:
        return Manifest(
            id="core.skill.timers",
            version="0.1.0",
            api=MODULE_API_VERSION,
            kinds=("skill",),
            tools=TOOLS,
            outcomes=OUTCOMES,
            ha=HaAccess(
                domains=("timer_list", "assist_satellite", "switch"),
                actions=(
                    "timer_list.create_timer",
                    "timer_list.cancel_timer",
                    "timer_list.pause_timer",
                    "timer_list.unpause_timer",
                    "timer_list.add_time",
                    "timer_list.subtract_time",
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
            match tool_id:
                case "core.timers.silence":
                    silenced = self.ringing_now.silence(text(arguments, "name"))
                    return Outcome(key="core.timer.silenced" if silenced else DECLINED)
                case "core.timers.start":
                    return await self._start(arguments, context)
                case "core.timers.ring":
                    return await self._ring(arguments, context)
                case _:
                    return await self._changing.run(tool_id, arguments, context)
        except HomeAssistantUnavailable:
            return Outcome(key="core.ha.unavailable", severity="error")

    # Starting one.

    async def _start(self, arguments: Mapping[str, object], context: RequestContext) -> Outcome:
        if (said := text(arguments, "length")) is not None:  # the answer to "for how long?"
            words = words_for(context.language)
            heard = words.heard(said) if words is not None else None
            if heard is None:
                return Outcome(key=DECLINED)
            arguments = {**heard, **arguments}
        total, name = seconds(arguments), text(arguments, "name")
        if not total:
            return await self._ask_how_long(arguments, name, context)
        if not 0 < total <= MAX_S:
            return Outcome(key=DECLINED)
        asked = self._asked(arguments, context)
        if asked is None:
            return Outcome(key="core.room.unknown", severity="warning")
        if (room := text(arguments, "room")) is not None:
            return await self._start_in(room, total, name, asked, context)
        own = self._lists.here(context).satellite
        timer_list = await self._lists.of(own) if own else None
        if own is None or timer_list is None:
            return Outcome(key="core.ask.room", continue_conversation=True)
        if arguments.keys() & {"ring", "floor", "storey"}:
            return await self._create(own, timer_list, total, name, asked, context=context)
        return await self._have_started(own, total, name, context)

    async def _ask_how_long(
        self, arguments: Mapping[str, object], name: str | None, context: RequestContext
    ) -> Outcome:
        """Ask how long a timer is to run. "Start the timer" is for one that is paused, if any."""
        if text(arguments, "the") is not None:
            which = {n: a for n, a in arguments.items() if n in {"name", "room"}}
            request = await self._changing.request(which, context)
            paused = self._changing.meant(request, "paused") if request is not None else []
            if paused and all(t.status == "paused" for t in paused):
                return await self._changing.run("core.timers.resume", which, context)
        facts: dict[str, Fact] = {} if name is None else {"name": TextFact(value=name)}
        ask = Ask(argument="length", words=True)
        return Outcome(key="core.timer.how_long", facts=facts, ask=ask)

    async def _have_started(
        self, own: SatellitePlace, total: int, name: str | None, context: RequestContext
    ) -> Outcome:
        """Have Home Assistant start a timer on the satellite that the request came from."""
        words = words_for(context.language)
        if words is None:  # it may know the language, and hears what was said
            return Outcome(key=DECLINED)
        outcome = await self.host.delegate(words.start(total, name), context)
        if not done(outcome):
            if not outcome.key.startswith("core.ha.error."):
                return outcome
            facts: dict[str, Fact] = {"room": self._place(own)}
            return Outcome(key="core.timer.failed", severity="error", facts=facts)
        self._changing.started(context)
        facts = {"duration": DurationFact.of(TimeDelta(seconds=total))}
        if name is not None:
            facts["name"] = TextFact(value=name)
        return Outcome(key=STARTED, facts=facts)

    def _start_like(self, timer: Timer) -> Again:
        """What starts a timer like one there is: on its list, by its name, to ring where that
        does. That is noted now, and the timer may be gone when it is used."""
        watch = self.ringing_now.where(timer.timer_id)

        async def start(total: int, context: RequestContext) -> Outcome:
            own = self._lists.here(context).satellite
            if watch is None and own is not None and own == timer.satellite:
                return await self._have_started(own, total, timer.name, context)
            asked = Asked(tuple(watch.rings.values()), watch.spared) if watch else Asked()
            return await self._create(
                timer.satellite, timer.list_id, total, timer.name, asked, context=context
            )

        return start

    def _candidates(self, area_id: str) -> list[SatellitePlace]:
        """The room's satellites, the administrator's choice first."""
        chosen = self.settings.room_timer_satellite.get(area_id)
        found = [s for s in self.host.places.satellites() if s.area_id == area_id]
        return sorted(found, key=lambda s: s.device_id != chosen)

    async def _start_in(
        self, area_id: str, total: int, name: str | None, asked: Asked, context: RequestContext
    ) -> Outcome:
        room = self._room(area_id)
        if room is None:
            return Outcome(key="core.room.unknown", severity="warning")
        for satellite in self._candidates(area_id):
            timer_list = await self._lists.of(satellite)
            if timer_list is not None:
                return await self._create(
                    satellite, timer_list, total, name, asked, context=context
                )
        return Outcome(key="core.timer.no_timer_list", severity="warning", facts={"room": room})

    async def _create(
        self,
        holder: SatellitePlace,
        timer_list: str,
        total: int,
        name: str | None,
        asked: Asked,
        *,
        context: RequestContext,
    ) -> Outcome:
        """Start the timer on a satellite's list, and note where else to ring it."""
        room = self._place(holder)
        data: dict[str, object] = {"duration": clock(total)}
        if name is not None:
            data["name"] = name
        try:
            answer = await self.host.home_assistant.command(
                "call_service",
                domain="timer_list",
                service="create_timer",
                service_data=data,
                target={"entity_id": timer_list},
                return_response=True,
            )
        except HomeAssistantError as err:
            self.host.logger.warning("a timer could not be started: %s", err)
            return Outcome(key="core.timer.failed", severity="error", facts={"room": room})
        given = as_dict(as_dict(as_dict(answer).get("response")).get(timer_list)).get("timer_id")
        timer_id = given if isinstance(given, str) else None
        self._changing.started(context, timer_id)
        facts: dict[str, Fact] = {
            "duration": DurationFact.of(TimeDelta(seconds=total)),
            "room": room,
        }
        if name is not None:
            facts["name"] = TextFact(value=name)
        elsewhere = any(r.area_id != holder.area_id for r in asked.rooms)
        if not elsewhere and asked.nowhere is None:
            return Outcome(key="core.timer.started", facts=facts)
        rooms, silent = await self._able(asked, holder)
        if rooms.rings and timer_id is None:
            self.host.logger.warning("Home Assistant did not say which timer it started")
            rooms, silent = Rooms(), [*(r.name for r in rooms.rings.values()), *silent]
        elif rooms.rings and timer_id is not None:
            self.ringing_now.watch(
                Watch(
                    timer_id=timer_id,
                    list_id=timer_list,
                    holder=holder,
                    name=name,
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
        area = self._lists.area(area_id)
        return RoomFact(area_id=area.id, name=area.name) if area else None

    def _place(self, satellite: SatellitePlace) -> RoomFact:
        """The room a satellite is in; one without a room is said by its own name."""
        return self._room(satellite.area_id) or RoomFact(area_id="", name=satellite.name)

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
        if text(arguments, "nowhere") is not None:
            return None
        places = self.host.places
        having = {s.area_id for s in places.satellites()}
        ring, floor_id = text(arguments, "ring"), text(arguments, "floor")
        if ring == EVERYWHERE:
            rooms = tuple(_fact(a) for a in places.areas() if a.id in having)
            return Asked(rooms, frozenset(r.area_id for r in rooms), everywhere=True)
        storey = (text(arguments, "storey") or "").casefold()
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
            rooms = tuple(_fact(a) for a in on_it)
            return Asked(rooms, frozenset(a.id for a in on_it), nowhere=nowhere)
        own = self._lists.here(context).satellite
        here = own.area_id if own is not None else None
        ids = [here if r == HERE else r for r in (ring, text(arguments, "also"))]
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
        return Rooms(rings, asked.spared & rings.keys()), silent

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

    async def _ring(self, arguments: Mapping[str, object], context: RequestContext) -> Outcome:
        """Add rooms to a running timer, or take them away."""
        asked = self._asked(arguments, context)
        if asked is None:
            return Outcome(key="core.room.unknown", severity="warning")
        request = await self._changing.request(arguments, context)
        if request is None:
            return Outcome(key=DECLINED)
        fitting = self._changing.meant(request)
        if not fitting:  # "tell me when it's done" is for the washing, perhaps
            it = request.text("it") is not None
            return Outcome(key=DECLINED) if it else self._changing.none(request)
        if len(fitting) > 1 and not request.for_all:
            return self._changing.which(request, fitting)
        change = text(arguments, "change")
        if change is None and arguments.get("ring") == HERE and _JUST_HERE.match(context.text):
            change = "only"
        own = request.here.satellite
        outcomes = [await self._ring_in(timer, asked, change, own) for timer in fitting]
        if len(outcomes) == 1:
            return outcomes[0]
        # Said once for all of them, by what became of one that changed.
        came = next((o for o in outcomes if o.key == RINGING_CHANGED), outcomes[0])
        facts = {name: fact for name, fact in came.facts.items() if name != "name"}
        return came.model_copy(update={"facts": facts})

    async def _ring_in(
        self, timer: Timer, asked: Asked, change: str | None, own: SatellitePlace | None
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
                    seconds=timer.length,
                    room=self._room(holder.area_id),
                    rings=rooms.rings,
                    spared=rooms.spared,
                )
            )
        facts |= self._where(
            rooms, silent, timer.finishes, everywhere=asked.everywhere and change is None
        )
        return Outcome(key=RINGING_CHANGED, facts=facts)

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


def _fact(area: AreaRef) -> RoomFact:
    return RoomFact(area_id=area.id, name=area.name)
