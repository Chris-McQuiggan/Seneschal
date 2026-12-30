"""Ringing a timer in rooms other than its own (docs/modules/skill-timers.md).

Home Assistant keeps the timers. This keeps, in memory and by timer ID, only the rooms to ring in,
follows the timer lists that hold such timers, and rings when one finishes: each room's satellite
says which timer it is, then rings as for a timer of its own, through its "Timer ringing" switch.
One without the switch repeats the words instead. When any of the switches goes off, someone has
dealt with the timer, and it is silenced everywhere.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import cast

from whenever import Instant, OffsetDateTime, TimeDelta

from seneschal.api import (
    DurationFact,
    Fact,
    HomeAssistantError,
    HomeAssistantUnavailable,
    ModuleHost,
    Outcome,
    RoomFact,
    SatellitePlace,
    TextFact,
)

#: What satellites' software names the switch, whatever it is renamed to in Home Assistant.
SWITCH = "timer ringing"
#: How long after a timer finished it still rings, such as when Home Assistant was away.
LATE_S = 60.0
#: How often a followed list is read again, should an event have been missed.
CHECK_S = 60.0
#: A satellite that cannot ring repeats its words this far apart; three times in all when no
#: satellite tells whether the timer was dealt with.
REPEAT_S = 30.0
TIMES = 3
#: How long a switch that was turned on is waited for before its satellite repeats the words.
SWITCH_WAIT_S = 5.0
#: The longest a timer rings, should a satellite never stop.
LONGEST_S = 900.0
#: How long ago a satellite may have stopped ringing for a request to be about that: hearing its
#: wake word ends it, before the request is even said.
HEARD_S = 20.0
#: How many of the timers that rang in other rooms are remembered, to start one again like it.
KEPT = 10

_FAILED = (HomeAssistantError, HomeAssistantUnavailable)


def as_dict(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


def as_rows(value: object) -> list[dict[str, object]]:
    return [as_dict(v) for v in cast("list[object]", value)] if isinstance(value, list) else []


def instant(value: object) -> Instant | None:
    if not isinstance(value, str):
        return None
    try:
        return OffsetDateTime.parse_iso(value).to_instant()
    except ValueError:
        return None


@dataclass
class Watch:
    """A running timer to ring in other rooms."""

    timer_id: str
    list_id: str
    holder: SatellitePlace
    name: str | None
    seconds: float
    room: RoomFact | None
    #: The rooms to ring in, by area ID.
    rings: dict[str, RoomFact]
    #: Those of them that nobody named, which it does not ring in during their quiet time.
    spared: frozenset[str] = frozenset()
    finishes: Instant | None = None


@dataclass
class _Session:
    """A timer that rings now."""

    name: str | None = None
    states: dict[str, str] = field(default_factory=dict[str, str])
    #: The switches turned on here, whose state may not have been heard of yet.
    turned: set[str] = field(default_factory=set[str])
    ended: asyncio.Event = field(default_factory=asyncio.Event)

    def on(self) -> bool:
        return "on" in self.states.values()

    def event(self, event: dict[str, object]) -> None:
        """An event of `subscribe_entities` about the switches."""
        now: dict[str, str] = {
            e: str(as_dict(s).get("s")) for e, s in as_dict(event.get("a")).items()
        }
        for e, diff in as_dict(event.get("c")).items():
            state = as_dict(as_dict(diff).get("+")).get("s")
            if isinstance(state, str):
                now[e] = state
        for e, state in now.items():
            # One that becomes unavailable may still be ringing.
            if self.states.get(e) == "on" and state == "off":
                self.ended.set()
            self.states[e] = state


class Ringing:
    def __init__(
        self, host: ModuleHost, choose: Callable[[Iterable[str]], Awaitable[list[SatellitePlace]]]
    ) -> None:
        self._host = host
        #: The satellite to ring in each of some rooms, given by area ID.
        self._choose = choose
        self.watches: dict[str, Watch] = {}
        #: Those that have rung, the last ones.
        self._rung: dict[str, Watch] = {}
        self._lists: dict[str, asyncio.Task[None]] = {}
        self._changed: dict[str, asyncio.Event] = {}
        self._sessions: dict[int, _Session] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    # Watching.

    def watch(self, watch: Watch) -> None:
        self.watches[watch.timer_id] = watch
        self._wake(watch.list_id)
        if watch.list_id not in self._lists:
            task = asyncio.create_task(self._follow(watch.list_id))
            self._lists[watch.list_id] = task
            task.add_done_callback(lambda _t: self._lists.pop(watch.list_id, None))

    def where(self, timer_id: str) -> Watch | None:
        """Where else a timer rings, or rang."""
        return self.watches.get(timer_id) or self._rung.get(timer_id)

    def forget(self, timer_id: str) -> None:
        watch = self.watches.pop(timer_id, None)
        if watch is not None:
            self._wake(watch.list_id)

    def _wake(self, list_id: str) -> None:
        self._changed.setdefault(list_id, asyncio.Event()).set()

    def _watched(self, list_id: str) -> list[Watch]:
        return [w for w in self.watches.values() if w.list_id == list_id]

    async def _follow(self, list_id: str) -> None:
        """Follow a list while it has a timer to watch, reading it again now and then and when
        one is due."""
        stop: Callable[[], None] | None = None
        changed = self._changed.setdefault(list_id, asyncio.Event())
        ha = self._host.home_assistant
        try:
            while watches := self._watched(list_id):
                changed.clear()
                try:
                    if stop is None:
                        stop = await ha.follow(
                            lambda event: self._event(list_id, event),
                            "timer_list/item/subscribe",
                            entity_id=list_id,
                        )
                    listed = as_dict(await ha.command("timer_list/item/list", entity_id=list_id))
                    self._snapshot(list_id, as_rows(listed.get("timers")))
                except _FAILED as err:
                    self._host.logger.info("a timer list cannot be read now: %s", err)
                    if stop is not None and isinstance(err, HomeAssistantError):
                        stop()  # the list is gone, and may come back as another
                        stop = None
                due = [
                    (w.finishes - Instant.now()).total("seconds") + 1
                    for w in watches
                    if w.finishes is not None
                ]
                wait = max(1.0, min([CHECK_S, *due]))
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(changed.wait(), wait)
        finally:
            if stop is not None:
                stop()

    def _event(self, list_id: str, event: dict[str, object]) -> None:
        if event.get("type") == "timers":
            self._snapshot(list_id, as_rows(event.get("timers")))
        elif event.get("type") == "change":
            row = as_dict(event.get("timer"))
            if event.get("event_type") == "removed":
                self.forget(str(row.get("timer_id")))
            else:
                self._timer(row)

    def _snapshot(self, list_id: str, rows: list[dict[str, object]]) -> None:
        listed = {str(r.get("timer_id")) for r in rows}
        for row in rows:
            self._timer(row)
        for watch in self._watched(list_id):
            if watch.timer_id not in listed:
                self.forget(watch.timer_id)

    def _timer(self, row: Mapping[str, object]) -> None:
        watch = self.watches.get(str(row.get("timer_id")))
        if watch is None:
            return
        status = row.get("status")
        if status == "cancelled":
            self.forget(watch.timer_id)
        elif status == "finished":
            self.forget(watch.timer_id)
            self._rung[watch.timer_id] = watch
            for old in list(self._rung)[:-KEPT]:
                del self._rung[old]
            ended = instant(row.get("ended_at"))
            if ended is None or (Instant.now() - ended).total("seconds") < LATE_S:
                task = asyncio.create_task(self._ring(watch))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
        else:
            before, watch.finishes = watch.finishes, instant(row.get("finishes_at"))
            if watch.finishes != before:
                self._wake(watch.list_id)

    # Ringing.

    @property
    def now(self) -> bool:
        return bool(self._sessions)

    def silence(self, name: str | None = None) -> bool:
        """Stop every timer ringing through here, or those of a name; False when none is."""
        said = name.casefold() if name is not None else None
        ringing = [
            s for s in self._sessions.values() if said is None or (s.name or "").casefold() == said
        ]
        for session in ringing:
            session.ended.set()
        return bool(ringing)

    async def _ring(self, watch: Watch) -> None:
        session = _Session(watch.name)
        self._sessions[id(session)] = session
        stop: Callable[[], None] | None = None
        rooms: asyncio.Future[list[None]] | None = None
        ended = asyncio.create_task(session.ended.wait())
        try:
            quiet = {a for a in watch.spared if self._host.places.quiet_until(a) is not None}
            chosen = await self._choose([a for a in watch.rings if a not in quiet])
            switches = await self.switches([watch.holder, *chosen])
            if switches:
                try:
                    stop = await self._host.home_assistant.follow(
                        session.event, "subscribe_entities", entity_ids=sorted(switches.values())
                    )
                except _FAILED as err:
                    self._host.logger.warning("satellites' ringing cannot be followed: %s", err)
            outcome = Outcome(key="core.timer.finished", facts=_facts(watch))
            rooms = asyncio.gather(
                *(self._room(session, s, switches.get(s.device_id), outcome) for s in chosen)
            )
            await asyncio.wait(
                {rooms, ended}, timeout=LONGEST_S, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            del self._sessions[id(session)]
            ended.cancel()
            if rooms is not None:
                rooms.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await rooms
            if stop is not None:
                stop()
            ringing = {e for e, state in session.states.items() if state == "on"}
            unheard = {e for e in session.turned if e not in session.states}
            for switch in sorted(ringing | unheard):
                await self._turn(switch, "off")

    async def _room(
        self, session: _Session, satellite: SatellitePlace, switch: str | None, outcome: Outcome
    ) -> None:
        """Say which timer it is, then ring until someone stops it; or say it again."""
        await self._host.announcements.say(satellite.entity_id, outcome)
        if switch is not None:
            session.turned.add(switch)
        if switch is not None and await self._turn(switch, "on"):
            for _ in range(20):
                if session.states.get(switch) == "on":
                    await session.ended.wait()
                    return
                await asyncio.sleep(SWITCH_WAIT_S / 20)
        said = 1
        while not session.ended.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(session.ended.wait(), REPEAT_S)
                return
            if not session.on() and said >= TIMES:
                return
            await self._host.announcements.say(satellite.entity_id, outcome)
            said += 1

    async def _turn(self, switch: str, state: str) -> bool:
        try:
            await self._host.home_assistant.command(
                "call_service",
                domain="switch",
                service=f"turn_{state}",
                target={"entity_id": switch},
            )
        except _FAILED as err:
            self._host.logger.warning("%s could not be turned %s: %s", switch, state, err)
            return False
        return True

    async def hush(self, satellite: SatellitePlace) -> bool:
        """Stop a satellite that rings for a timer of its own. Whether it did, or had until just
        now; False for one that does not tell."""
        switch = (await self.switches([satellite])).get(satellite.device_id)
        if switch is None:
            return False
        try:
            rows = as_rows(await self._host.home_assistant.command("get_states"))
        except HomeAssistantError as err:
            self._host.logger.warning("cannot tell whether a satellite rings: %s", err)
            return False
        state = next((r for r in rows if r.get("entity_id") == switch), None)
        if state is None:
            return False
        if state.get("state") == "on":
            return await self._turn(switch, "off")
        changed = instant(state.get("last_changed"))
        return changed is not None and (Instant.now() - changed).total("seconds") < HEARD_S

    async def switches(self, satellites: Iterable[SatellitePlace]) -> dict[str, str]:
        """The satellites' ringing switches, by device ID; those without one are left out."""
        devices = {s.device_id for s in satellites}
        ha = self._host.home_assistant
        found: dict[str, str] = {}
        try:
            listed = as_dict(await ha.command("config/entity_registry/list_for_display"))
            for row in as_rows(listed.get("entities")):
                entity, device = str(row.get("ei")), str(row.get("di"))
                if device not in devices or not entity.startswith("switch."):
                    continue
                entry = as_dict(await ha.command("config/entity_registry/get", entity_id=entity))
                if str(entry.get("original_name")).casefold() == SWITCH:
                    found[device] = entity
        except _FAILED as err:
            self._host.logger.warning("satellites' ringing switches cannot be found: %s", err)
        return found

    async def stop(self) -> None:
        self.watches.clear()
        tasks = [*self._lists.values(), *self._tasks]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def _facts(watch: Watch) -> dict[str, Fact]:
    facts: dict[str, Fact] = {"duration": DurationFact.of(TimeDelta(seconds=watch.seconds))}
    if watch.name:
        facts["name"] = TextFact(value=watch.name)
    if watch.room is not None:
        facts["room"] = watch.room
    return facts
