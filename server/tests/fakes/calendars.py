"""A Home Assistant with calendars, and what is on them."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from functools import cache
from importlib import resources
from itertools import count
from typing import Any, Self, cast
from unittest.mock import ANY

from whenever import Instant, OffsetDateTime, PlainDateTime, ZonedDateTime, patch_current_time

from seneschal.api import (
    DECLINED,
    Ask,
    HomeAssistantError,
    KnownPerson,
    Outcome,
    RequestContext,
)
from seneschal.core.ending import agrees, refuses
from seneschal.core.responder import plain_reply
from seneschal.modules.intent_templates import IntentTemplatesSettings, TemplateIntents
from seneschal.modules.skill_calendar import CalendarSettings, CalendarSkill
from tests.fakes.host import FakeHa, FakeHost
from tests.fakes.house import HALL, Places, settle

type Row = dict[str, Any]

#: What a local calendar can do: add, remove and change.
LOCAL = 7
ZONE = "Europe/London"
#: Twenty past ten on a Wednesday.
NOW = ZonedDateTime(2027, 1, 6, 10, 20, tz=ZONE)
FAMILY, SCHOOL = "calendar.family", "calendar.school"
SAMS, SECRET = "calendar.sam", "calendar.sam_private"


@cache
def sentences() -> TemplateIntents:
    text = resources.files("seneschal.modules.skill_calendar") / "sentences/en.json"
    matcher = TemplateIntents(FakeHost(), IntentTemplatesSettings())
    tools = {tool.id: tool for tool in CalendarSkill.manifest().tools}
    assert matcher.load_sentences({"calendar": {"en": text.read_text()}}, tools) == ()
    return matcher


def event(title: str, start: str, end: str, **more: str) -> Row:
    return {"summary": title, "start": start, "end": end, **more}


_WINDOW = ("start_date_time", "end_date_time")


def _local(written: str) -> str:
    """A date or a time as one that is compared as text, in the household's time."""
    if len(written) == len("2027-01-01"):
        return f"{written}T00:00:00"
    if written[19:] == "":
        return written
    at = OffsetDateTime.parse_iso(written).to_tz(ZONE)  # pyright: ignore[reportUnknownMemberType]
    return at.to_plain().format_iso()


def _zoned(written: str) -> str:
    """As `calendar.get_events` gives a time that was written without its offset."""
    if written[19:]:
        return written
    plain = PlainDateTime.parse_iso(written)
    at = plain.assume_tz(ZONE)  # pyright: ignore[reportUnknownMemberType]
    return at.to_fixed_offset().format_iso()


@dataclass
class Shown:
    """A calendar as Home Assistant shows it."""

    name: str | None
    events: list[Any] = field(default_factory=list[Any])
    features: int | None = LOCAL
    state: str = "off"


def _inside(shown: Shown, first: str, last: str) -> Iterator[object]:
    """What takes place then, and whatever is not written as it should be."""
    for one in shown.events:
        if not isinstance(one, dict):
            yield one
            continue
        row = cast("Row", one)
        start, end = str(row["start"]), str(row["end"])
        if not start[:1].isdigit():
            yield row
        elif first <= _local(start) < last or (_local(start) < last and _local(end) > first):
            yield {**row, "start": _zoned(start), "end": _zoned(end)} if ":" in start else row


class CalendarsHa(FakeHa):
    def __init__(self) -> None:
        super().__init__()
        self.calendars: dict[str, Shown] = {}
        #: The calendars that fail, or with None never answer.
        self.fail: dict[str, Exception | None] = {}
        self._ids = count(1)

    def calendar(self, entity: str, name: str | None, *events: object, **more: Any) -> Shown:
        made = self.calendars[entity] = Shown(name, [*events], **more)
        return made

    @property
    def handlers(self) -> dict[str, Callable[[Row], object]]:
        """What it answers to each command, for a `FakeHomeAssistant`."""
        return {
            "get_states": lambda _message: self.states(),
            "call_service": self._act,
            "calendar/event/create": self._create,
            "calendar/event/delete": self._delete,
        }

    def _create(self, message: Row) -> None:
        shown, given = self.calendars[message["entity_id"]], message["event"]
        assert (shown.features or 0) & 1
        start, end = given["dtstart"], given["dtend"]
        uid = f"u{next(self._ids)}"
        shown.events.append(event(given["summary"], start, end, uid=uid))

    def _delete(self, message: Row) -> None:
        shown = self.calendars[message["entity_id"]]
        assert (shown.features or 0) & 2
        kept = [one for one in shown.events if one.get("uid") != message["uid"]]
        assert len(kept) == len(shown.events) - 1
        shown.events = kept

    async def follow(
        self, handler: Callable[[dict[str, object]], None], type_: str, **payload: object
    ) -> Callable[[], None]:
        stop = await super().follow(handler, type_, **payload)
        assert type_ == "calendar/event/subscribe"
        shown = self.calendars[str(payload["entity_id"])]
        first, last = _local(str(payload["start"])), _local(str(payload["end"]))
        handler({"events": deepcopy(list(_inside(shown, first, last)))})
        return stop

    def on(self, entity: str = FAMILY) -> list[str]:
        """What is on a calendar, with its start."""
        return [f"{one['summary']} @ {one['start']}" for one in self.calendars[entity].events]

    def states(self) -> list[Row]:
        return [
            {
                "entity_id": entity,
                "state": shown.state,
                "attributes": {
                    name: value
                    for name, value in (
                        ("friendly_name", shown.name),
                        ("supported_features", shown.features),
                    )
                    if value is not None
                },
            }
            for entity, shown in self.calendars.items()
        ]

    def _act(self, message: Row) -> object:
        asked = f"{message['domain']}.{message['service']}"
        assert asked == "calendar.get_events", asked
        entity = message["target"]["entity_id"]
        if entity not in self.calendars:
            raise HomeAssistantError("not_found", "Entity not found")
        first, last = (_local(message["service_data"][n]) for n in _WINDOW)
        return {
            "response": {entity: {"events": list(_inside(self.calendars[entity], first, last))}}
        }

    async def command(self, type_: str, **payload: Any) -> object:
        self.sent.append((type_, payload))
        if self.error:
            raise self.error
        if type_ == "call_service" and (entity := payload["target"]["entity_id"]) in self.fail:
            if (error := self.fail[entity]) is not None:
                raise error
            await asyncio.Event().wait()
        return self.handlers[type_](payload)


