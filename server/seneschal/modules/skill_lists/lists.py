"""Home Assistant's to-do lists: which there are, what is on them, and changing that."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import IntFlag
from typing import Literal, cast

from whenever import Date, Instant, OffsetDateTime, PlainDateTime, TimeZoneNotFoundError

from seneschal.api import HomeAssistantError, ModuleHost

PLATFORM = "todo"
#: For how long the names of the lists are used before they are read again.
NAMES_S = 60.0

type Row = Mapping[str, object]


class Can(IntFlag):
    """What a list can do, by Home Assistant's `TodoListEntityFeature`."""

    ADD = 1
    REMOVE = 2
    CHANGE = 4
    HAVE_DAYS = 16
    HAVE_TIMES = 32
    HAVE_NOTES = 64


NOTHING = Can(0)


#: What a list is there for: things to buy, tasks, or anything else.
type Purpose = Literal["shopping", "to_do", "other"]


@dataclass(frozen=True)
class ListRef:
    """A to-do list."""

    entity_id: str
    #: Its name, and what else it is called.
    names: tuple[str, ...]
    can: Can = NOTHING
    #: Whether its service answers now.
    here: bool = True

    @property
    def name(self) -> str:
        return self.names[0]


@dataclass(frozen=True)
class Item:
    """Something on a list."""

    uid: str
    text: str
    done: bool = False
    #: When it is due, as Home Assistant writes that: a date, or a date and a time.
    due: str | None = None
    note: str | None = None

    def day(self, zone: str) -> Date | None:
        moment = self.moment(zone)
        if moment is not None:
            return _local(moment, zone)
        try:
            return Date.parse_iso(self.due or "")
        except ValueError:
            return None

    def moment(self, zone: str) -> Instant | None:
        """The time that it is due at; None for one that is due on a day, or never."""
        if self.due is None or len(self.due) <= len("2027-01-01"):
            return None
        written = self.due.replace(" ", "T", 1)
        try:
            return OffsetDateTime.parse_iso(written).to_instant()
        except ValueError:
            pass
        try:
            return _instant(PlainDateTime.parse_iso(written), zone)
        except ValueError:
            return None


def _instant(at: PlainDateTime, zone: str) -> Instant:
    try:
        local = at.assume_tz(zone)  # pyright: ignore[reportUnknownMemberType]
        return local.to_instant()
    except TimeZoneNotFoundError:
        return at.assume_utc()


def _local(moment: Instant, zone: str) -> Date:
    try:
        return moment.to_tz(zone).date()  # pyright: ignore[reportUnknownMemberType]
    except TimeZoneNotFoundError:
        return moment.to_tz("UTC").date()  # pyright: ignore[reportUnknownMemberType]


#: What a list must be able to do for each of Home Assistant's actions.
NEEDED: Mapping[str, Can] = {
    "add_item": Can.ADD,
    "update_item": Can.CHANGE,
    "remove_item": Can.REMOVE,
    "remove_completed_items": Can.REMOVE,
}


class ListsGoneError(Exception):
    """A list is not there any more, or cannot be used."""


class ListsFixedError(Exception):
    """A list cannot be changed in that way: its service lets nobody do that from here."""

    def __init__(self, ref: ListRef) -> None:
        super().__init__(ref.entity_id)
        self.ref = ref


class Lists:
    """The to-do lists that the administrator lets Seneschal use."""

    def __init__(self, host: ModuleHost) -> None:
        self._host = host
        self._found: tuple[ListRef, ...] = ()
        self._at: float | None = None
        self._reading = asyncio.Lock()

    @property
    def known(self) -> tuple[ListRef, ...] | None:
        """The lists as they were found last; None before they have been looked for."""
        return None if self._at is None else self._found

    async def all(self, *, fresh: bool = False) -> tuple[ListRef, ...]:
        """The lists, by name; `fresh` when one is missing that may be new."""
        async with self._reading:
            if fresh or self._at is None or time.monotonic() - self._at > NAMES_S:
                self._found = await self._read()
                self._at = time.monotonic()
        return self._found

    async def _read(self) -> tuple[ListRef, ...]:
        states: dict[str, Row] = {}
        rows = await self._host.home_assistant.command("get_states")
        for row in map(_row, _rows(rows)):
            entity = row.get("entity_id")
            if (
                isinstance(entity, str)
                and entity.startswith(f"{PLATFORM}.")
                and self._host.may_control(entity)
            ):
                states[entity] = row
        if not states:
            return ()
        entries = _row(
            await self._host.home_assistant.command(
                "config/entity_registry/get_entries", entity_ids=[*states]
            )
        )
        found: list[ListRef] = []
        for entity, state in states.items():
            attributes = _row(state.get("attributes"))
            features = attributes.get("supported_features")
            name = attributes.get("friendly_name")
            own = name if isinstance(name, str) and name.strip() else _plain(entity)
            others = _rows(_row(entries.get(entity)).get("aliases"))
            aliases = (a.strip() for a in others if isinstance(a, str) and a.strip())
            found.append(
                ListRef(
                    entity,
                    tuple(dict.fromkeys((own.strip(), *aliases))),
                    Can(features & 0xFF) if isinstance(features, int) else NOTHING,
                    here=state.get("state") != "unavailable",
                )
            )
        return tuple(sorted(found, key=lambda one: (one.name.casefold(), one.entity_id)))

    async def items(self, ref: ListRef) -> tuple[Item, ...]:
        """What is on a list, in its order, also what is done."""
        try:
            answer = await self._host.home_assistant.command(
                "todo/item/list", entity_id=ref.entity_id
            )
        except HomeAssistantError as err:
            if err.code == "not_found":
                self._at = None
                raise ListsGoneError(ref.entity_id) from err
            raise
        items: list[Item] = []
        for row in map(_row, _rows(_row(answer).get("items"))):
            uid, text = row.get("uid"), row.get("summary")
            if not isinstance(uid, str) or not isinstance(text, str) or not text.strip():
                continue
            due, note = row.get("due"), row.get("description")
            items.append(
                Item(
                    uid,
                    " ".join(text.split()),
                    row.get("status") == "completed",
                    due if isinstance(due, str) and due else None,
                    note if isinstance(note, str) and note else None,
                )
            )
        return tuple(items)

    async def add(
        self, ref: ListRef, text: str, due: str | None = None, note: str | None = None
    ) -> None:
        """Put something on a list, with as much of the rest as that can have."""
        more = _due(due, ref)
        if note is not None and Can.HAVE_NOTES in ref.can:
            more["description"] = note
        await self._call(ref, "add_item", {"item": text, **more})

    async def change(self, ref: ListRef, item: Item, **to: object) -> None:
        """Change something on a list: its `status`, its name (`rename`), or its day."""
        await self._call(ref, "update_item", {"item": item.uid, **to})

    async def tick(self, ref: ListRef, item: Item, *, done: bool = True) -> None:
        await self.change(ref, item, status="completed" if done else "needs_action")

    async def remove(self, ref: ListRef, items: Iterable[Item]) -> None:
        if uids := [item.uid for item in items]:
            await self._call(ref, "remove_item", {"item": uids})

    async def remove_done(self, ref: ListRef) -> None:
        await self._call(ref, "remove_completed_items", {})

    async def _call(self, ref: ListRef, action: str, data: Mapping[str, object]) -> None:
        if NEEDED[action] not in ref.can:
            raise ListsFixedError(ref)
        await self._host.home_assistant.command(
            "call_service",
            domain=PLATFORM,
            service=action,
            service_data=dict(data),
            target={"entity_id": ref.entity_id},
        )


