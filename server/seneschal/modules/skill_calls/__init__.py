"""`core.skill.calls`: messages and questions between rooms, and the household alert (ADR-029,
stage 1).

Everything said in another room goes through the core's announcements, worded by the character who
answers there. A message, a question and its answer are spoken and dropped: nothing here keeps or
logs them, or says to whom they went. From which room the last one came is kept for a while, so that
it can be answered.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from seneschal.api import (
    DECLINED,
    MODULE_API_VERSION,
    AlertDevice,
    Announced,
    Ask,
    Fact,
    HaAccess,
    Health,
    InstantFact,
    Manifest,
    Module,
    ModuleHost,
    Outcome,
    RequestContext,
    RoomFact,
    SatellitePlace,
    TextFact,
    ToolSpec,
)
from seneschal.modules.skill_calls.alert import PHONE, HouseholdAlert
from seneschal.modules.skill_calls.numbers import is_emergency
from seneschal.modules.skill_calls.outcomes import ALERT, MESSAGES
from seneschal.modules.skill_calls.where import (
    called,
    floor_fact,
    floor_named,
    names,
    own_satellite,
    room_fact,
)
from seneschal.modules.skill_calls.wording import (
    MINE,
    as_said,
    is_about_them,
    message_for,
    question_for,
)

#: How long a reply waits to hear that a satellite cannot speak. Later news is said there.
GRACE_S = 2.0
#: How long after a message was said in a room it can be answered with "tell them ...".
REPLY_S = 1800.0

#: "Tell the kitchen lights to turn off" is for the lights, whatever the room is called.
_FOR_A_DEVICE = re.compile(
    r"^(lights?|lamps?|fans?|tv|television|heating|radiators?|blinds?|curtains?|speakers?) to\b",
    re.IGNORECASE,
)
#: "Tell everyone when the pasta is done" asks for a word later, which is nothing to say now.
_FOR_LATER = re.compile(
    r"^(?:when|once|as soon as)\b.*(?:(?:\b(?:is|are|has|have)|['\u2019](?:s|re|ve)) "
    r"(?:done|finished|ready|over|up|complete|ended)|\b(?:finishes|ends|goes off))$",
    re.IGNORECASE,
)
#: The value of `to` for every room. A room's or floor's is its ID after its kind.
EVERYWHERE = "everywhere"
#: Answers that mean every room, when asked which room somebody is in.
_ANSWERS_EVERYWHERE = (
    "everywhere",
    "anywhere",
    "every room",
    "all rooms",
    "all the rooms",
    "all of them",
    "everyone",
    "everybody",
    "the whole house",
    "i don't know",
    "don't know",
    "i'm not sure",
    "not sure",
    "i have no idea",
    "no idea",
)


class CallsSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    notify: tuple[Annotated[str, Field(pattern=r"^notify\.[a-z0-9_]+$", max_length=255)], ...] = (
        Field(
            default=(),
            max_length=50,
            title="Tell in an emergency",
            description="The devices Home Assistant notifies when someone asks for help.",
        )
    )


@dataclass(frozen=True)
class _Where:
    """Where something is said."""

    #: Each room's satellites, of which the first that can speak does.
    rooms: tuple[tuple[SatellitePlace, ...], ...]
    #: What the place is called: the `room` or `rooms` of what is said about it. Empty for the
    #: whole house.
    named: Mapping[str, Fact] = field(default_factory=dict[str, Fact])
    #: Rooms left out because it is their quiet time.
    quiet: tuple[str, ...] = ()


class CallsSkill(Module[CallsSettings]):
    settings_model = CallsSettings

    def __init__(self, host: ModuleHost, settings: CallsSettings) -> None:
        super().__init__(host, settings)
        self._tasks: set[asyncio.Task[None]] = set()
        self._alert = HouseholdAlert(host, settings.notify, self._spawn)
        #: The room the last message or question in each came from, and when it was said.
        self._from: dict[str, tuple[str, float]] = {}

    @classmethod
    def manifest(cls) -> Manifest:
        unreachable = (
            "core.calls.quiet",
            "core.calls.error.here",
            "core.calls.error.busy",
            "core.calls.error.unavailable",
            "core.room.unknown",
        )
        where = dict.fromkeys(
            ("room", "also", "floor", "storey", "everyone", "person", "back", "to"), "string?"
        )
        return Manifest(
            id="core.skill.calls",
            version="0.1.0",
            api=MODULE_API_VERSION,
            kinds=("skill",),
            tools=(
                ToolSpec(
                    id="core.calls.tell",
                    arguments={**where, "call": "string?", "message": "string?"},
                    description="Say a message in another room, on a floor, or in all rooms",
                    verbatim=("message",),
                    outcomes=(
                        "core.calls.told",
                        "core.calls.what",
                        "core.calls.what.instead",
                        "core.calls.where",
                        "core.calls.missed",
                        *unreachable,
                    ),
                ),
                ToolSpec(
                    id="core.calls.ask",
                    arguments={**where, "question": "string?"},
                    description="Ask a question in another room, and say the answer here",
                    verbatim=("question",),
                    outcomes=(
                        "core.calls.asking",
                        "core.calls.asked",
                        "core.calls.no_answer",
                        "core.calls.what",
                        "core.calls.which_room",
                        "core.calls.error.cannot_ask",
                        *unreachable,
                    ),
                ),
                ToolSpec(
                    id="core.calls.call",
                    arguments={"whom": "string?"},
                    description="Say that nobody can be called by phone, or sent a text",
                    outcomes=("core.calls.error.no_phone",),
                    read_only=True,
                ),
                ToolSpec(
                    id="core.calls.alert",
                    arguments=dict.fromkeys(
                        ("unsure", "sure", "go", "who", "fire", "room", "where"), "string?"
                    ),
                    description="Tell the household that help is needed, or that there is a fire",
                    outcomes=(
                        "core.calls.need",
                        "core.calls.alerting",
                        "core.calls.alerting_fire",
                        "core.calls.alerted",
                        "core.calls.alert_failed",
                    ),
                    always=True,
                ),
                ToolSpec(
                    id="core.calls.cancel_alert",
                    arguments={"short": "string?"},
                    description="Call off an alert, or say that it was a false alarm",
                    outcomes=("core.calls.alert_cancelled", "core.calls.stood_down"),
                    always=True,
                ),
                ToolSpec(
                    id="core.calls.emergency",
                    arguments={"number": "string?"},
                    description="Say to ring the emergency services from a phone",
                    outcomes=("core.calls.emergency_number",),
                    always=True,
                ),
            ),
            outcomes=(*MESSAGES, *ALERT),
            ha=HaAccess(
                domains=("assist_satellite", "notify"),
                actions=(
                    "assist_satellite.announce",
                    "assist_satellite.ask_question",
                    "notify.send_message",
                    f"{PHONE}*",
                ),
                commands=("get_services",),
            ),
        )

    async def start(self) -> None:
        if self.settings.notify:
            self._spawn(self._alert.watch())

    async def stop(self) -> None:
        for task in list(self._tasks):
            task.cancel()

    def health(self) -> Health:
        if not self.host.home_assistant.connected:
            return Health.down("Home Assistant unreachable")
        return Health.degraded(self._alert.problem) if self._alert.problem else Health.ok()

    def not_for(
        self, tool_id: str, arguments: Mapping[str, object], context: RequestContext
    ) -> Outcome | None:
        """A call to anyone but the emergency services; and "hurry up", "ok" or "cancel" when there
        is no alert that it could be for."""
        match tool_id:
            case "core.calls.emergency":
                number = arguments.get("number")
                fits = number is None or is_emergency(str(number))
            case "core.calls.alert":
                fits = not arguments.get("go") or self._alert.is_waiting(context)
            case "core.calls.cancel_alert":
                fits = self._alert.can_cancel(context, short=bool(arguments.get("short")))
            case _:
                fits = True
        return None if fits else Outcome(key=DECLINED)

    async def run(
        self, tool_id: str, arguments: Mapping[str, object], context: RequestContext
    ) -> Outcome:
        match tool_id:
            case "core.calls.tell":
                return await self._tell(arguments, context)
            case "core.calls.ask":
                return await self._ask(arguments, context)
            case "core.calls.call":
                # Home Assistant may have a sentence for it.
                return Outcome(key="core.calls.error.no_phone", severity="warning", yields=True)
            case "core.calls.alert":
                return self._alert.ask(arguments, context)
            case "core.calls.cancel_alert":
                return self._alert.cancel(context, short=bool(arguments.get("short")))
            case "core.calls.emergency":
                other = self.not_for(tool_id, arguments, context)
                return other or Outcome(key="core.calls.emergency_number", severity="warning")
            case _:
                raise ValueError(f"unknown tool {tool_id}")

    def _spawn(self, work: Coroutine[object, object, None]) -> asyncio.Task[None]:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    # Where.

    def _where(
        self, arguments: Mapping[str, object], context: RequestContext, *, one: bool = False
    ) -> _Where | Outcome | None:
        """Where a message or question is for; an outcome when nothing can be said there. None
        when that has to be asked: it is for somebody, and no room was named, or for several rooms
        when only `one` can be told."""
        given = {name: str(value) for name, value in arguments.items() if value}
        if "storey" in given and (known := floor_named(self.host.places, given["storey"])):
            given["floor"] = known.id
        if "to" in given:  # the answer to that
            kind, _, chosen = given["to"].partition(":")
            if kind == EVERYWHERE:
                return self._every(context)
            return self._floor(chosen, context) if kind == "floor" else self._room(chosen, context)
        room = self._last_from(context) if "back" in given else given.get("room")
        if room and "also" not in given:
            return self._room(room, context)
        rooms = self._elsewhere(context)
        if not one:
            if room:
                return self._several((room, given["also"]), context)
            if "floor" in given:
                return self._floor(given["floor"], context)
            if "everyone" in given:
                return self._every(context)
            if not given.keys() & {"person", "back", "storey"}:
                return Outcome(key=DECLINED)
        elif "floor" in given:
            rooms = self._on_floor(given["floor"], rooms)
        if not rooms:
            return Outcome(key="core.calls.error.unavailable", severity="error")
        # With only one room it can be, nobody need be asked.
        only = next(iter(rooms))
        known = len(rooms) == 1 and room_fact(self.host.places, only) is not None
        return self._room(only, context) if known else None

    def _elsewhere(self, context: RequestContext) -> dict[str, tuple[SatellitePlace, ...]]:
        """The satellites of every other room, by room. Another one in the room a message comes
        from would only repeat it."""
        own = own_satellite(self.host.places, context)
        here = own.area_id if own else None
        rooms: dict[str, tuple[SatellitePlace, ...]] = {}
        for s in self.host.places.satellites():
            if s != own and (here is None or s.area_id != here):
                key = s.area_id or s.entity_id
                rooms[key] = (*rooms.get(key, ()), s)
        return rooms

    def _room(self, area_id: str, context: RequestContext) -> _Where | Outcome:
        fact = room_fact(self.host.places, area_id)
        if fact is None:
            return Outcome(key="core.room.unknown", severity="warning")
        own = own_satellite(self.host.places, context)
        satellites = [s for s in self.host.places.satellites() if s.area_id == area_id]
        others = tuple(s for s in satellites if s != own)
        if not others:
            key = "core.calls.error.here" if satellites else "core.calls.error.unavailable"
            return Outcome(key=key, severity="warning", facts={"room": fact})
        if (until := self.host.places.quiet_until(area_id)) is not None:
            return Outcome(
                key="core.calls.quiet",
                severity="warning",
                facts={"room": fact, "until": InstantFact.of(until)},
            )
        return _Where((others,), {"room": fact})

    def _several(self, area_ids: tuple[str, ...], context: RequestContext) -> _Where | Outcome:
        """Several rooms that were named: what keeps one from being told is said of all."""
        found = [self._room(a, context) for a in dict.fromkeys(area_ids)]
        rooms = [r for r in found if isinstance(r, _Where)]
        if len(rooms) < len(found):
            return next(r for r in found if isinstance(r, Outcome))
        facts = [r.named["room"] for r in rooms]
        called_so = names(f.name for f in facts if isinstance(f, RoomFact))
        return _Where(tuple(s for r in rooms for s in r.rooms), {"rooms": called_so})

    def _floor(self, floor_id: str, context: RequestContext) -> _Where | Outcome:
        fact = floor_fact(self.host.places, floor_id)
        if fact is None:
            return Outcome(key="core.room.unknown", severity="warning")
        rooms = self._on_floor(floor_id, self._elsewhere(context))
        if not rooms:
            own = own_satellite(self.host.places, context)
            here = own is not None and self._on_floor(floor_id, {own.area_id or "": ()})
            key = "core.calls.error.here" if here else "core.calls.error.unavailable"
            return Outcome(key=key, severity="warning", facts={"room": fact})
        return self._awake(rooms, {"room": fact})

    def _on_floor(
        self, floor_id: str, rooms: Mapping[str, tuple[SatellitePlace, ...]]
    ) -> dict[str, tuple[SatellitePlace, ...]]:
        on_it = {a.id for a in self.host.places.areas() if a.floor_id == floor_id}
        return {r: s for r, s in rooms.items() if r in on_it}

    def _every(self, context: RequestContext) -> _Where | Outcome:
        rooms = self._elsewhere(context)
        if not rooms:
            return Outcome(key="core.calls.error.unavailable", severity="error")
        return self._awake(rooms, {})

    def _awake(
        self, rooms: Mapping[str, tuple[SatellitePlace, ...]], named: Mapping[str, Fact]
    ) -> _Where | Outcome:
        """Those of the rooms whose quiet time it is not."""
        quiet = {r for r in rooms if self.host.places.quiet_until(r) is not None}
        awake = tuple(s for r, s in rooms.items() if r not in quiet)
        if not awake:
            return Outcome(key="core.calls.quiet", severity="warning", facts=dict(named))
        asleep = tuple(called(self.host.places, rooms[r][0]) for r in rooms if r in quiet)
        return _Where(awake, named, asleep)

    def _last_from(self, context: RequestContext) -> str:
        """The room the last message here came from; empty when there was none lately."""
        own = own_satellite(self.host.places, context)
        if own is None:
            return ""
        area_id, at = self._from.get(own.area_id or own.entity_id, ("", 0.0))
        return area_id if area_id and time.monotonic() - at < REPLY_S else ""

    def _sender(self, arguments: Mapping[str, object], context: RequestContext) -> dict[str, Fact]:
        """Whom a message or question is from and for, as far as that is known."""
        facts: dict[str, Fact] = {}
        if context.person is not None:
            facts["person"] = TextFact(value=context.person.name)
        if (room := room_fact(self.host.places, context.area_id)) is not None:
            facts["room"] = room
        if (person := _person(arguments)) is not None and person != MINE:
            facts["to"] = TextFact(value=person)
        return facts

    # Messages and questions.

    async def _tell(self, arguments: Mapping[str, object], context: RequestContext) -> Outcome:
        message = message_for(
            as_said(str(arguments.get("message") or ""), context.text),
            context.character_name,
            _person(arguments),
        )
        if _FOR_A_DEVICE.match(message) or _FOR_LATER.match(message):
            return Outcome(key=DECLINED)
        where = self._where(arguments, context)
        if isinstance(where, Outcome):
            return where
        if not message:
            key = "core.calls.what.instead" if arguments.get("call") else "core.calls.what"
            facts = dict(where.named) if where is not None else {}
            return _what("message", facts, key)
        if where is None:
            return self._ask_where("core.calls.where", yes=EVERYWHERE)
        facts = {"message": TextFact(value=message), **self._sender(arguments, context)}
        outcome = Outcome(key="core.calls.message", facts=facts)
        about = dict(where.named)
        if where.quiet:
            about["quiet"] = names(where.quiet)
        told = Outcome(key="core.calls.told", facts=about)

        async def tell() -> Outcome:
            results = await asyncio.gather(
                *(self._first(s, lambda p: self._say(p, outcome), context) for s in where.rooms)
            )
            missed = [s[0] for s, r in zip(where.rooms, results, strict=True) if r.result != "said"]
            if len(missed) == len(results):
                return _failed(results[0] if len(results) == 1 else None, where.named)
            if missed:
                rooms = names(called(self.host.places, s) for s in missed)
                return Outcome(key="core.calls.missed", severity="warning", facts={"rooms": rooms})
            return told

        return await self._later(tell(), told, context)

    async def _ask(self, arguments: Mapping[str, object], context: RequestContext) -> Outcome:
        where = self._where(arguments, context, one=True)
        if isinstance(where, Outcome):
            return where
        question = as_said(str(arguments.get("question") or ""), context.text)
        if not question:
            facts = dict(where.named) if where is not None else {}
            return _what("question", facts, "core.calls.what")
        if where is None:
            return self._ask_where("core.calls.which_room")
        facts = self._sender(arguments, context)
        if is_about_them(question):
            question = question_for(question, _person(arguments))
            facts["about"] = TextFact(value=question)
        facts["question"] = TextFact(value=question)
        outcome = Outcome(key="core.calls.question", facts=facts)

        async def ask() -> Outcome:
            said = await self._first(
                where.rooms[0],
                lambda s: self.host.announcements.ask(s.entity_id, outcome),
                context,
            )
            if said.result == "said" and said.answer:
                answer = TextFact(value=said.answer)
                return Outcome(key="core.calls.asked", facts={**where.named, "answer": answer})
            if said.result in {"said", "no_answer"}:
                return Outcome(key="core.calls.no_answer", facts=dict(where.named))
            return _failed(said, where.named)

        return await self._later(
            ask(), Outcome(key="core.calls.asking", facts=dict(where.named)), context
        )

    def _ask_where(self, key: str, yes: str | None = None) -> Outcome:
        """Ask for the room, or, where everyone can be told, whether to do that."""
        places = self.host.places
        choices = {name: f"room:{a.id}" for a in places.areas() for name in (*a.aliases, a.name)}
        if yes is not None:
            floors = places.floors()
            choices |= {name: f"floor:{f.id}" for f in floors for name in (*f.aliases, f.name)}
            choices |= dict.fromkeys(_ANSWERS_EVERYWHERE, yes)
        elif len(choices) < 2:  # no room can be named
            return Outcome(key="core.calls.error.unavailable", severity="error")
        return Outcome(key=key, ask=Ask(argument="to", choices=choices, yes=yes))

    async def _say(self, satellite: SatellitePlace, outcome: Outcome) -> Announced:
        return await self.host.announcements.say(satellite.entity_id, outcome)

    async def _first(
        self,
        satellites: Sequence[SatellitePlace],
        speak: Callable[[SatellitePlace], Awaitable[Announced]],
        context: RequestContext,
    ) -> Announced:
        """Speak on the first of a room's satellites that can, and remember which room that was
        from, for an answer."""
        said = Announced(result="failed")
        for satellite in satellites:
            said = await speak(satellite)
            if said.result in {"said", "no_answer"}:
                if context.area_id is not None:
                    there = satellite.area_id or satellite.entity_id
                    self._from[there] = (context.area_id, time.monotonic())
                break
        return said

    async def _later(
        self, work: Coroutine[object, object, Outcome], first: Outcome, context: RequestContext
    ) -> Outcome:
        """`first` as the reply, while the work goes on, and its outcome said on the same
        satellite when it differs. What fails at once is the reply itself, and so is the whole
        outcome where there is no satellite to say it on, such as in a chat."""
        own = own_satellite(self.host.places, context)
        task = asyncio.create_task(work)
        if own is None:
            return await task
        done, _ = await asyncio.wait({task}, timeout=GRACE_S)
        if done:
            return task.result()

        async def follow() -> None:
            try:
                outcome = await task
            finally:
                task.cancel()
            if outcome != first:
                await self._say(own, outcome)

        self._spawn(follow())
        return first

    # For the panel.

    async def alert_devices(self) -> list[AlertDevice]:
        """The phones with Home Assistant's app."""
        return await self._alert.devices()

    async def test_alert(self, device: str) -> None:
        await self._alert.test(device)


def _person(arguments: Mapping[str, object]) -> str | None:
    """Who a message or question is for, if somebody was named."""
    person = arguments.get("person")
    return str(person) if person else None


def _what(argument: str, facts: dict[str, Fact], key: str) -> Outcome:
    named = {name: fact for name, fact in facts.items() if name == "room"}
    return Outcome(key=key, facts=named, ask=Ask(argument=argument, words=True))


def _failed(said: Announced | None, named: Mapping[str, Fact]) -> Outcome:
    """Why nothing was said in a room, or in any of several."""
    result = said.result if said is not None else "failed"
    name = {"busy": "busy", "cannot_ask": "cannot_ask"}.get(result, "unavailable")
    facts = {k: f for k, f in named.items() if k == "room"}
    return Outcome(key=f"core.calls.error.{name}", severity="error", facts=facts)
