"""Doing what is in the calendar at its time: an alarm becomes a timer of the satellite just before,
a reminder is said, and a request for later is carried out (ADR-034 points 3, 4 and 7 to 9)."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Callable, Coroutine, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol, cast

from whenever import Instant, OffsetDateTime

from seneschal.api import (
    Carried,
    HomeAssistantError,
    HomeAssistantUnavailable,
    ModuleHost,
    Outcome,
    SatellitePlace,
    TextFact,
    formatting,
)
from seneschal.api.outcome import Fact
from seneschal.modules.skill_reminders.entries import ALARM, Entry, Kind

#: How long before its time an alarm is started as a timer, and how often it is looked at then.
AHEAD_S = 60.0
LOOK_S = 10.0
#: How late something that was missed is still rung or said.
ALARM_LATE_S = 15 * 60.0
REMINDER_LATE_S = 60 * 60.0
#: From when on something is late, and is said with the time that it was for.
LATE_S = 90.0
#: The longest wait until the calendar's entries are looked through again.
STEP_S = 300.0
#: How long somebody can answer a reminder after it was said.
ANSWER_S = 600.0
#: How long a reminder that nobody answered is kept for the displays, and that one was answered.
KEEP_S = 24 * 60 * 60.0

type Key = tuple[str | None, str | None, int]


class Entries(Protocol):
    """What the rounds need of the calendar."""

    zone: str
    entries: tuple[Entry, ...] | None
    changed: asyncio.Event

    @property
    def here(self) -> bool: ...


@dataclass
class Started:
    """An alarm that is a timer now, in one room."""

    list_id: str
    timer_id: str | None


@dataclass
class Said:
    """A reminder that was said, and whether somebody answered it."""

    entry: Entry
    at: Instant
    #: The satellites, by device ID, that said it.
    where: tuple[str, ...] = ()
    #: When it is to be said once more; None for never.
    again: Instant | None = None
    #: The rooms, or satellites without one, where it is said, unless none there could; and the
    #: rooms where it was a quiet time that it keeps to.
    aloud: set[str] = field(default_factory=set[str])
    quiet: frozenset[str] = frozenset()


@dataclass
class Rounds:
    host: ModuleHost
    book: Entries
    #: After how many seconds a reminder is said once more; 0 for never.
    say_again_s: float = 120.0
    now: Callable[[], Instant] = Instant.now
    #: Up to when everything has been done. Kept over a restart.
    done: Instant | None = None
    said: dict[Key, Said] = field(default_factory=dict[Key, Said])
    #: When each of the last day was answered, by the entry's ID.
    answered: dict[str, Instant] = field(default_factory=dict[str, Instant])
    #: Whom to tell when something is due, or was answered.
    on_change: Callable[[], None] = lambda: None
    #: The alarm that could not ring last, for the Overview page.
    problem: str = ""
    _started: dict[Key, dict[str, Started]] = field(default_factory=dict[Key, dict[str, Started]])
    _tasks: set[asyncio.Task[None]] = field(default_factory=set[asyncio.Task[None]])

    async def go(self) -> None:
        """Do everything at its time, until cancelled."""
        try:
            while True:
                self.book.changed.clear()
                wait = await self.step()
                try:
                    async with asyncio.timeout(wait):
                        await self.book.changed.wait()
                except TimeoutError:
                    pass
        finally:
            for task in list(self._tasks):
                task.cancel()

    async def step(self) -> float:
        """Do what is due; how long until there is more to do."""
        now = self.now()
        if self.done is None:
            self.done = _instant(await self.host.note()) or now
            self.done = min(self.done, now)
        if not self.book.here:
            return LOOK_S
        entries = [e for e in self.book.entries or () if not e.all_day]
        waits = [STEP_S]
        for entry in entries:
            at = entry.at.to_instant()
            if entry.kind is Kind.ALARM and self.done < at and _until(at, now) <= AHEAD_S:
                await self._ring(entry, now)
        await self._forget({entry.key for entry in entries}, now)
        due = [e for e in entries if self.done < e.at.to_instant() <= now]
        if due:  # noted first: what is said twice is worse than what stops with Seneschal
            await self._note(now)
        for entry in due:
            if entry.kind is Kind.REMINDER:
                self._due(entry, now)
            elif entry.kind is Kind.LATER:
                self._spawn(self._carry_out(entry, now))
        for said in list(self.said.values()):
            if said.again is not None and said.again <= now:
                said.again = None
                self._have_said(said, repeated=True)
        self.done = now
        waits += [LOOK_S for _ in self._started]
        for entry in entries:
            at = entry.at.to_instant()
            if at > now:
                early = AHEAD_S if entry.kind is Kind.ALARM else 0.0
                waits.append(
                    _until(at, now) - early if _until(at, now) > early else _until(at, now)
                )
        waits += [_until(s.again, now) for s in self.said.values() if s.again is not None]
        return max(0.05, min(waits))

    async def _note(self, now: Instant) -> None:
        await self.host.keep_note(now.format_iso())

    async def _forget(self, there: set[Key], now: Instant) -> None:
        """Leave what is over, or is not in the calendar any more. An alarm that was taken out in
        its last minute is a timer by now; it stays here until that is cancelled."""
        self.said = {
            key: said
            for key, said in self.said.items()
            if said.again is not None or _until(now, said.at) < KEEP_S
        }
        self.answered = {i: at for i, at in self.answered.items() if _until(now, at) < KEEP_S}
        for key in list(self._started):
            if Instant.from_timestamp(key[2]) < now or (
                key not in there and await self._end(self._started[key])
            ):
                del self._started[key]

    # Alarms.

    async def _end(self, started: dict[str, Started]) -> bool:
        """Cancel the timers of an alarm that was taken out of the calendar in its last minute.
        False when Home Assistant cannot be asked now."""
        for room, timer in list(started.items()):
            try:
                if timer.timer_id is not None:
                    await self.host.home_assistant.command(
                        "call_service",
                        domain="timer_list",
                        service="cancel_timer",
                        service_data={"timer_id": timer.timer_id},
                        target={"entity_id": timer.list_id},
                    )
            except HomeAssistantUnavailable:
                return False
            except HomeAssistantError as err:  # it is not there any more
                self.host.logger.info("an alarm's timer was not cancelled: %s", err)
            del started[room]
        return True

    async def _ring(self, entry: Entry, now: Instant) -> None:
        """Have an alarm on the timer lists of its rooms, to end at its time."""
        at = entry.at.to_instant()
        late = _until(now, at)
        if late > ALARM_LATE_S:
            return
        started = self._started.setdefault(entry.key, {})
        reached = False
        for room, satellites in self._rooms(entry).items():
            for satellite in satellites:
                try:
                    if await self._ring_on(satellite, room, entry, started, now):
                        reached = True
                        break
                except (HomeAssistantError, HomeAssistantUnavailable) as err:
                    self.host.logger.warning("an alarm cannot be set: %s", type(err).__name__)
        if reached:
            self.problem = ""
        else:
            when = formatting.instant(_ms(at), self.book.zone, now, "time")
            self.problem = f"the alarm for {when} has no satellite that can ring"

    async def _ring_on(
        self,
        satellite: SatellitePlace,
        room: str,
        entry: Entry,
        started: dict[str, Started],
        now: Instant,
    ) -> bool:
        have = started.get(room)
        list_id = have.list_id if have else await self._list_of(satellite)
        if list_id is None:
            return False
        at = entry.at.to_instant()
        name = f"{entry.text} {ALARM}".strip()
        listed = await self._listed(list_id)
        for row in listed:
            same = row.get("timer_id") == have.timer_id if have else self._is(row, name, at)
            if same:  # also when somebody cancelled it: that was the alarm
                started[room] = Started(list_id, _str(row.get("timer_id")))
                return True
        left = max(1, math.ceil(_until(at, now)))
        if _until(now, at) > LATE_S:
            when = formatting.instant(_ms(at), self.book.zone, now, "time")
            name = f"{name} for {when}"
        answer = await self.host.home_assistant.command(
            "call_service",
            domain="timer_list",
            service="create_timer",
            service_data={"duration": _clock(left), "name": name},
            target={"entity_id": list_id},
            return_response=True,
        )
        given = as_row(as_row(as_row(answer).get("response")).get(list_id))
        started[room] = Started(list_id, _str(given.get("timer_id")))
        return True

    @staticmethod
    def _is(row: Mapping[str, object], name: str, at: Instant) -> bool:
        """Whether a timer is this alarm, started before Seneschal was started again."""
        ends = _instant(row.get("finishes_at")) or _instant(row.get("ended_at"))
        same = str(row.get("name") or "").casefold() == name.casefold()
        return same and ends is not None and abs(_until(ends, at)) <= 5

    async def _list_of(self, satellite: SatellitePlace) -> str | None:
        config = await self.host.home_assistant.command(
            "assist_satellite/get_configuration", entity_id=satellite.entity_id
        )
        return _str(as_row(config).get("timer_list_entity_id"))

    async def _listed(self, list_id: str) -> list[Mapping[str, object]]:
        answer = await self.host.home_assistant.command("timer_list/item/list", entity_id=list_id)
        rows = as_row(answer).get("timers")
        return [as_row(row) for row in cast("list[object]", rows)] if isinstance(rows, list) else []

    def _rooms(self, entry: Entry) -> dict[str, list[SatellitePlace]]:
        """The satellites of each room that an entry is for. One for the whole home leaves out the
        rooms where it is quiet; one for a place that is no room is for nowhere."""
        places = self.host.places
        found: dict[str, list[SatellitePlace]] = {}
        for satellite in places.satellites():
            room = satellite.area_id
            if entry.rooms:
                wanted = room in entry.rooms
            else:
                quiet = places.quiet_until(room, self.now()) is not None
                wanted = not entry.unknown and (entry.kind is Kind.ALARM or not quiet)
            if wanted:
                found.setdefault(room or satellite.device_id, []).append(satellite)
        return found

    # Reminders.

    def _due(self, entry: Entry, now: Instant) -> None:
        """Say a reminder, unless it is hours late. The displays show it in any case."""
        said = self.said[entry.key] = Said(entry, now)
        if not entry.rooms:
            places = self.host.places
            said.quiet = frozenset(
                area.id for area in places.areas() if places.quiet_until(area.id, now) is not None
            )
        if _until(now, entry.at.to_instant()) <= REMINDER_LATE_S:
            said.again = now.add(seconds=self.say_again_s) if self.say_again_s else None
            said.aloud = set(self._rooms(entry))
            self._have_said(said)
        self.on_change()

    def _have_said(self, said: Said, *, repeated: bool = False) -> None:
        entry = said.entry
        key = "core.reminders.due"
        facts: dict[str, Fact] = {"what": TextFact(value=entry.text)}
        if entry.person:
            facts["person"] = TextFact(value=entry.person)
        if not repeated and _until(self.now(), entry.at.to_instant()) > LATE_S:
            key = "core.reminders.late"
            when = _ms(entry.at.to_instant())
            said_at = formatting.instant(when, self.book.zone, self.now(), "time")
            facts["when"] = TextFact(value=said_at)
        for room, satellites in self._rooms(entry).items():
            self._spawn(self._announce(said, room, satellites, Outcome(key=key, facts=facts)))

    async def _announce(
        self, said: Said, room: str, satellites: Sequence[SatellitePlace], outcome: Outcome
    ) -> None:
        for satellite in satellites:
            answer = await self.host.announcements.say(satellite.entity_id, outcome)
            if answer.result == "said":
                said.where = (*said.where, satellite.device_id)
                said.at = self.now()
                return
        if room in said.aloud and not any(s.device_id in said.where for s in satellites):
            said.aloud.discard(room)  # a display makes itself heard instead
            self.on_change()

    # Requests for later.

    async def _carry_out(self, entry: Entry, now: Instant) -> None:
        """Do what a request asks for, as if it had been said in each of its rooms, or in none when
        it is for the whole home. Only what did not work is said, and the answer to a question."""
        rooms, late = self._rooms(entry), _until(now, entry.at.to_instant())
        if late > LATE_S:
            self.host.logger.info("a request for later was missed")
            if late <= REMINDER_LATE_S:
                await self._tell(rooms.values(), self._not_done(entry, ".late"))
            return
        if entry.unknown and not entry.rooms:
            self.host.logger.warning("a request for later is for a place that is no room")
            return
        await asyncio.gather(
            *(self._do(entry, room, rooms.get(room, [])) for room in entry.rooms)
            if entry.rooms
            else (self._do(entry, None, [], rooms.values()),)
        )

    async def _do(
        self,
        entry: Entry,
        room: str | None,
        satellites: Sequence[SatellitePlace],
        everywhere: Iterable[Sequence[SatellitePlace]] = (),
    ) -> None:
        place = satellites[0] if satellites else None
        try:
            done = await self.host.requests.carry_out(
                entry.text, entry.character or "", place, room
            )
        except Exception:
            self.host.logger.exception("a request for later failed")
            done = (Carried(outcome=Outcome(key="core.error.internal", severity="error")),)
        where = [satellites] if satellites else [*everywhere]
        failed = [one.outcome for one in done if not _worked(one.outcome)]
        for one in done:
            if one.reads and _worked(one.outcome):
                await self._tell(where, one.outcome.model_copy(update={"ends": True}))
        if failed:
            keys = ", ".join(outcome.key for outcome in failed)
            self.host.logger.warning("a request for later was not done: %s", keys)
            await self._tell(where, self._not_done(entry))

    def _not_done(self, entry: Entry, how: str = "") -> Outcome:
        at = entry.at.to_instant()
        when = formatting.instant(_ms(at), self.book.zone, self.now(), "time")
        text = entry.text[:1].lower() + entry.text[1:]
        facts: dict[str, Fact] = {"what": TextFact(value=text), "when": TextFact(value=when)}
        return Outcome(key=f"core.later.not_done{how}", severity="warning", facts=facts)

    async def _tell(self, rooms: Iterable[Sequence[SatellitePlace]], outcome: Outcome) -> None:
        """Say something in each of some rooms, on the first satellite there that can."""

        async def tell(satellites: Sequence[SatellitePlace]) -> None:
            for satellite in satellites:
                answer = await self.host.announcements.say(satellite.entity_id, outcome)
                if answer.result == "said":
                    return

        await asyncio.gather(*map(tell, rooms))

    def said_at(self, device_id: str | None) -> Said | None:
        """The reminder that was last said there and that nobody answered, if any."""
        now = self.now()
        heard = [
            said
            for said in self.said.values()
            if device_id in said.where and _until(now, said.at) < ANSWER_S
        ]
        return max(heard, key=lambda said: said.at, default=None)

    def answer(self, device_id: str | None) -> Said | None:
        """Somebody answers that reminder."""
        last = self.said_at(device_id)
        if last is not None:
            self.settle_one(last.entry.id)
        return last

    def settle_one(self, id_: str) -> Entry | None:
        """Somebody answers the reminder with an ID, which may be from before a restart."""
        said = next((s for s in self.said.values() if s.entry.id == id_), None)
        if said is not None:
            del self.said[said.entry.key]
        self.answered[id_] = self.now()
        self.on_change()
        return said.entry if said is not None else None

    def nobody_answered(self, said: Said) -> bool:
        return _until(self.now(), said.at) >= ANSWER_S

    def _spawn(self, work: Coroutine[object, object, None]) -> None:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def settle(self) -> None:
        """Wait for what is being said or cancelled."""
        while self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)


def _worked(outcome: Outcome) -> bool:
    """Whether something was done or answered: a question back is neither, as nobody hears it."""
    asks = outcome.ask is not None or outcome.continue_conversation
    return outcome.severity == "info" and not outcome.yields and not asks


def upcoming(entries: Iterable[Entry], now: Instant) -> list[Entry]:
    return [entry for entry in entries if entry.at.to_instant() > now]


def _until(later: Instant, earlier: Instant) -> float:
    return (later - earlier).total("seconds")


def _ms(at: Instant) -> int:
    return at.timestamp(unit="millisecond")


def _clock(seconds: int) -> str:
    return f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}"


def _instant(value: object) -> Instant | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return OffsetDateTime.parse_iso(value).to_instant()
    except ValueError:
        return None


def _str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def as_row(value: object) -> Mapping[str, object]:
    return cast("Mapping[str, object]", value) if isinstance(value, dict) else {}
