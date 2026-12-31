"""The timers on the satellites' lists in Home Assistant, and which of them somebody means
(docs/modules/skill-timers.md)."""

from __future__ import annotations

import asyncio
import difflib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, cast

from whenever import Instant

from seneschal.api import (
    AreaRef,
    HomeAssistantError,
    ModuleHost,
    RequestContext,
    SatellitePlace,
    TimerItem,
    formatting,
)
from seneschal.modules.skill_timers.ringing import as_dict, as_rows, instant

#: How alike a word that was heard and one of a timer's name are when they are taken for the
#: same: "lasagna" and "lasagne".
ALIKE = 0.8

type Status = Literal["active", "paused", "finished"]
#: A cancelled one is as if it had never been.
STATUSES: Mapping[str, Status] = {"active": "active", "paused": "paused", "finished": "finished"}
#: How near a timer is to whoever asks: on their satellite, in the room, on the floor, elsewhere.
type Nearness = Literal[0, 1, 2, 3]


@dataclass(frozen=True)
class Timer:
    """A timer on a satellite's list. Lengths are in seconds."""

    timer_id: str
    list_id: str
    satellite: SatellitePlace
    name: str | None
    #: How long it was started for, whatever was added since.
    length: float
    left: float
    status: Status
    #: The area that Home Assistant has it in. An administrator may have given the satellite
    #: another room here, which its own agent does not know.
    area_id: str | None = None
    created: Instant = Instant.MIN
    #: None while it is paused.
    finishes: Instant | None = None
    ended: Instant | None = None

    @property
    def running(self) -> bool:
        """Whether it has not finished; it may be paused."""
        return self.status != "finished"


@dataclass(frozen=True)
class Here:
    """Where a request comes from, for telling which timers are near."""

    satellite: SatellitePlace | None
    #: The area that Home Assistant has the satellite in.
    area_id: str | None
    #: The floor of each area that has one, by ID.
    floors: Mapping[str, str]

    def nearness(self, timer: Timer) -> Nearness:
        own, its = self.satellite, timer.satellite
        if own is None:
            return 3
        if its.device_id == own.device_id:
            return 0
        if own.area_id is None or its.area_id is None:
            return 3
        if its.area_id == own.area_id:
            return 1
        floor = self.floors.get(own.area_id)
        return 2 if floor is not None and self.floors.get(its.area_id) == floor else 3

    def nearest(self, timers: Iterable[Timer]) -> list[Timer]:
        """Those of the timers that are nearest."""
        timers = list(timers)
        least = min((self.nearness(t) for t in timers), default=3)
        return [t for t in timers if self.nearness(t) == least]