@dataclass(frozen=True)
class Change:
    """What a request did to a list, so that it can be taken back."""

    ref: ListRef
    before: Mapping[str, Item]
    after: Mapping[str, Item]
    #: What was said for the things that are new there. A list may write them in other words.
    said: Mapping[str, str] = field(default_factory=dict[str, str])

    @classmethod
    def of(cls, ref: ListRef, before: Sequence[Item], after: Sequence[Item]) -> Change:
        was, now = ({item.uid: item for item in items} for items in (before, after))
        differs = {uid for uid in was.keys() | now.keys() if was.get(uid) != now.get(uid)}
        return cls(
            ref,
            {uid: item for uid, item in was.items() if uid in differs},
            {uid: item for uid, item in now.items() if uid in differs},
        )

    @property
    def added(self) -> tuple[Item, ...]:
        """What is new on the list, or is wanted again."""
        return tuple(
            item
            for uid, item in self.after.items()
            if not item.done and (uid not in self.before or self.before[uid].done)
        )

    @property
    def gone(self) -> tuple[Item, ...]:
        """What was to be done, and is not on the list for that any more."""
        return tuple(
            item
            for uid, item in self.before.items()
            if not item.done and (uid not in self.after or self.after[uid].done)
        )

    @property
    def back(self) -> Change:
        """What takes it back."""
        return replace(self, before=self.after, after=self.before)

    def only(self, uids: Iterable[str]) -> Change:
        """The part of it that is about some things."""
        some = set(uids)
        return replace(
            self,
            before={uid: item for uid, item in self.before.items() if uid in some},
            after={uid: item for uid, item in self.after.items() if uid in some},
        )


async def take_back(lists: Lists, change: Change) -> None:
    """Put a list back as it was before a change, but for what somebody has done to these things
    since."""
    now = {item.uid: item for item in await lists.items(change.ref)}
    ref = change.ref
    new = [now[uid] for uid in change.after if uid not in change.before and uid in now]
    await lists.remove(ref, new)
    for uid, was in change.before.items():
        item = now.get(uid)
        if item is None and uid not in change.after:
            await lists.add(ref, was.text, was.due, was.note)
            if was.done:
                same = [i for i in await lists.items(ref) if i.text == was.text and not i.done]
                for one in same[-1:]:
                    await lists.tick(ref, one)
        elif item is not None and item == change.after.get(uid):
            if item.text != was.text:
                await lists.change(ref, item, rename=was.text)
            if item.done != was.done:
                await lists.tick(ref, item, done=was.done)
            if item.due != was.due and Can.HAVE_DAYS in ref.can:
                await lists.change(ref, item, **(_due(was.due, ref) or {"due_date": None}))


def _due(due: str | None, ref: ListRef) -> dict[str, object]:
    """When something is due, as far as a list can have that."""
    if due is None:
        return {}
    day = len(due) <= len("2027-01-01")
    if (Can.HAVE_DAYS if day else Can.HAVE_TIMES) not in ref.can:
        return {}
    return {"due_date" if day else "due_datetime": due}


def _plain(entity: str) -> str:
    return entity.partition(".")[2].replace("_", " ")


def _row(value: object) -> Row:
    return cast("Row", value) if isinstance(value, Mapping) else {}


def _rows(value: object) -> list[object]:
    return cast("list[object]", value) if isinstance(value, list) else []


__all__ = [
    "Can",
    "Change",
    "Item",
    "ListRef",
    "Lists",
    "ListsFixedError",
    "ListsGoneError",
    "Purpose",
    "take_back",
]
