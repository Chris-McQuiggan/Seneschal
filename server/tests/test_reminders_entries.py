"""What an event in the calendar for alarms and reminders means, and how one is written."""

from __future__ import annotations

from dataclasses import replace

import pytest
from whenever import ZonedDateTime

from seneschal.api import AreaRef
from seneschal.modules.skill_reminders.entries import Entry, Household, Kind, read, write

ZONE = "Europe/London"
AT = ZonedDateTime(2027, 7, 6, 7, 30, tz=ZONE)
HOME = Household(
    areas=(
        AreaRef(id="kitchen", name="Kitchen", aliases=("Galley",)),
        AreaRef(id="sams", name="Sam's room"),
        AreaRef(id="snug", name="Snug, upstairs"),
    ),
    people=("Sam", "Alex"),
    characters={"isabeau": "Isabeau"},
)


def row(
    title: object, start: object = "2027-07-06T07:30:00+01:00", **more: object
) -> dict[str, object]:
    return {"summary": title, "start": start, "end": start, **more}


@pytest.mark.parametrize(
    ("title", "kind", "text", "person", "character"),
    [
        ("Alarm", Kind.ALARM, "", None, None),
        ("alarm!", Kind.ALARM, "", None, None),
        ("School alarm", Kind.ALARM, "School", None, None),
        ("Take the bins out", Kind.REMINDER, "Take the bins out", None, None),
        ("Test the alarm battery", Kind.REMINDER, "Test the alarm battery", None, None),
        ("Sam: feed the cat", Kind.REMINDER, "feed the cat", "Sam", None),
        ("sam: check the alarm", Kind.REMINDER, "check the alarm", "Sam", None),
        ("Isabeau: turn off the lights", Kind.LATER, "turn off the lights", None, "isabeau"),
        ("Reminder: check the alarm", Kind.REMINDER, "check the alarm", None, None),
        # A colon after anything else is part of what is said.
        ("Note: ring the bank", Kind.REMINDER, "Note: ring the bank", None, None),
        ("Sam:", Kind.REMINDER, "Sam:", None, None),
    ],
)
def test_what_a_title_says(
    title: str, kind: Kind, text: str, person: str | None, character: str | None
) -> None:
    entry = read(row(title), ZONE, HOME)
    assert entry == Entry(kind, AT, text, person, character)


@pytest.mark.parametrize(
    ("place", "rooms", "unknown"),
    [
        (None, (), ()),
        ("Kitchen", ("kitchen",), ()),
        ("galley", ("kitchen",), ()),
        ("the kitchen, Sam's room", ("kitchen", "sams"), ()),
        ("Kitchen, kitchen", ("kitchen",), ()),
        ("Snug, upstairs", ("snug",), ()),
        # It is for a place, so not for the whole home.
        ("12 High Street", (), ("12 High Street",)),
        ("Kitchen, Moon", ("kitchen",), ("Moon",)),
    ],
)
def test_where_it_is_for(
    place: str | None, rooms: tuple[str, ...], unknown: tuple[str, ...]
) -> None:
    entry = read(row("Alarm", location=place), ZONE, HOME)
    assert entry is not None
    assert (entry.rooms, entry.unknown) == (rooms, unknown)


def test_what_cannot_be_read_is_nothing() -> None:
    assert read(row(None), ZONE, HOME) is None
    assert read(row("  "), ZONE, HOME) is None
    assert read(row("Alarm", "soon"), ZONE, HOME) is None
    assert read(row("Alarm", None), ZONE, HOME) is None


def test_a_whole_day_has_no_time() -> None:
    entry = read(row("Bins", "2027-07-06"), ZONE, HOME)
    assert entry is not None
    assert (entry.all_day, entry.at) == (True, ZonedDateTime(2027, 7, 6, tz=ZONE))


@pytest.mark.parametrize(
    "entry",
    [
        Entry(Kind.ALARM, AT, rooms=("kitchen",)),
        Entry(Kind.ALARM, AT, "School", rooms=("kitchen", "sams"), rule="FREQ=DAILY"),
        Entry(Kind.REMINDER, AT, "Take the bins out"),
        Entry(Kind.REMINDER, AT, "feed the cat", person="Sam"),
        Entry(Kind.LATER, AT, "turn off the lights", character="isabeau", rooms=("snug",)),
        # What would mean something else without a word before it.
        Entry(Kind.REMINDER, AT, "check the alarm"),
        Entry(Kind.REMINDER, AT, "Sam: feed the cat"),
        Entry(Kind.REMINDER, AT, "Bins", rooms=("kitchen",), unknown=("Moon",)),
    ],
)
def test_what_is_written_reads_the_same(entry: Entry) -> None:
    event = write(entry, HOME)
    assert (event["dtstart"], event["dtend"]) == ("2027-07-06T07:30:00", "2027-07-06T07:31:00")
    back = read(
        row(event["summary"], location=event.get("location"), rrule=event.get("rrule")), ZONE, HOME
    )
    assert back == entry


def test_one_that_was_moved_is_another() -> None:
    entry = Entry(Kind.ALARM, AT, uid="a", recurrence="20270706T073000")
    assert entry.key == replace(entry, text="School").key
    assert entry.key != replace(entry, at=AT.add(minutes=30)).key
    assert entry.id == replace(entry, text="School").id != replace(entry, uid="b").id
