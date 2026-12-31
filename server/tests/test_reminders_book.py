"""The calendar of alarms and reminders: following it, and what is sent to change it."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import pytest
from whenever import ZonedDateTime

from seneschal.api import HomeAssistantError
from seneschal.modules.skill_reminders import book as books
from seneschal.modules.skill_reminders.book import Book
from seneschal.modules.skill_reminders.entries import Entry, Household, Kind
from tests.fakes.host import FakeHa, FakeHost

CALENDAR = "calendar.alarms"
NOW = ZonedDateTime(2027, 1, 6, 12, tz="Europe/London")
SEVEN = NOW.add(hours=19)
ALARM = {"summary": "Alarm", "start": "2027-01-07T07:00:00+00:00", "uid": "a"}


class CalendarHa(FakeHa):
    def __init__(self) -> None:
        super().__init__()
        self.events: list[dict[str, Any]] | None = [ALARM]

    async def command(self, type_: str, **payload: Any) -> object:
        self.sent.append((type_, payload))
        if self.error:
            raise self.error
        return {"time_zone": "Europe/London"} if type_ == "get_config" else None

    async def follow(
        self, handler: Callable[[dict[str, object]], None], type_: str, **payload: object
    ) -> Callable[[], None]:
        stop = await super().follow(handler, type_, **payload)
        handler({"events": self.events})
        return stop

    def tell(self, events: list[dict[str, Any]] | None) -> None:
        for _type, _payload, handler in self.followed:
            handler({"events": events})


async def _home() -> Household:
    return Household()


def made() -> tuple[Book, CalendarHa]:
    host, ha = FakeHost(), CalendarHa()
    host.ha = ha
    return Book(host, CALENDAR, _home, NOW.to_instant), ha


async def test_it_keeps_up_with_the_calendar() -> None:
    book, ha = made()
    assert not book.here
    following = asyncio.create_task(book.follow())
    await asyncio.sleep(0.01)
    assert book.here
    assert book.entries == (Entry(Kind.ALARM, SEVEN, uid="a"),)
    _type, asked, _handler = ha.followed[0]
    assert asked == {
        "entity_id": CALENDAR,
        "start": "2027-01-05T12:00:00+00:00",
        "end": "2027-01-08T12:00:00+00:00",
    }
    book.changed.clear()
    ha.tell([])
    assert (book.entries, book.changed.is_set()) == ((), True)
    # The calendar is not available: that is not the same as empty.
    ha.tell(None)
    assert not book.here
    ha.tell([ALARM, {"summary": "", "start": "?"}])
    assert len(book.entries or ()) == 1
    ha.connected = False
    assert not book.here
    following.cancel()
    await asyncio.gather(following, return_exceptions=True)
    assert ha.followed == []


async def test_it_tries_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(books, "RETRY_S", 0.01)
    book, ha = made()
    ha.error = HomeAssistantError("failed", "no")
    following = asyncio.create_task(book.follow())
    await asyncio.sleep(0.02)
    assert not book.here
    ha.error = None
    await asyncio.sleep(0.03)
    assert book.here
    following.cancel()


async def test_a_calendar_that_is_denied_is_not_read() -> None:
    book, ha = made()
    host = book._host  # pyright: ignore[reportPrivateUsage]
    assert isinstance(host, FakeHost)
    host.denied = {CALENDAR}
    following = asyncio.create_task(book.follow())
    await asyncio.sleep(0.01)
    following.cancel()
    assert (book.here, ha.followed) == (False, [])


async def test_looking_further_ahead() -> None:
    book, ha = made()
    assert len(await book.look(NOW, NOW.add(days=300))) == 1
    assert ha.followed == []
    ha.events = None
    with pytest.raises(HomeAssistantError):
        await book.look(NOW, NOW.add(days=300))


async def test_what_is_sent_to_change_it() -> None:
    book, ha = made()
    once = Entry(Kind.ALARM, SEVEN, uid="a")
    daily = Entry(Kind.ALARM, SEVEN, uid="d", recurrence="20270107T070000", rule="FREQ=DAILY")
    later = Entry(Kind.ALARM, SEVEN.add(minutes=30), rule="FREQ=DAILY")
    await book.add(once)
    await book.remove(once)
    await book.remove(daily)
    await book.remove(daily, every=True)
    await book.change(daily, later)
    await book.change(daily, later, every=True)
    event = {"summary": "Alarm", "dtstart": "2027-01-07T07:00:00", "dtend": "2027-01-07T07:01:00"}
    times = {"dtstart": "2027-01-07T07:30:00", "dtend": "2027-01-07T07:31:00"}
    moved = {**event, **times, "location": ""}  # no place, or the old one would stay
    one = {"uid": "d", "recurrence_id": "20270107T070000"}
    onwards = {**one, "recurrence_range": "THISANDFUTURE"}
    sent = [
        (kind.rpartition("/")[2], {k: v for k, v in what.items() if k != "entity_id"})
        for kind, what in ha.sent
    ]
    assert sent == [
        ("create", {"event": event}),
        ("delete", {"uid": "a"}),
        ("delete", one),
        ("delete", onwards),
        ("update", {**one, "event": moved}),
        ("update", {**onwards, "event": {**moved, "rrule": "FREQ=DAILY"}}),
    ]
    with pytest.raises(HomeAssistantError):
        await book.remove(Entry(Kind.ALARM, SEVEN))


async def test_a_calendar_that_was_loaded_again_is_followed_anew() -> None:
    book, ha = made()
    following = asyncio.create_task(book.follow())
    await asyncio.sleep(0.01)
    [_events, (type_, asked, state)] = ha.followed
    assert (type_, asked) == ("subscribe_entities", {"entity_ids": [CALENDAR]})
    state({"a": {CALENDAR: {"s": "off"}}})
    state({"c": {CALENDAR: {"+": {"s": "on"}}}})
    state({"c": {CALENDAR: {"+": {"a": {}}}}})
    await asyncio.sleep(0.01)
    assert (book.here, ha.followed[1][2]) == (True, state)
    ways: tuple[dict[str, object], ...] = (
        {"c": {CALENDAR: {"+": {"s": "unavailable"}}}},
        {"r": [CALENDAR]},
    )
    for gone in ways:
        ha.followed[1][2](gone)
        assert not book.here
        ha.followed[1][2]({"a": {CALENDAR: {"s": "off"}}})
        await asyncio.sleep(0.01)
        assert (book.here, len(ha.followed)) == (True, 2)
    assert ha.followed[1][2] is not state
    following.cancel()
    await asyncio.gather(following, return_exceptions=True)
    assert ha.followed == []
