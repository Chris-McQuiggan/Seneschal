"""Home Assistant's calendars: which there are, and what is on those that were chosen."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import IntFlag
from typing import cast

from whenever import Date, Instant, OffsetDateTime, Time, ZonedDateTime

from seneschal.api import HomeAssistantError, HomeAssistantUnavailable, ModuleHost

PLATFORM = "calendar"
#: How long the calendars have to answer: Home Assistant asks some servers only then.
WAIT_S = 4.0
#: How long one has to take something, or to give it back.
CHANGE_S = 8.0

type Row = Mapping[str, object]


class Can(IntFlag):
    """What a calendar can do, by Home Assistant's `CalendarEntityFeature`."""

    ADD = 1
    REMOVE = 2
    CHANGE = 4


NOTHING = Can(0)


@dataclass(frozen=True)
class Calendar:
    """One of Home Assistant's calendars."""

    entity_id: str
    name: str
    can: Can = NOTHING
    #: Whether its service answers now.
    here: bool = True


@dataclass(frozen=True)
class Event:
    """Something on a calendar, once: a repeating one is there for each time it takes place."""

    calendar: str
    title: str
    start: ZonedDateTime
    #: When it is over, which is not a part of it: midnight for one of whole days.
    end: ZonedDateTime
    all_day: bool = False
    place: str | None = None

    def is_on(self, day: Date) -> bool:
        """Whether it takes place on a day, at least in part. One over midnight is on both."""
        begins = self.start.date()
        ends = self.end.date()
        if self.end > self.start and self.end.time() == Time.MIDNIGHT:
            ends = ends.subtract(days=1)
        return begins <= day <= ends

    def overlaps(self, start: Instant, end: Instant) -> bool:
        """Whether it takes some of a time; one without a length does at its moment."""
        first, last = self.start.to_instant(), self.end.to_instant()
        return first < end and (last > start or first == last == start)


@dataclass(frozen=True)
class Slot:
    """The time that something new is to take."""

    start: ZonedDateTime
    end: ZonedDateTime
    all_day: bool = False

    @property
    def starts(self) -> str:
        return self._written(self.start)

    @property
    def ends(self) -> str:
        return self._written(self.end)

    def _written(self, at: ZonedDateTime) -> str:
        """As Home Assistant takes it, in the household's time."""
        return at.date().format_iso() if self.all_day else at.to_plain().format_iso()


@dataclass(frozen=True)
class Read:
    """What some calendars have, in order, and those that did not say in time."""

    events: tuple[Event, ...]
    missing: tuple[str, ...] = ()