class TimerLists:
    """The satellites' timer lists in Home Assistant, read when they are asked about."""

    def __init__(self, host: ModuleHost) -> None:
        self._host = host

    def here(self, context: RequestContext) -> Here:
        places = self._host.places
        own = next(
            (
                s
                for s in places.satellites()
                if s.entity_id == context.satellite_id
                or (context.device_id is not None and s.device_id == context.device_id)
            ),
            None,
        )
        area_id = None if own is None else places.room_of(own.entity_id)
        floors = {a.id: a.floor_id for a in places.areas() if a.floor_id is not None}
        return Here(own, area_id, floors)

    async def of(self, satellite: SatellitePlace) -> str | None:
        """The entity ID of a satellite's timer list; None when it has none."""
        try:
            config = await self._host.home_assistant.command(
                "assist_satellite/get_configuration", entity_id=satellite.entity_id
            )
        except HomeAssistantError as err:
            self._host.logger.info("no configuration for a satellite: %s", err)
            return None
        if not isinstance(config, dict):
            return None
        found = cast("dict[str, object]", config).get("timer_list_entity_id")
        return found if isinstance(found, str) and found else None

    async def read(self) -> list[Timer]:
        """Every timer on any satellite's list that was not cancelled, those that finished not
        long ago as well."""

        async def on(satellite: SatellitePlace) -> list[Timer]:
            list_id = await self.of(satellite)
            if list_id is None:
                return []
            try:
                answer = await self._host.home_assistant.command(
                    "timer_list/item/list", entity_id=list_id
                )
            except HomeAssistantError as err:
                self._host.logger.info("a timer list cannot be read: %s", err)
                return []
            rows = as_rows(as_dict(answer).get("timers"))
            area_id = self._host.places.room_of(list_id)
            found = (_timer(row, list_id, area_id, satellite) for row in rows)
            return [timer for timer in found if timer is not None]

        found = await asyncio.gather(*(on(s) for s in self._host.places.satellites()))
        return [timer for timers in found for timer in timers]

    # Which of them is meant.

    def called(self, name: str, timers: Sequence[Timer], *, only: bool = False) -> list[Timer]:
        """The timers somebody may mean by a name: those that have it, else those of that length
        ("the ten minute timer"), else those in that room ("the kitchen timer"), else those with
        a name that has its words in it or is in it, or words much like them. Of what may be no
        timer at all, `only` a timer's own name is one: "is the pasta ready?"."""
        said = name.casefold()
        ways: tuple[Callable[[Timer], Iterable[str]], ...] = (
            lambda t: [t.name or ""],
            lambda t: lengths(t.length),
            self.rooms,
        )
        for way in ways[:1] if only else ways:
            if found := [t for t in timers if said in {w.casefold() for w in way(t)}]:
                return found
        named = [(t, (t.name or "").casefold()) for t in timers if t.name]
        for same in (_same, _alike):
            if found := [t for t, its in named if _within(said, its, same)]:
                return found
            if found := [t for t, its in named if _within(its, said, same)]:
                return found
        return []

    def rooms(self, timer: Timer) -> list[str]:
        """What the room a timer is in is called."""
        area = self.area(timer.satellite.area_id)
        return [] if area is None else [area.name, *area.aliases]

    def area(self, area_id: str | None) -> AreaRef | None:
        return next((a for a in self._host.places.areas() if a.id == area_id), None)

    def item(self, timer: Timer, here: Here) -> TimerItem:
        """A timer as a fact, with its room when that is not where it is asked about."""
        area = self.area(timer.satellite.area_id)
        elsewhere = here.nearness(timer) > 1
        return TimerItem(
            name=timer.name,
            length_ms=round(timer.length * 1000),
            left_ms=about(timer.left) * 1000,
            paused=timer.status == "paused",
            room=(area.name if area else timer.satellite.name) if elsewhere else None,
        )


def _timer(
    row: Mapping[str, object], list_id: str, area_id: str | None, satellite: SatellitePlace
) -> Timer | None:
    """A timer from a row of Home Assistant's `timer_list/item/list`."""
    status = STATUSES.get(str(row.get("status")))
    if status is None:
        return None
    name, length, left = row.get("name"), row.get("created_duration"), row.get("remaining")
    finishes = instant(row.get("finishes_at"))
    if not isinstance(left, int | float):
        left = (finishes - Instant.now()).total("seconds") if finishes is not None else 0.0
    return Timer(
        timer_id=str(row.get("timer_id")),
        list_id=list_id,
        satellite=satellite,
        name=(name.strip() or None) if isinstance(name, str) else None,
        length=float(length) if isinstance(length, int | float) else 0.0,
        left=max(0.0, float(left)),
        status=status,
        area_id=area_id,
        created=instant(row.get("created_at")) or Instant.MIN,
        finishes=finishes,
        ended=instant(row.get("ended_at")),
    )


def _within(part: str, whole: str, same: Callable[[str, str], bool]) -> bool:
    """Whether the words of one name are all in another."""
    return all(any(same(p, w) for w in whole.split()) for p in part.split())


def _same(one: str, other: str) -> bool:
    """Whether two words are the same, be it one or several of a thing: "egg" and "eggs"."""
    return other in {one, f"{one}s"} or one == f"{other}s"


def _alike(one: str, other: str) -> bool:
    return difflib.SequenceMatcher(None, one, other).ratio() >= ALIKE


def clock(total: int) -> str:
    """A length as Home Assistant's `HH:MM:SS`."""
    return f"{total // 3600:02d}:{total % 3600 // 60:02d}:{total % 60:02d}"


def about(seconds: float) -> int:
    """What is left as people say it: to the minute above ten minutes, to the half minute above
    two, and to five seconds above ten."""
    for above, step in ((600, 60), (120, 30), (10, 5)):
        if seconds > above:
            return round(seconds / step) * step
    return max(1, round(seconds))


def lengths(seconds: float) -> list[str]:
    """The ways a timer is called by its length: "five minutes", "five minute", "5 minute"."""
    words = [formatting.duration(round(seconds * 1000))]
    for unit, size in (("hour", 3600), ("minute", 60), ("second", 1)):
        if seconds >= size and seconds % size == 0:
            words.append(f"{seconds / size:.0f} {unit}s")
            break
    return list(dict.fromkeys(w for word in words for w in (word, word.removesuffix("s"))))
