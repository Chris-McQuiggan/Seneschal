"""The calendar that holds alarms, reminders and requests for later: what is in it, kept up to date,
and changing it (docs/modules/skill-reminders.md)."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable, Mapping
from typing import cast

from whenever import Instant, ZonedDateTime

from seneschal.api import HomeAssistantError, HomeAssistantUnavailable, ModuleHost
from seneschal.modules.skill_reminders.entries import Entry, Household, read, write

#: What is followed: from a day ago, for what was missed, until in two days.
BEFORE_HOURS = 24
AHEAD_HOURS = 48
#: How often all of it is read again, whatever Home Assistant tells, and how soon after a failure.
AGAIN_S = 900.0
RETRY_S = 10.0
#: How long the calendar has to answer.
WAIT_S = 8.0
FAILED = (HomeAssistantError, HomeAssistantUnavailable, TimeoutError)
#: For changing an event that repeats from one time on.
ONWARDS = "THISANDFUTURE"


#: The states of a calendar that cannot be asked.
_GONE = ("", "unavailable")


def _state(message: Mapping[str, object], entity_id: str) -> str | None:
    """The state that an event of `subscribe_entities` tells, empty for one that was removed; None
    when it tells of something else."""
    removed = message.get("r")
    if isinstance(removed, list) and entity_id in removed:
        return ""
    told = _within(message, "a", entity_id) or _within(message, "c", entity_id, "+")
    state = told.get("s")
    return state if isinstance(state, str) else None


def _within(value: object, *names: str) -> Mapping[str, object]:
    for name in names:
        value = cast("Mapping[str, object]", value).get(name) if isinstance(value, dict) else None
    return cast("Mapping[str, object]", value) if isinstance(value, dict) else {}


class Book:
    """The entries of the next two days, as the calendar has them."""

    def __init__(
        self,
        host: ModuleHost,
        calendar: str,
        household: Callable[[], Awaitable[Household]],
        now: Callable[[], Instant] = Instant.now,
    ) -> None:
        self._host = host
        self.calendar = calendar
        self._household = household
        self._now = now
        self.zone = "UTC"
        #: None until the calendar has been read, and again while it cannot be.
        self.entries: tuple[Entry, ...] | None = None
        #: Set when there is something new.
        self.changed = asyncio.Event()
        #: Counts what is new, and whom to tell of it besides.
        self.revision = 0
        self.on_change: Callable[[], None] = lambda: None
        #: Set when the calendar is there again after it was gone, and so follows nobody any more.
        self._back = asyncio.Event()

    @property
    def here(self) -> bool:
        """Whether what is known is what the calendar has now."""
        return self.entries is not None and self._host.home_assistant.connected

    def _stir(self) -> None:
        self.revision += 1
        self.changed.set()
        self.on_change()

    # Following it.

    async def follow(self) -> None:
        """Keep the entries up to date, until cancelled."""
        while True:
            wait = RETRY_S
            self._back.clear()
            stops: list[Callable[[], None]] = []
            try:
                stops.append(await self._open())
                stops.append(await self._watch())
                wait = AGAIN_S
            except FAILED as err:
                self._host.logger.info("the reminders cannot be read: %s", type(err).__name__)
                self.entries = None
                self._stir()
            try:
                async with asyncio.timeout(wait):
                    await self._back.wait()
            except TimeoutError:
                pass
            finally:
                for stop in stops:
                    stop()

    async def _watch(self) -> Callable[[], None]:
        """Follow whether the calendar is there. Home Assistant tells those who follow its events
        nothing when it loads it again, and nothing after that."""
        gone = False

        def heard(message: dict[str, object]) -> None:
            nonlocal gone
            state = _state(message, self.calendar)
            if state in _GONE:
                gone = True
                self.entries = None
                self._stir()
            elif gone and state is not None:
                self._back.set()

        async with asyncio.timeout(WAIT_S):
            return await self._host.home_assistant.follow(
                heard, "subscribe_entities", entity_ids=[self.calendar]
            )

    async def _open(self) -> Callable[[], None]:
        """Read the calendar and follow it. What is known stays until the new is there."""
        if not self._host.may_control(self.calendar):
            raise HomeAssistantError("denied", "the calendar is denied")
        await self._where()
        home = await self._household()
        first = asyncio.get_running_loop().create_future()

        def heard(message: dict[str, object]) -> None:
            rows = message.get("events")
            if not isinstance(rows, list):  # the calendar went away, and may come back
                self.entries = None
            else:
                self.entries = self._read(cast("list[object]", rows), home)
            self._stir()
            if not first.done():
                first.set_result(None)

        now = self._now().to_tz(self.zone)  # pyright: ignore[reportUnknownMemberType]
        stop = await self._subscribe(
            heard, now.subtract(hours=BEFORE_HOURS), now.add(hours=AHEAD_HOURS)
        )
        try:
            async with asyncio.timeout(WAIT_S):
                await first
        except BaseException:
            stop()
            raise
        return stop

    async def _where(self) -> None:
        """The household's time zone, which the calendar's times are in."""
        config = await self._host.home_assistant.command("get_config")
        zone = cast("Mapping[str, object]", config).get("time_zone") if config else None
        if isinstance(zone, str) and zone:
            self.zone = zone

    async def _subscribe(
        self,
        heard: Callable[[dict[str, object]], None],
        start: ZonedDateTime,
        end: ZonedDateTime,
    ) -> Callable[[], None]:
        async with asyncio.timeout(WAIT_S):
            return await self._host.home_assistant.follow(
                heard,
                "calendar/event/subscribe",
                entity_id=self.calendar,
                start=start.to_fixed_offset().format_iso(),
                end=end.to_fixed_offset().format_iso(),
            )

    def _read(self, rows: list[object], home: Household) -> tuple[Entry, ...]:
        dicts = [cast("Mapping[str, object]", row) for row in rows if isinstance(row, dict)]
        found = (read(row, self.zone, home) for row in dicts)
        return tuple(sorted((e for e in found if e is not None), key=lambda e: e.at))

    async def look(self, start: ZonedDateTime, end: ZonedDateTime) -> tuple[Entry, ...]:
        """What is in the calendar in some time, read now."""
        await self._where()
        home = await self._household()
        first: asyncio.Future[object] = asyncio.get_running_loop().create_future()

        def heard(message: dict[str, object]) -> None:
            if not first.done():
                first.set_result(message.get("events"))

        stop = await self._subscribe(heard, start, end)
        try:
            async with asyncio.timeout(WAIT_S):
                rows = await first
        finally:
            with contextlib.suppress(HomeAssistantError, HomeAssistantUnavailable):
                stop()
        if not isinstance(rows, list):
            raise HomeAssistantError("unavailable", "the calendar is not available")
        return self._read(cast("list[object]", rows), home)

    # Changing it.

    async def add(self, entry: Entry) -> None:
        await self._command("create", event=write(entry, await self._household()))

    async def remove(self, entry: Entry, *, every: bool = False) -> None:
        """Take one out; of one that repeats only this time, or `every` one from now on."""
        await self._command("delete", **self._which(entry, every=every))

    async def change(self, entry: Entry, new: Entry, *, every: bool = False) -> None:
        """Put another in its place. A single time of one that repeats has no rule of its own."""
        # Home Assistant keeps what is left out, so that no place is an empty one.
        event = {"location": "", **write(new, await self._household())}
        if entry.recurrence and not every:
            event.pop("rrule", None)
        await self._command("update", **self._which(entry, every=every), event=event)

    def _which(self, entry: Entry, *, every: bool) -> dict[str, object]:
        if entry.uid is None:
            raise HomeAssistantError("not_found", "the event has no ID")
        which: dict[str, object] = {"uid": entry.uid}
        if entry.recurrence:
            which["recurrence_id"] = entry.recurrence
            if every:
                which["recurrence_range"] = ONWARDS
        return which

    async def _command(self, what: str, **payload: object) -> None:
        async with asyncio.timeout(WAIT_S):
            await self._host.home_assistant.command(
                f"calendar/event/{what}", entity_id=self.calendar, **payload
            )