class Diary:
    """The calendars that the administrator lets Seneschal use."""

    def __init__(self, host: ModuleHost) -> None:
        self._host = host

    async def all(self) -> tuple[Calendar, ...]:
        """The calendars that there are, by name, but for those that are denied."""
        found: list[Calendar] = []
        for row in map(_row, _rows(await self._host.home_assistant.command("get_states"))):
            entity = row.get("entity_id")
            if not isinstance(entity, str) or not entity.startswith(f"{PLATFORM}."):
                continue
            if not self._host.may_control(entity):
                continue
            attributes = _row(row.get("attributes"))
            name, features = attributes.get("friendly_name"), attributes.get("supported_features")
            called = name.strip() if isinstance(name, str) else ""
            found.append(
                Calendar(
                    entity,
                    called or entity.partition(".")[2].replace("_", " "),
                    Can(features & 7) if isinstance(features, int) else NOTHING,
                    here=row.get("state") != "unavailable",
                )
            )
        return tuple(sorted(found, key=lambda one: (one.name.casefold(), one.entity_id)))

    async def read(
        self, calendars: Sequence[str], start: ZonedDateTime, end: ZonedDateTime
    ) -> Read:
        """What is on the calendars in a time. Each is asked by itself, so that a slow one does not
        keep back what the others have. Raises when none of them answers."""
        chosen = [one for one in dict.fromkeys(calendars) if self._host.may_control(one)]
        denied = tuple(one for one in dict.fromkeys(calendars) if one not in chosen)
        answers = await asyncio.gather(
            *(self._one(one, start, end) for one in chosen), return_exceptions=True
        )
        events: list[Event] = []
        failed: list[tuple[str, Exception]] = []
        for one, answer in zip(chosen, answers, strict=True):
            if isinstance(answer, list):
                events += answer
            elif isinstance(answer, (HomeAssistantError, HomeAssistantUnavailable, TimeoutError)):
                failed.append((one, answer))
            else:
                raise answer
        if chosen and len(failed) == len(chosen):
            error = failed[0][1]
            if isinstance(error, TimeoutError):
                raise HomeAssistantUnavailable("no calendar answered in time") from error
            raise error
        ordered = sorted(events, key=lambda e: (e.start.date(), not e.all_day, e.start, e.title))
        return Read(tuple(ordered), (*denied, *(one for one, _ in failed)))

    async def _one(self, entity: str, start: ZonedDateTime, end: ZonedDateTime) -> list[Event]:
        async with asyncio.timeout(WAIT_S):
            result = await self._host.home_assistant.command(
                "call_service",
                domain=PLATFORM,
                service="get_events",
                target={"entity_id": entity},
                service_data={
                    "start_date_time": start.to_fixed_offset().format_iso(),
                    "end_date_time": end.to_fixed_offset().format_iso(),
                },
                return_response=True,
            )
        rows = _row(_row(_row(result).get("response")).get(entity)).get("events")
        zone = start.tz_id or "UTC"
        events = (_event(entity, _row(row), zone) for row in _rows(rows))
        return [event for event in events if event is not None]

    async def add(self, calendar: str, title: str, day: Slot) -> None:
        async with asyncio.timeout(CHANGE_S):
            await self._host.home_assistant.command(
                "calendar/event/create",
                entity_id=calendar,
                event={"summary": title, "dtstart": day.starts, "dtend": day.ends},
            )

    async def take_off(self, calendar: str, title: str, day: Slot) -> bool:
        """Take something off a calendar again. Only what the calendar lists there by that very
        name and time is it; False when there is none. Home Assistant gives the IDs that it takes
        only to who subscribes."""
        listed: asyncio.Future[object] = asyncio.get_running_loop().create_future()

        def heard(message: dict[str, object]) -> None:
            if not listed.done() and message.get("events") is not None:
                listed.set_result(message["events"])

        start, end = day.start, max(day.end, day.start.add(minutes=1))
        async with asyncio.timeout(CHANGE_S):
            stop = await self._host.home_assistant.follow(
                heard,
                "calendar/event/subscribe",
                entity_id=calendar,
                start=start.to_fixed_offset().format_iso(),
                end=end.to_fixed_offset().format_iso(),
            )
            try:
                rows = [_row(row) for row in _rows(await listed)]
            finally:
                stop()
            zone = start.tz_id or "UTC"
            for row in reversed(rows):
                found, uid = _event(calendar, row, zone), row.get("uid")
                if (
                    found is not None
                    and isinstance(uid, str)
                    and (found.title, found.start, found.all_day) == (title, start, day.all_day)
                    and not row.get("rrule")
                ):
                    await self._host.home_assistant.command(
                        "calendar/event/delete", entity_id=calendar, uid=uid
                    )
                    return True
        return False


def _event(calendar: str, row: Row, zone: str) -> Event | None:
    title, place = row.get("summary"), row.get("location")
    start, end = _moment(row.get("start"), zone), _moment(row.get("end"), zone)
    if not isinstance(title, str) or not title.strip() or start is None:
        return None
    all_day = len(str(row.get("start"))) == len("2027-01-01")
    where = place.strip() if isinstance(place, str) else ""
    ends = start if end is None or end < start else end
    if all_day and ends == start:
        ends = start.add(days=1)
    return Event(calendar, title.strip(), start, ends, all_day, where or None)


def _moment(value: object, zone: str) -> ZonedDateTime | None:
    """A time as Home Assistant writes it: a date, or a date and a time with its offset."""
    if not isinstance(value, str):
        return None
    try:
        if len(value) == len("2027-01-01"):
            midnight = Date.parse_iso(value).at(Time.MIDNIGHT)
            return midnight.assume_tz(zone)  # pyright: ignore[reportUnknownMemberType]
        at = OffsetDateTime.parse_iso(value.replace(" ", "T", 1))
        return at.to_tz(zone)  # pyright: ignore[reportUnknownMemberType]
    except ValueError:
        return None


def _row(value: object) -> Row:
    return cast("Row", value) if isinstance(value, dict) else {}


def _rows(value: object) -> list[object]:
    return cast("list[object]", value) if isinstance(value, list) else []