def home() -> CalendarsHa:
    """A household with its own calendar, the school's, which nobody here can change, and two of
    Sam's, one of them private."""
    ha = CalendarsHa()
    ha.calendar(
        FAMILY,
        "Family",
        event("Bins", "2027-01-06", "2027-01-07"),
        event("Breakfast club", "2027-01-06T08:00:00", "2027-01-06T09:00:00"),
        event("Plumber", "2027-01-06T10:00:00", "2027-01-06T12:00:00"),
        event("Dentist", "2027-01-08T15:00:00", "2027-01-08T16:00:00", location="12 High Street"),
        event("Party", "2027-01-09T22:00:00", "2027-01-10T02:00:00"),
    )
    ha.calendar(
        SCHOOL,
        "School",
        event("School play", "2027-03-04T18:00:00", "2027-03-04T20:00:00"),
        features=0,
    )
    ha.calendar(SAMS, "Sam", event("Swimming", "2027-01-08T18:00:00", "2027-01-08T19:00:00"))
    ha.calendar(
        SECRET, "Sam's own", event("Surprise", "2027-01-09T12:00:00", "2027-01-09T13:00:00")
    )
    return ha


USED = {
    FAMILY: {},
    SCHOOL: {},
    SAMS: {"person": "p1"},
    SECRET: {"person": "p1", "private": True},
}


class Talk:
    """The calendar skill at a time, talked to in words as the core does it. What is said follows
    what was said there before, and may answer a question."""

    def __init__(self, ha: CalendarsHa, now: ZonedDateTime = NOW, **settings: object) -> None:
        self.ha, self.now = ha, now
        self.host = FakeHost()
        self.host.ha, self.host.where = ha, Places()
        self.host.known = [KnownPerson(id="p1", name="Sam"), KnownPerson(id="p2", name="Alex")]
        given = CalendarSettings.model_validate(settings)
        self.skill = CalendarSkill(self.host, given, now=self._instant)
        self._after: dict[str | None, str] = {}
        self._asked: dict[str | None, tuple[str, Mapping[str, Any], Ask]] = {}
        self._turns = count(1)

    def _instant(self) -> Instant:
        return self.now.to_instant()

    async def looked(self) -> Self:
        """Once it has looked which calendars there are, as it does when it starts."""
        await self.skill.start()
        await settle()
        await self.skill.stop()
        return self

    async def outcome(self, text: str, context: RequestContext = HALL) -> Outcome | None:
        """What comes of a sentence; None when it is about no calendar."""
        place = context.device_id or context.conversation_id
        about = {
            "text": text,
            "timezone": self.now.tz_id,
            "after": self._after.get(place),
            "turn": next(self._turns),
        }
        context = context.model_copy(update=about)
        if (asked := self._asked.pop(place, None)) is not None:
            tool, arguments, ask = asked
            if refuses(text, ""):
                self._after[place] = ask.cancelled
                return Outcome(key=ask.cancelled)
            value = text if ask.words else ask.choices.get(text)
            value = ask.yes if ask.yes and agrees(text, "") else value
            if value is not None:
                arguments = {**arguments, ask.argument: value}
                outcome = await self.skill.run(tool, arguments, context)
                if outcome.key != DECLINED:
                    return self._keep(place, tool, arguments, outcome)
        for recognize in (sentences().recognize, sentences().recognize_last):
            for found in recognize(text, context):
                if self.skill.not_for(found.tool_id, found.arguments, context) is not None:
                    continue
                outcome = await self.skill.run(found.tool_id, found.arguments, context)
                if outcome.key != DECLINED:
                    return self._keep(place, found.tool_id, found.arguments, outcome)
        self._after.pop(place, None)
        return None

    def _keep(
        self, place: str | None, tool: str, arguments: Mapping[str, Any], outcome: Outcome
    ) -> Outcome:
        self._after[place] = outcome.key
        if outcome.ask is not None:
            self._asked[place] = tool, arguments, outcome.ask
        return outcome

    async def key(self, text: str, context: RequestContext = HALL) -> str | None:
        """The name of what comes of it."""
        outcome = await self.outcome(text, context)
        return None if outcome is None else outcome.key.removeprefix("core.calendar.")

    async def say(self, text: str, context: RequestContext = HALL) -> str | None:
        """What is answered, without a character; None when it is about no calendar."""
        outcome = await self.outcome(text, context)
        if outcome is None:
            return None
        with patch_current_time(self._instant(), keep_ticking=False):
            return plain_reply(outcome, self.now.tz_id or "UTC")

    async def hold(self, *said: tuple[str, str | None], context: RequestContext = HALL) -> None:
        """Say each of these, and hear what is to come after it; `ANY` where another test says
        what that is."""
        for text, reply in said:
            heard = await self.say(text, context)
            assert (heard is not None) if reply is ANY else heard == reply, f"{text!r}: {heard!r}"
