"""What there is in the home that this skill may change, from Home Assistant, by room or name."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from functools import cache
from importlib import resources
from typing import Any, cast

from seneschal.api import HomeAssistantError, ModuleHost
from seneschal.modules.skill_devices.things import KINDS, Call, Kind, Row, Thing

_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)*")


class DeniedError(Exception):
    """There is such a thing, but the administrator lets no tool of Seneschal's change it."""


class Words:
    """What things are called in a language."""

    def __init__(self, data: Mapping[str, Any]) -> None:
        self.data = data

    def kind(self, kind: Kind, count: int) -> str:
        return str(self.data["kinds"][kind]["one" if count == 1 else "several"])

    def counted(self, things: Iterable[Thing], *, now: bool = False) -> tuple[str, ...]:
        """How many lights and fans, and what plays; `now`, while that still does."""
        found = [thing.kind for thing in things]
        words = self.data["counted"] | (self.data["counted_now"] if now else {})
        return tuple(
            words[kind]["one" if n == 1 else "several"].replace("{n}", str(n))
            for kind in KINDS
            if (n := found.count(kind))
        )

    def colour(self, colour: str) -> str:
        return str(self.data["colours"].get(colour, colour))

    def request(self, what: str, name: str) -> str:
        """A request to Home Assistant's own agent."""
        return str(self.data["requests"][what]).replace("{name}", name)

    def bare(self, name: str) -> tuple[str, ...]:
        words = [w.casefold() for w in _WORD.findall(name.replace("\u2019", "'"))]
        while len(words) > 1 and words[0] in self.data["left_out"]:
            words = words[1:]
        return tuple(words)

    def _without_kind(self, words: tuple[str, ...], kind: Kind) -> tuple[str, ...]:
        called = self.data["called"].get(kind, ())
        return words[:-1] if len(words) > 1 and words[-1] in called else words

    def named(self, name: str, things: Sequence[Thing]) -> list[Thing]:
        """The things of that name; else those that are, but for the word for what they are: the
        "reading light", for the reading lamp."""
        said = self.bare(name)
        exact = [t for t in things if any(self.bare(n) == said for n in t.names)]
        if exact or not said:
            return exact
        return [
            t
            for t in things
            if said[-1] in self.data["called"].get(t.kind, ())
            and any(
                self._without_kind(self.bare(n), t.kind) == self._without_kind(said, t.kind)
                for n in t.names
            )
        ]

    def is_kind(self, name: str, things: Sequence[Thing]) -> list[Thing]:
        """The things that have the word that is all of a name in their own: "the lamp"."""
        said = self.bare(name)
        if len(said) != 1:
            return []
        return [
            t
            for t in things
            if said[0] in self.data["called"].get(t.kind, ())
            and any(said[0] in self.bare(n) for n in t.names)
        ]


@cache
def words(language: str) -> Words | None:
    """The words of a language; None for one that there are none of."""
    if language.replace("_", "-").split("-")[0].casefold() != "en":
        return None
    file = resources.files("seneschal.modules.skill_devices") / "words.json"
    return Words(json.loads(file.read_text()))


