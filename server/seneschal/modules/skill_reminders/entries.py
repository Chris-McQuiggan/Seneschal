"""What an event in the calendar for alarms and reminders means, and how one is written (ADR-034
point 2): "School alarm" rings, "Sam: feed the cat" is said to Sam, and "Isabeau: turn off the
lights" is a request that Isabeau carries out. The place is the room, or several."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Final, cast

from whenever import Date, OffsetDateTime, Time, ZonedDateTime

from seneschal.api import AreaRef
from seneschal.api.names import same, words

#: An alarm's title is this word, or ends in it.
ALARM: Final = "alarm"
#: How long an event is written to last: Home Assistant takes none without a length.
LASTS_MINUTES: Final = 1
#: What a reminder's title begins with when it would otherwise mean something else, as "check the
#: alarm" would.
REMINDER: Final = "reminder"

type Row = Mapping[str, object]


class Kind(Enum):
    ALARM = "alarm"
    REMINDER = "reminder"
    LATER = "later"


@dataclass(frozen=True)
class Household:
    """The names that an event may use."""

    areas: Sequence[AreaRef] = ()
    #: The names of the people, and those of the characters by their IDs.
    people: Sequence[str] = ()
    characters: Mapping[str, str] = field(default_factory=dict[str, str])


@dataclass(frozen=True)
class Entry:
    """One time that an alarm rings, a reminder is said, or a request is carried out."""

    kind: Kind
    at: ZonedDateTime
    #: What is said or done; for an alarm its name without "alarm", or nothing.
    text: str = ""
    #: Whom a reminder is for, by name.
    person: str | None = None
    #: The ID of the character that carries out a request.
    character: str | None = None
    #: The rooms' IDs; none is the whole home.
    rooms: tuple[str, ...] = ()
    #: Places in the event that are no room at home. It is then not for the whole home.
    unknown: tuple[str, ...] = ()
    #: Whether it takes the whole day, so that it has no time to be said at.
    all_day: bool = False
    uid: str | None = None
    #: Which one it is of an event that repeats, and the rule that it repeats by.
    recurrence: str | None = None
    rule: str | None = None

    @property
    def key(self) -> tuple[str | None, str | None, int]:
        """What tells it from every other one. One that was moved is another."""
        return self.uid, self.recurrence, self.at.to_instant().timestamp()

    @property
    def id(self) -> str:
        """The same for displays, which need not know the calendar's own IDs."""
        return hashlib.sha256(repr(self.key).encode()).hexdigest()[:24]


def read(row: Row, zone: str, home: Household) -> Entry | None:
    """What an event is, as Home Assistant lists it; None for one that cannot be read."""
    title, start = row.get("summary"), _moment(row.get("start"), zone)
    if not isinstance(title, str) or not title.strip() or start is None:
        return None
    at, all_day = start
    kind, text, person, character = _title(title.strip(), home)
    rooms, unknown = _places(_text(row, "location") or "", home.areas)
    return Entry(
        kind,
        at,
        text,
        person,
        character,
        rooms,
        unknown,
        all_day,
        _text(row, "uid"),
        _text(row, "recurrence_id"),
        _text(row, "rrule"),
    )


def write(entry: Entry, home: Household) -> dict[str, object]:
    """The event for an entry, as Home Assistant takes it: in the household's time."""
    name = entry.person or home.characters.get(entry.character or "")
    if entry.kind is Kind.ALARM:
        title = f"{entry.text} {ALARM}" if entry.text else ALARM
    else:
        title = f"{name}: {entry.text}" if name else entry.text
        if entry.kind is Kind.REMINDER and _title(title, home)[:3] != (
            entry.kind,
            entry.text,
            entry.person,
        ):
            title = f"{REMINDER}: {entry.text}"
    names = {area.id: area.name for area in home.areas}
    event: dict[str, object] = {
        "summary": title[:1].upper() + title[1:],
        "dtstart": entry.at.to_plain().format_iso(),
        "dtend": entry.at.add(minutes=LASTS_MINUTES).to_plain().format_iso(),
    }
    if places := [*(names.get(room, room) for room in entry.rooms), *entry.unknown]:
        event["location"] = ", ".join(places)
    if entry.rule:
        event["rrule"] = entry.rule
    return event


def firsts(entries: Sequence[Entry]) -> list[Entry]:
    """The next one of each that repeats, and every other."""
    seen: set[str] = set()
    found: list[Entry] = []
    for entry in entries:
        if entry.rule is not None and entry.uid is not None:
            if entry.uid in seen:
                continue
            seen.add(entry.uid)
        found.append(entry)
    return found


def called(name: str, said: str) -> bool:
    """Whether that is the name of somebody."""
    have, asked = words(name), words(said)
    return len(have) == len(asked) and all(map(same, asked, have))


def _title(title: str, home: Household) -> tuple[Kind, str, str | None, str | None]:
    before, colon, after = title.partition(":")
    if colon and (text := after.strip()):
        if before.strip().casefold() == REMINDER:
            return Kind.REMINDER, text, None, None
        if person := next((p for p in home.people if _named(p, before)), None):
            return Kind.REMINDER, text, person, None
        for character, name in home.characters.items():
            if _named(name, before):
                return Kind.LATER, text, None, character
    said = title.split()
    if said[-1].casefold().strip(".!") == ALARM:
        return Kind.ALARM, " ".join(said[:-1]), None, None
    return Kind.REMINDER, title, None, None


def _places(location: str, areas: Sequence[AreaRef]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The rooms that a place names, and what of it is no room. A room may have a comma in its
    name, so the whole place is tried first."""
    rooms: list[str] = []
    unknown: list[str] = []
    whole = [location] if any(_is(area, location) for area in areas) else []
    for part in whole or location.split(","):
        if not (place := part.strip()):
            continue
        room = next((area.id for area in areas if _is(area, place)), None)
        if room is None:
            unknown.append(place)
        elif room not in rooms:
            rooms.append(room)
    return tuple(rooms), tuple(unknown)


def _is(area: AreaRef, said: str) -> bool:
    return any(_named(name, said) for name in (area.name, *area.aliases))


def _named(name: str, said: str) -> bool:
    have, asked = words(name), words(said)
    return bool(have) and len(have) == len(asked) and all(map(same, have, asked))


def _moment(value: object, zone: str) -> tuple[ZonedDateTime, bool] | None:
    """A time as Home Assistant writes it, and whether it is a whole day."""
    if isinstance(value, dict):
        row = cast("Row", value)
        value = row.get("dateTime") or row.get("date")
    if not isinstance(value, str):
        return None
    try:
        if len(value) == len("2027-01-01"):
            midnight = Date.parse_iso(value).at(Time.MIDNIGHT)
            return midnight.assume_tz(zone), True  # pyright: ignore[reportUnknownMemberType]
        at = OffsetDateTime.parse_iso(value.replace(" ", "T", 1))
        return at.to_tz(zone), False  # pyright: ignore[reportUnknownMemberType]
    except ValueError:
        return None


def _text(row: Row, name: str) -> str | None:
    value = row.get(name)
    return value.strip() or None if isinstance(value, str) else None
