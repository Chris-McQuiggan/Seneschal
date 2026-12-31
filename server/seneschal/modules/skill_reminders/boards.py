"""Alarms and reminders on display clients: which reminder is due where each one is, what is coming,
and what somebody answers or changes there (docs/modules/skill-reminders.md, On a display)."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from typing import Final, Literal, cast

from whenever import Instant, PlainDateTime, ZonedDateTime

from seneschal.api import (
    MAX_COMING,
    ComingReminder,
    Day,
    DisplayClient,
    DisplayRefused,
    DueReminder,
    Message,
    ModuleHost,
    Named,
    ReminderAdd,
    ReminderAnswer,
    ReminderCancel,
    ReminderChange,
    ReminderResult,
    ReminderRoom,
    RemindersComing,
    RemindersDue,
    RequestContext,
    area_of,
)
from seneschal.api.days import WEEKDAYS
from seneschal.api.names import words
from seneschal.modules.skill_reminders.book import FAILED, RETRY_S, Book
from seneschal.modules.skill_reminders.entries import (
    ALARM,
    Entry,
    Household,
    Kind,
    called,
    firsts,
)
from seneschal.modules.skill_reminders.rounds import Rounds, Said
from seneschal.modules.skill_reminders.settings import RemindersSettings
from seneschal.modules.skill_reminders.when import days_of, repeated, rule_for

#: How often clients that connect or move are looked for.
WATCH_S = 1.0
#: How far ahead what is coming is looked for.
AHEAD_DAYS: Final = 366
#: How long a client has to take what it is sent.
SEND_S = 5.0

type Why = Literal["gone", "past", "no_text", "no_room", "no_person", "away", "not_understood"]
_KINDS: Final[dict[Kind, Literal["alarm", "reminder", "request"]]] = {
    Kind.ALARM: "alarm",
    Kind.REMINDER: "reminder",
    Kind.LATER: "request",
}


class Cannot(Exception):
    """Why what a client asks for cannot be done."""

    def __init__(self, why: Why) -> None:
        super().__init__(why)
        self.why: Why = why


@dataclass
class _Told:
    """What a client that is connected was last sent."""

    client: DisplayClient
    coming: RemindersComing | None = None
    due: RemindersDue | None = None


class Boards:
    def __init__(
        self,
        host: ModuleHost,
        settings: RemindersSettings,
        book: Book,
        rounds: Rounds,
        household: Callable[[], Awaitable[Household]],
        *,
        now: Callable[[], Instant] = Instant.now,
    ) -> None:
        self._host = host
        self._settings = settings
        self._book = book
        self._rounds = rounds
        self._household = household
        self._now = now
        self._told: dict[str, _Told] = {}
        self._wake = asyncio.Event()
        #: What was coming when the calendar was last read, each time of what repeats, and which of
        #: the calendar's changes that was after. None while it cannot be read.
        self._read: tuple[Entry, ...] | None = None
        self._read_at = -1
        self._retry: Instant | None = None
        self._stops: list[Callable[[], None]] = []
        self._work: asyncio.Task[None] | None = None
        book.on_change = rounds.on_change = self._wake.set

    def start(self) -> None:
        answer = self._host.displays.answer
        self._stops = [
            answer("reminders.answer", ReminderAnswer, self._answer),
            answer("reminders.add", ReminderAdd, self._add),
            answer("reminders.change", ReminderChange, self._change),
            answer("reminders.cancel", ReminderCancel, self._cancel),
        ]
        self._work = asyncio.create_task(self._go())

    async def stop(self) -> None:
        """Stop, and tell the clients that what they show is out of date."""
        for stop in self._stops:
            stop()
        if self._work is not None:
            self._work.cancel()
            await asyncio.gather(self._work, return_exceptions=True)
        for told in self._told.values():
            if told.coming is not None and told.coming.state == "ok":
                await self._send(told.client, "reminders.coming", RemindersComing(state="away"))
        self._told = {}

    # Who shows them.

    def _showing(self) -> list[DisplayClient]:
        """The clients that can show them and may."""
        return [
            client
            for client in self._host.displays.clients()
            if "reminders" in client.capabilities
            and client.instance not in self._settings.not_shown_on
        ]

    def reach(self, kind: Kind, rooms: Sequence[str]) -> bool:
        """Whether something can ring, or say or show a reminder, in each of some rooms, or anywhere
        at home when none is given. A request can be carried out where nothing can speak."""
        if kind is Kind.LATER:
            return True
        places = self._host.places
        having = {satellite.area_id for satellite in places.satellites()}
        if kind is Kind.REMINDER:
            having |= {area_of(client, places) for client in self._showing()}
        return having.issuperset(rooms) if rooms else bool(having)

    # Telling them.

    async def _go(self) -> None:
        while True:
            self._wake.clear()
            try:
                await self.look()
            except Exception:
                self._host.logger.exception("telling the displays of reminders failed")
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(WATCH_S):
                    await self._wake.wait()

    async def look(self) -> None:
        """Tell each client what is different for it, and one that has just connected everything."""
        clients = {
            client.instance: client
            for client in self._host.displays.clients()
            if client.connected and "reminders" in client.capabilities
        }
        for instance, told in list(self._told.items()):
            if clients.get(instance) is not told.client:
                del self._told[instance]
        if not clients:
            return
        allowed = {client.instance for client in self._showing()}
        coming = await self._coming() if allowed else None
        work: list[Awaitable[None]] = []
        for instance, client in clients.items():
            told = self._told.setdefault(instance, _Told(client))
            if instance not in allowed or coming is None:
                mine, due = RemindersComing(state="not_allowed"), None
            else:
                changeable = instance not in self._settings.not_changed_on
                mine = coming.model_copy(update={"changeable": changeable})
                due = None if coming.state == "not_set_up" else self._due(client)
            work.append(self._tell(told, mine, due))
        await asyncio.gather(*work)

    async def _tell(self, told: _Told, coming: RemindersComing, due: RemindersDue | None) -> None:
        if coming != told.coming:
            told.coming = coming
            await self._send(told.client, "reminders.coming", coming)
        if due is not None and due != told.due:
            told.due = due
            await self._send(told.client, "reminders.due", due)

    async def _send(self, client: DisplayClient, method: str, message: Message) -> None:
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(SEND_S):
                await client.notify(method, message)

    # What is due.

    def _due(self, client: DisplayClient) -> RemindersDue:
        area = area_of(client, self._host.places)
        mine = [said for said in self._rounds.said.values() if _is_for(said.entry, area)]
        return RemindersDue(
            reminders=tuple(
                self._reminder(said, client, area)
                for said in sorted(mine, key=lambda said: said.entry.at)
            ),
            answered=tuple(self._rounds.answered),
        )

    def _reminder(self, said: Said, client: DisplayClient, area: str | None) -> DueReminder:
        entry = said.entry
        return DueReminder(
            id=entry.id,
            text=_written(entry),
            at=_iso(entry.at),
            person=entry.person,
            rooms=self._named(entry),
            aloud=bool(said.aloud & {area, client.satellite_device_id}),
            quiet=area in said.quiet,
            missed=self._rounds.nobody_answered(said),
        )

    def _named(self, entry: Entry) -> tuple[Named, ...]:
        names = {area.id: area.name for area in self._host.places.areas()}
        return tuple(Named(id=room, name=names.get(room, room)) for room in entry.rooms)

    # What is coming.

    async def _coming(self) -> RemindersComing:
        if self._settings.calendar is None:
            return RemindersComing(state="not_set_up")
        entries = await self._entries()
        if entries is None:
            return RemindersComing(state="away")
        return RemindersComing(
            state="ok",
            zone=self._book.zone,
            reminders=tuple(self._one(entry) for entry in firsts(entries)[:MAX_COMING]),
            rooms=self._rooms(),
        )

    async def _entries(self) -> list[Entry] | None:
        """Every one that is still to come; None while the calendar cannot be read."""
        now = self._now()
        if not self._book.here:
            self._read = None
            return None
        # What changes while it is read is read again.
        revision = self._book.revision
        due = self._retry is None or self._retry <= now
        if (self._read is None and due) or (self._read is not None and revision != self._read_at):
            try:
                self._read = await self._look_ahead()
                self._read_at, self._retry = revision, None
            except FAILED as err:
                self._host.logger.info("what is coming cannot be read: %s", type(err).__name__)
                self._read, self._retry = None, now.add(seconds=RETRY_S)
        if self._read is None:
            return None
        return [entry for entry in self._read if entry.at.to_instant() > now]

    async def _look_ahead(self) -> tuple[Entry, ...]:
        now = self._now().to_tz(self._book.zone)  # pyright: ignore[reportUnknownMemberType]
        found = await self._book.look(now, now.add(days=AHEAD_DAYS))
        return tuple(e for e in found if e.kind in _KINDS and not e.all_day)

    def _one(self, entry: Entry) -> ComingReminder:
        days = days_of(entry.rule, entry.at) if entry.rule else ()
        return ComingReminder(
            id=entry.id,
            kind=_KINDS[entry.kind],
            text=_written(entry),
            character=self._host.requests.characters().get(entry.character or ""),
            at=_iso(entry.at),
            person=entry.person,
            rooms=self._named(entry),
            repeats=entry.rule is not None,
            days=cast("tuple[Day, ...]", days),
        )

    def _rooms(self) -> tuple[ReminderRoom, ...]:
        return tuple(
            ReminderRoom(id=area.id, name=area.name, alarms=self.reach(Kind.ALARM, (area.id,)))
            for area in sorted(self._host.places.areas(), key=lambda area: area.name.casefold())
            if self.reach(Kind.REMINDER, (area.id,))
        )

    # What somebody does there.

    async def _asked(
        self, client: DisplayClient, work: Callable[[], Awaitable[None]]
    ) -> ReminderResult:
        """Do what a client asks for, if it may."""
        off = {*self._settings.not_shown_on, *self._settings.not_changed_on}
        if client.instance in off or "reminders" not in client.capabilities:
            raise DisplayRefused("the administrator has not let this display change reminders")
        if not self._book.here:
            return ReminderResult(done=False, reason="away")
        try:
            await work()
        except Cannot as err:
            return ReminderResult(done=False, reason=err.why)
        except FAILED as err:
            self._host.logger.warning("the calendar for alarms failed: %s", type(err).__name__)
            return ReminderResult(done=False, reason="away")
        return ReminderResult()

    async def _answer(self, client: DisplayClient, asked: ReminderAnswer) -> ReminderResult:
        async def work() -> None:
            if asked.later:
                known = [said.entry for said in self._rounds.said.values()]
                entry = _with(asked.id, [*known, *(self._book.entries or ())])
                at = self._here_now().add(minutes=asked.minutes or self._settings.snooze)
                again = replace(entry, at=at, uid=None, recurrence=None, rule=None)
                await self._book.add(again)
            self._rounds.settle_one(asked.id)

        return await self._asked(client, work)

    async def _add(self, client: DisplayClient, asked: ReminderAdd) -> ReminderResult:
        async def work() -> None:
            days = repeated(asked.days)
            entry = await self._checked(Kind(asked.kind), asked)
            await self._book.add(self._repeating(entry, days) if days else self._once(entry))

        return await self._asked(client, work)

    async def _change(self, client: DisplayClient, asked: ReminderChange) -> ReminderResult:
        async def work() -> None:
            old = await self._set_one(asked.id)
            new = await self._checked(old.kind, asked, old)
            if new.rooms == old.rooms:
                new = replace(new, unknown=old.unknown)
            if old.rule is not None and not asked.every:
                await self._book.change(old, self._once(new))
                return
            if asked.days is None and old.rule is not None:
                days = days_of(old.rule, old.at)
                if not days:
                    new = self._once(replace(new, rule=old.rule))
                    await self._book.change(old, new, every=True)
                    return
            else:
                days = repeated(asked.days or ())
            new = self._repeating(new, days) if days else self._once(new)
            moved = old.recurrence is not None and old.rule is None
            if (old.rule is not None and new.rule is None) or (moved and new.rule is not None):
                # Home Assistant would keep the rule, and gives none to one time that was moved.
                # Added first, so that nothing can be lost.
                await self._book.add(new)
                await self._book.remove(old, every=not moved)
                return
            await self._book.change(old, new, every=old.rule is not None)

        return await self._asked(client, work)

    async def _cancel(self, client: DisplayClient, asked: ReminderCancel) -> ReminderResult:
        async def work() -> None:
            entry = await self._set_one(asked.id)
            await self._book.remove(entry, every=asked.every and entry.rule is not None)

        return await self._asked(client, work)

    async def _set_one(self, id_: str) -> Entry:
        """One that is still to come, as the calendar has it now."""
        return _with(id_, await self._look_ahead())

    async def _checked(
        self, kind: Kind, asked: ReminderAdd | ReminderChange, old: Entry | None = None
    ) -> Entry:
        """What a client wants, checked as what somebody says is."""
        text, person = " ".join(asked.text.split()), None
        if kind is Kind.ALARM:
            if words(text)[-1:] == (ALARM,):
                text = text.rpartition(" ")[0]
        else:
            if not words(text):
                raise Cannot("no_text")
            if asked.person is not None and kind is Kind.REMINDER:
                people = (await self._household()).people
                person = next((name for name in people if called(name, asked.person)), None)
                if person is None:
                    raise Cannot("no_person")
        rooms = tuple(dict.fromkeys(asked.rooms))
        if not {area.id for area in self._host.places.areas()}.issuperset(rooms) or not self.reach(
            kind, rooms
        ):
            raise Cannot("no_room")
        at = PlainDateTime.parse_iso(asked.at).assume_tz(self._book.zone)  # pyright: ignore[reportUnknownMemberType]
        character = old.character if old is not None else None
        if old is not None and kind is Kind.LATER and words(text) != words(old.text):
            await self._understood(text, character or "", rooms)
        return Entry(kind, at, text, person, character, rooms)

    async def _understood(self, text: str, character: str, rooms: Sequence[str]) -> None:
        """Whether something would come of a request's new words."""
        context = RequestContext(
            character_id=character,
            language="en",
            text=text,
            area_id=rooms[0] if rooms else None,
            timezone=self._book.zone,
        )
        if (await self._host.requests.rehearse(text, context)).instead is not None:
            raise Cannot("not_understood")

    def _once(self, entry: Entry) -> Entry:
        if entry.at.to_instant() <= self._now():
            raise Cannot("past")
        return entry

    def _repeating(self, entry: Entry, days: tuple[str, ...]) -> Entry:
        """One that is on some days, from the first of them that is still to come."""
        now = self._here_now()
        start = max(entry.at.date(), now.date())
        zone = self._book.zone
        first = next(
            at
            for n in range(8)
            if WEEKDAYS[(day := start.add(days=n)).day_of_week().value - 1] in days
            and (at := day.at(entry.at.time()).assume_tz(zone)) > now  # pyright: ignore[reportUnknownMemberType]
        )
        return replace(entry, at=first, rule=rule_for(days))

    def _here_now(self) -> ZonedDateTime:
        return self._now().to_tz(self._book.zone)  # pyright: ignore[reportUnknownMemberType]


def _is_for(entry: Entry, area: str | None) -> bool:
    """Whether a reminder shows in a room: one of its own, or any when it is for the whole home. One
    for a place that is no room is for nowhere."""
    return area in entry.rooms if entry.rooms else not entry.unknown


def _with(id_: str, entries: Sequence[Entry]) -> Entry:
    found = next((entry for entry in entries if entry.id == id_), None)
    if found is None:
        raise Cannot("gone")
    return found


def _written(entry: Entry) -> str:
    """What it says as a line of its own, where the calendar may have a name before it."""
    return entry.text[:1].upper() + entry.text[1:]


def _iso(at: ZonedDateTime) -> str:
    return at.to_fixed_offset().format_iso()


__all__ = ["Boards", "Cannot"]