class Home:
    """Reads what there is, and has Home Assistant change it."""

    def __init__(self, host: ModuleHost) -> None:
        self._host = host

    async def things(self, kinds: Collection[Kind], spoken: Collection[str] = ()) -> list[Thing]:
        """What there is of these kinds and is exposed to Assist, by name. What the administrator
        denies is among it: `allowed` leaves that out. Whether something with no entry in the
        registry is exposed cannot be read, so it is only used once it was `spoken` of, which is
        after Home Assistant's own agent used it."""
        states: dict[str, Row] = {}
        for row in map(_row, _rows(await self._host.home_assistant.command("get_states"))):
            entity = row.get("entity_id")
            if isinstance(entity, str) and entity.partition(".")[0] in kinds:
                states[entity] = row
        if not states:
            return []
        entries = _row(
            await self._host.home_assistant.command(
                "config/entity_registry/get_entries", entity_ids=[*states]
            )
        )
        found: list[Thing] = []
        for entity, state in states.items():
            entry, attributes = _row(entries.get(entity)), _row(state.get("attributes"))
            if not (_exposed(entry) or (not entry and entity in spoken)):
                continue
            called = attributes.get("friendly_name")
            own = called if isinstance(called, str) and called.strip() else _plain(entity)
            others = [a for a in _rows(entry.get("aliases")) if isinstance(a, str) and a.strip()]
            found.append(
                Thing(
                    entity,
                    cast("Kind", entity.partition(".")[0]),
                    tuple(dict.fromkeys((own.strip(), *(a.strip() for a in others)))),
                    self._host.places.room_of(entity),
                    str(state.get("state")),
                    attributes,
                )
            )
        return sorted(found, key=lambda thing: (thing.name.casefold(), thing.entity_id))

    async def name_of(self, entity_id: str) -> str | None:
        """What something of any kind is called; None when it is gone."""
        for row in map(_row, _rows(await self._host.home_assistant.command("get_states"))):
            if row.get("entity_id") == entity_id:
                called = _row(row.get("attributes")).get("friendly_name")
                return called if isinstance(called, str) and called.strip() else _plain(entity_id)
        return None

    def allowed(self, things: Sequence[Thing]) -> list[Thing]:
        """Those that may be changed; all of them being denied is an error of its own."""
        may = [t for t in things if self._host.may_control(t.entity_id)]
        if things and not may:
            raise DeniedError
        return may

    async def act(self, calls: Sequence[tuple[Thing, Call]]) -> list[Thing]:
        """Have these things changed, those that change alike at once. Returns those that were; it
        fails only when none was."""
        alike: dict[str, tuple[Call, list[Thing]]] = {}
        for thing, call in calls:
            key = json.dumps([call.domain, call.service, dict(call.data)], sort_keys=True)
            alike.setdefault(key, (call, []))[1].append(thing)
        given = [*alike.values()]
        came = await asyncio.gather(
            *(self._call(call, things) for call, things in given), return_exceptions=True
        )
        failed = [error for error in came if isinstance(error, BaseException)]
        for error in failed:
            if not isinstance(error, HomeAssistantError):
                raise error
            self._host.logger.warning("Home Assistant could not do a change: %s", error)
        if failed and len(failed) == len(given):
            raise failed[0]
        return [
            thing
            for (_, things), error in zip(given, came, strict=True)
            if error is None
            for thing in things
        ]

    async def _call(self, call: Call, things: Sequence[Thing]) -> None:
        await self._host.home_assistant.command(
            "call_service",
            domain=call.domain,
            service=call.service,
            service_data=dict(call.data),
            target={"entity_id": [thing.entity_id for thing in things]},
        )


def without_groups(things: Sequence[Thing]) -> list[Thing]:
    """The things without those that stand for others here, which would change twice."""
    ids = {thing.entity_id for thing in things}
    alone = [t for t in things if t.members.isdisjoint(ids - {t.entity_id})]
    lamps = [t for t in alone if not t.is_hue_group]
    return lamps or alone


def _exposed(entry: Row) -> bool:
    """Whether Assist may use an entity. One that nobody decided about is, unless it is hidden or
    only sets something up, as Home Assistant has it."""
    if not entry:
        return False
    voice = _row(_row(entry.get("options")).get("conversation")).get("should_expose")
    if isinstance(voice, bool):
        return voice
    return entry.get("hidden_by") is None and entry.get("entity_category") is None


def _row(value: object) -> Row:
    return cast("Row", value) if isinstance(value, Mapping) else {}


def _rows(value: object) -> list[object]:
    return cast("list[object]", value) if isinstance(value, list) else []


def _plain(entity: str) -> str:
    return entity.partition(".")[2].replace("_", " ")


__all__ = ["DeniedError", "Home", "Words", "without_groups", "words"]
