"""One conversation request, from text to reply (design 3.3, steps 4 to 9).

The router asks the intent module for a match: a matched sentence runs that tool; anything else
goes to Home Assistant's own agent through `skill.homeassistant`. The character's response packs
word the outcome, and the plain responder answers where they have no line. Cues are removed
before the text leaves.

A request may say who is speaking ("it's Sam"): the claim is accepted unless the voice confidently
matched someone else (design 7.3). A tool that needs a person and lacks one makes the core ask
"Who's asking?" and keep the tool call, for one turn, as the conversation's pending question
(design 6.5). "Never mind" and the like end a conversation. Neither a voice nor a claim
authorises anything (ADR-006).
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Iterable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal, Protocol

from opentelemetry import trace
from opentelemetry.trace import StatusCode, Tracer
from pydantic import BaseModel, ConfigDict

from seneschal.api import (
    DECLINED,
    Activity,
    Ask,
    Claim,
    ClaimRecognizer,
    Fact,
    IntentMatch,
    IntentRecognizer,
    LastResortRecognizer,
    ListFact,
    Outcome,
    PersonNeed,
    PersonRef,
    RequestContext,
    Responder,
    Skill,
    TextFact,
    ToolSpec,
    WorldState,
)
from seneschal.core import markup
from seneschal.core.characters import Character
from seneschal.core.ending import ends, without_name
from seneschal.core.feedback import Exchange, place
from seneschal.core.followers import Followers
from seneschal.core.identity import Turn
from seneschal.core.ledger import normalise
from seneschal.core.modules import ModuleHost
from seneschal.core.responder import plain_reply
from seneschal.core.rooms import Area
from seneschal.core.tracing import trace_id_of

log = logging.getLogger(__name__)

DELEGATE_MODULE = "skill.homeassistant"
RESPONDER_MODULE = "responder.templates"
INTENT_MODULE = "intent.templates"
DELEGATE_TOOL = "ha.delegate"
#: The outcome when a request needs a skill or tool the character may not use (design 5.1).
NOT_PERMITTED = "character.not_permitted"
#: Outcomes of Home Assistant's that leave a request to the last-resort tools.
_NOT_HANDLED = {"ha.no_match", "ha.unavailable", NOT_PERMITTED}
#: How long a question waits for its answer (design 6.5).
PENDING_S = 30.0
#: The request being answered, filled in on the way: each request has a context of its own.
_exchange: ContextVar[Exchange] = ContextVar("exchange")


class Speakers(Protocol):
    """Who is speaking (design 7.3): what the core's identity offers a conversation."""

    async def turn(
        self, character_id: str, text: str, conversation_id: str | None, device_id: str | None
    ) -> Turn:
        """The person, from the voice or the conversation; or, during an enrolment through a
        satellite, what to answer instead."""
        ...

    def claim(self, conversation_id: str | None, person: PersonRef) -> None:
        """Keep a claimed person for the conversation's follow-ups."""
        ...

    async def names(self) -> dict[str, str]:
        """Everyone's name by ID."""
        ...

    def ready(self) -> bool:
        """Whether voices can be recognised now."""
        ...


@dataclass(frozen=True)
class _Pending:
    """A tool call waiting for a value the household can give in a word (design 6.5): who is
    speaking, or the room (filled in as the tool's `room` argument)."""

    skill: Skill
    match: IntentMatch
    context: RequestContext
    character_id: str
    at: float
    need: Literal["person", "room", "choice"] = "person"
    #: For `choice`: the question the tool's outcome asked.
    ask: Ask | None = None
    #: What had been heard when the question was asked.
    said: str = ""


#: Words around a room given as an answer ("the kitchen", "in the kitchen"). English, like v1.
_ROOM_LEAD = re.compile(r"^(?:(?:it s|its|it is)\s+)?(?:in\s+)?(?:the\s+)?")
#: An answer that names a room nobody has is at most this many words.
_ROOM_WORDS = 3
#: Words around a choice given as an answer ("the kitchen one", "on the hall display").
_CHOICE_LEAD = re.compile(r"^(?:(?:it s|its|it is)\s+)?(?:(?:on|in)\s+)?(?:the\s+)?")
_CHOICE_TAIL = re.compile(r"\s+(?:one|please)$")


class Reply(BaseModel):
    """What the conversation agent returns to Home Assistant."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str
    continue_conversation: bool = False
    outcome_key: str


class Conversation:
    """Routes a request to a tool, runs it and words the outcome."""

    def __init__(
        self,
        modules: ModuleHost,
        room: Callable[[str | None, str | None], Area | None] = lambda _d, _s: None,
        characters: Callable[[], Iterable[Character]] = tuple,
        *,
        speakers: Speakers | None = None,
        needs: Callable[[], Mapping[str, PersonNeed]] = dict,
        areas: Callable[[], Mapping[str, str]] = dict,
        world: Callable[[str], WorldState | None] = lambda _tz: None,
        clock: Callable[[], float] = time.monotonic,
        tracer: Tracer | None = None,
        portrait: Callable[[str], str | None] = lambda _c: None,
        capture: Callable[[str, str, str], None] = lambda _character, _trace, _text: None,
        meaning: Callable[[str], str | None] = lambda _t: None,
        remember: Callable[[str | None, Exchange], None] = lambda _place, _exchange: None,
    ) -> None:
        self._modules = modules
        #: A character's portrait path for display clients, by its ID.
        self._portrait = portrait
        #: Told each request's character, trace and text, for debug capture (design 13).
        self._capture = capture
        #: What one of the administrator's phrases is treated as; None for anything else.
        self._meaning = meaning
        #: Told each request and its reply, by satellite or chat, so that it can be reported.
        self._remember = remember
        #: Each request is a trace, each step a span (ADR-022 point 1).
        self._tracer: Tracer = tracer if tracer is not None else trace.NoOpTracer()
        self._room = room
        self._characters = characters
        self._speakers = speakers
        #: The administrator's changes to what tools need of a person, by tool ID.
        self._person_needs = needs
        #: Home Assistant's areas' names and aliases, as said in any case, to their IDs, for
        #: answers that give a room.
        self._areas = areas
        #: The world today, in a time zone.
        self._world = world
        self._clock = clock
        #: Questions waiting for their answer, by conversation (or device): one each.
        self._pending: dict[str, _Pending] = {}
        #: Conversations whose last reply kept listening: the character, and when.
        self._listening: dict[str, tuple[str, float]] = {}
        #: Home Assistant's time zone, learnt once connected.
        self.timezone = "UTC"
        #: Requests arriving and answered, for display clients (design 3.3 step 8).
        self.activity = Followers[Activity]()

    async def handle(
        self,
        character: Character,
        text: str,
        *,
        language: str | None,
        conversation_id: str | None,
        device_id: str | None,
        satellite_id: str | None,
    ) -> Reply:
        def event(phase: Literal["thinking", "answered"]) -> Activity:
            return Activity(
                phase=phase,
                character_id=character.id,
                character_name=character.name,
                accent=character.accent,
                portrait=self._portrait(character.id),
                device_id=device_id,
            )

        self.activity.emit(event("thinking"))
        exchange = Exchange(character_id=character.id, text=text)
        entered = _exchange.set(exchange)
        try:
            with self._tracer.start_as_current_span(
                "conversation", attributes={"seneschal.character": character.id}
            ) as span:
                if (trace_id := trace_id_of(span)) is not None:
                    self._capture(character.id, trace_id, text)
                    exchange.trace_id = trace_id
                reply = await self._handle(
                    character,
                    text,
                    language=language,
                    conversation_id=conversation_id,
                    device_id=device_id,
                    satellite_id=satellite_id,
                )
                if reply.continue_conversation and (key := conversation_id or device_id):
                    self._listening[key] = (character.id, self._clock())
                span.set_attribute("seneschal.outcome", reply.outcome_key)
                if reply.outcome_key.startswith("error."):
                    span.set_status(StatusCode.ERROR)
            exchange.reply, exchange.outcome = reply.text, reply.outcome_key
            self._remember(place(device_id, conversation_id), exchange)
        finally:  # a request that fails is over too: no display is left thinking
            _exchange.reset(entered)
            self.activity.emit(event("answered"))
        return reply

    async def _handle(
        self,
        character: Character,
        text: str,
        *,
        language: str | None,
        conversation_id: str | None,
        device_id: str | None,
        satellite_id: str | None,
    ) -> Reply:
        turn = Turn()
        if self._speakers is not None:
            with self._tracer.start_as_current_span("speaker"):
                try:
                    turn = await self._speakers.turn(character.id, text, conversation_id, device_id)
                except Exception:
                    log.exception("the speaker could not be found; treating them as unknown")
        context = RequestContext(
            character_id=character.id,
            language=language or character.language,
            character_name=character.name,
            text=text,
            conversation_id=conversation_id,
            device_id=device_id,
            satellite_id=satellite_id,
            area_id=area.id if (area := self._room(device_id, satellite_id)) else None,
            person=turn.person,
            timezone=self.timezone,
            world=self._world_now(),
        )
        if turn.outcome is not None:
            _exchange.get().request = False
            return self._reply(turn.outcome, context)
        key = conversation_id or device_id
        pending = self._take_pending(key, character.id)
        listening = self._take_listening(key, character.id)
        words = pending is not None and pending.ask is not None and pending.ask.words
        if pending is not None and pending.need == "choice" and not words:
            answered = await self._answer_choice(pending, text)
            if answered is not None:
                return answered
            pending = None
            log.info("a pending question was not answered; routing the request afresh")
        # After the choices, one of which may be such a word.
        if any(
            ends(said, character.name, listening=listening)
            for said in (text, self._meaning(text))
            if said is not None
        ):
            cancelled = pending.ask.cancelled if pending and pending.ask else "ask.cancelled"
            return self._reply(Outcome(key=cancelled), context)
        if pending is not None and words:
            return await self._answer_words(pending, text)
        if pending is not None and pending.need == "room":
            answered = await self._answer_room(pending, text, key)
            if answered is not None:
                return answered
            pending = None
            log.info("a pending question was not answered; routing the request afresh")
        claim = await self._claim(text, context, answer=pending is not None)
        if pending is not None:
            if claim is not None and not claim.text:
                return await self._answer(pending, claim, turn, key)
            log.info("a pending question was not answered; routing the request afresh")
        refused: Outcome | None = None
        if claim is not None and claim.person_id is not None:
            context, refused = await self._apply_claim(claim, turn, context)
            if not claim.text:
                outcome = refused or Outcome(
                    key="person.claimed",
                    facts=_named(context.person),
                    continue_conversation=True,
                )
                return self._reply(outcome, context)
            context = context.model_copy(update={"text": claim.text})
        if (meant := self._meaning(context.text)) is not None:
            context = context.model_copy(update={"text": meant})
        outcome = await self._route(character, context, turn, key)
        return self._reply(outcome, context, before=refused)

    def _world_now(self) -> WorldState | None:
        try:
            return self._world(self.timezone)
        except Exception:
            log.exception("the world's state could not be worked out")
            return None

    def _reply(
        self, outcome: Outcome, context: RequestContext, before: Outcome | None = None
    ) -> Reply:
        if (exchange := _exchange.get(None)) is not None:
            exchange.area_id = context.area_id
            exchange.person_id = context.person.id if context.person else None
        with self._tracer.start_as_current_span(
            "respond", attributes={"seneschal.outcome": outcome.key}
        ):
            # One outcome a display shows is still acknowledged, or the satellite would fall
            # silent; its pack lines say so shortly (docs/modules/surface-ha-satellite.md).
            text = markup.plain(self._words(outcome, context))
            if before is not None:
                text = f"{markup.plain(self._words(before, context))} {text}".strip()
        return Reply(
            text=text,
            continue_conversation=outcome.continue_conversation,
            outcome_key=outcome.key,
        )

    # Saying who you are (design 7.3).

    async def _claim(self, text: str, context: RequestContext, *, answer: bool) -> Claim | None:
        recognizer = self._modules.instance(INTENT_MODULE)
        if self._speakers is None or not isinstance(recognizer, ClaimRecognizer):
            return None
        try:
            people = await self._speakers.names()
            if not people and not answer:
                return None
            return recognizer.claim(text, context, people, answer=answer)
        except Exception:
            log.exception("claims could not be heard; treating the request as it is")
            return None

    async def _apply_claim(
        self, claim: Claim, turn: Turn, context: RequestContext
    ) -> tuple[RequestContext, Outcome | None]:
        """The context with the claimed person; or, when the voice confidently matched someone
        else, the matched person's, and the refusal to say first."""
        assert self._speakers is not None
        assert claim.person_id is not None
        people = await self._speakers.names()
        claimed = PersonRef(id=claim.person_id, name=people[claim.person_id], source="claimed")
        voice = turn.person
        if turn.matched and voice is not None:
            context = context.model_copy(update={"person": voice})
            if voice.id == claimed.id:
                return context, None
            log.info("a claimed name was refused: the voice matched someone else")
            refusal = Outcome(
                key="person.claim_refused",
                severity="warning",
                facts={
                    "person": TextFact(value=voice.name),
                    "claimed": TextFact(value=claimed.name),
                },
            )
            return context, refusal
        self._speakers.claim(context.conversation_id, claimed)
        return context.model_copy(update={"person": claimed}), None

    # Asking back (design 6.5).

    def _take_pending(self, key: str | None, character_id: str) -> _Pending | None:
        """The conversation's question, if one waits: it lasts one turn either way."""
        now = self._clock()
        self._pending = {k: v for k, v in self._pending.items() if now - v.at < PENDING_S}
        if key is None:
            return None
        pending = self._pending.pop(key, None)
        if pending is None or pending.character_id != character_id:
            return None
        return pending

    def _take_listening(self, key: str | None, character_id: str) -> bool:
        """Whether the character's last reply in this conversation kept listening."""
        now = self._clock()
        self._listening = {k: v for k, v in self._listening.items() if now - v[1] < PENDING_S}
        return key is not None and self._listening.pop(key, ("", 0.0))[0] == character_id

    async def _answer(self, pending: _Pending, claim: Claim, turn: Turn, key: str | None) -> Reply:
        """Run the waiting tool call for the person named; a name nobody has gets the tool's
        usual reply for a missing person."""
        context = pending.context
        _answered(pending)
        if claim.person_id is None:
            return self._reply(Outcome(key="person.unknown", severity="warning"), context)
        context, refused = await self._apply_claim(claim, turn, context)
        outcome = await self._call(pending.skill, pending.match, context)
        if outcome.key == DECLINED:
            outcome = Outcome(key="error.internal", severity="error")
        outcome = self._asking(outcome, pending.skill, pending.match, context, key)
        return self._reply(outcome, context, before=refused)

    async def _answer_room(self, pending: _Pending, text: str, key: str | None) -> Reply | None:
        """Run the waiting tool call in the room named; None when the text is not an answer."""
        said = _ROOM_LEAD.sub("", normalise(text))
        areas = {normalise(name): area_id for name, area_id in self._areas().items()}
        area_id = areas.get(said)
        if area_id is None:
            if not said or len(said.split()) > _ROOM_WORDS or said == normalise(text):
                return None
            _answered(pending)
            outcome = Outcome(
                key="room.unknown", severity="warning", facts={"room": TextFact(value=said)}
            )
            return self._reply(outcome, pending.context)
        _answered(pending)
        arguments = {**pending.match.arguments, "room": area_id}
        match = pending.match.model_copy(update={"arguments": arguments})
        outcome = await self._call(pending.skill, match, pending.context)
        if outcome.key in {DECLINED, "ask.room"}:
            outcome = Outcome(key="error.internal", severity="error")
        outcome = self._asking(outcome, pending.skill, match, pending.context, key)
        return self._reply(outcome, pending.context)

    async def _answer_choice(self, pending: _Pending, text: str) -> Reply | None:
        """Run the waiting tool call with the choice named; None when the text names none."""
        ask = pending.ask
        if ask is None:
            return None
        said = _CHOICE_TAIL.sub("", _CHOICE_LEAD.sub("", normalise(text)))
        choices = {
            _CHOICE_TAIL.sub("", _CHOICE_LEAD.sub("", normalise(spoken))): value
            for spoken, value in ask.choices.items()
        }
        value = choices.get(said)
        if value is None:
            return None
        return await self._fill(pending, ask.argument, value)

    async def _answer_words(self, pending: _Pending, text: str) -> Reply:
        """Run the waiting tool call with what was said, whatever it was."""
        assert pending.ask is not None
        return await self._fill(pending, pending.ask.argument, text.strip())

    async def _fill(self, pending: _Pending, argument: str, value: str) -> Reply:
        """Run the waiting tool call with its question answered."""
        _answered(pending)
        arguments = {**pending.match.arguments, argument: value}
        match = pending.match.model_copy(update={"arguments": arguments})
        outcome = await self._call(pending.skill, match, pending.context)
        if outcome.key == DECLINED or outcome.ask is not None:
            outcome = Outcome(key="error.internal", severity="error")
        return self._reply(outcome, pending.context)

    def _needs(
        self,
        spec: ToolSpec | None,
        context: RequestContext,
        turn: Turn,
    ) -> Outcome | None:
        """What to say instead of running a tool that needs a person it lacks; None to run it."""
        if spec is None:
            return None
        need = self._person_needs().get(spec.id, spec.person)
        person = context.person
        if need == "none" or (need == "any" and person is not None):
            return None
        if need == "voice":
            if person is not None and person.source == "voice":
                return None
            if self._speakers is None or not self._speakers.ready():
                return Outcome(key="person.voice_unavailable", severity="warning")
            return Outcome(key="person.unknown", severity="warning")
        if turn.between is not None:
            first, second = turn.between
            return Outcome(
                key="ask.person_between",
                facts={
                    "first": TextFact(value=first.name),
                    "second": TextFact(value=second.name),
                },
                continue_conversation=True,
            )
        return Outcome(key="ask.person", continue_conversation=True)

    def line(self, character: Character, outcome: Outcome) -> str:
        """Plain text for an outcome outside a request, such as the fallback line."""
        context = RequestContext(
            character_id=character.id,
            language=character.language,
            text="",
            timezone=self.timezone,
        )
        return markup.plain(self._words(outcome, context))

    def _words(self, outcome: Outcome, context: RequestContext) -> str:
        responder = self._modules.instance(RESPONDER_MODULE)
        if isinstance(responder, Responder):
            try:
                line = responder.respond(outcome, context)
            except Exception:
                log.exception("the responder failed; using the plain responder")
                line = None
            if line is not None and markup.plain(line):
                return line
        return plain_reply(outcome, context.timezone)

    async def _route(
        self, character: Character, context: RequestContext, turn: Turn, key: str | None
    ) -> Outcome:
        with self._tracer.start_as_current_span("intent") as span:
            call = self._match(context)
            span.set_attribute("seneschal.route", "delegate" if call is None else "tool")
        if call is None:
            return await self._delegate_or_last(character, context)
        return await self._run(call, character, context, turn, key)

    async def _run(
        self,
        call: tuple[Skill, IntentMatch],
        character: Character,
        context: RequestContext,
        turn: Turn,
        key: str | None,
    ) -> Outcome:
        skill, match = call
        owner = self._owner(match.tool_id)
        if not character.permissions.allows(owner, match.tool_id):
            return self._not_permitted(character, owner, match.tool_id)
        instead = self._needs(self._spec(match.tool_id), context, turn)
        if instead is not None and instead.key.startswith("ask."):
            if key is None or self._speakers is None:
                return Outcome(key="person.unknown", severity="warning")
            self._pending[key] = _Pending(
                skill, match, context, character.id, self._clock(), said=_heard()
            )
        if instead is not None:
            return instead
        outcome = await self._call(skill, match, context)
        if outcome.key == DECLINED:
            return await self._delegate_or_last(character, context)
        return self._asking(outcome, skill, match, context, key)

    def _asking(
        self,
        outcome: Outcome,
        skill: Skill,
        match: IntentMatch,
        context: RequestContext,
        key: str | None,
    ) -> Outcome:
        """The outcome, with its question kept when it asks for the room or a choice. An answer
        may bring another question: who is asking, then which room."""
        need: Literal["room", "choice"]
        if outcome.key == "ask.room":
            if key is None:
                return Outcome(key="room.unknown", severity="warning")
            need = "room"
        elif outcome.ask is not None and key is not None:
            need = "choice"
        else:
            return outcome
        self._pending[key] = _Pending(
            skill,
            match,
            context,
            context.character_id,
            self._clock(),
            need=need,
            ask=outcome.ask,
            said=_heard(),
        )
        return outcome.model_copy(update={"continue_conversation": True})

    async def _call(self, skill: Skill, match: IntentMatch, context: RequestContext) -> Outcome:
        if (exchange := _exchange.get(None)) is not None:
            exchange.tool = match.tool_id
        with self._tracer.start_as_current_span(
            "tool",
            attributes={
                "seneschal.tool": match.tool_id,
                "seneschal.module": self._owner(match.tool_id),
            },
        ) as span:
            try:
                outcome = await skill.run(match.tool_id, match.arguments, context)
            except Exception as err:
                log.exception("tool %s failed", match.tool_id)
                span.set_status(StatusCode.ERROR)
                span.set_attribute("error.type", type(err).__qualname__)
                return Outcome(key="error.internal", severity="error")
            span.set_attribute("seneschal.outcome", outcome.key)
            return outcome

    def _spec(self, tool_id: str) -> ToolSpec | None:
        owner = self._modules.tools().get(tool_id)
        return owner[1] if owner else None

    def _owner(self, tool_id: str) -> str:
        owner = self._modules.tools().get(tool_id)
        return owner[0] if owner else ""

    def _not_permitted(self, character: Character, skill: str, tool: str) -> Outcome:
        """The refusal, naming the other characters that may do it, so a pack can send the
        person to one of them."""
        others = [
            c.name
            for c in self._characters()
            if c.id != character.id and c.permissions.allows(skill, tool)
        ]
        facts: dict[str, Fact] = {
            "tool": TextFact(value=tool),
            "skill": TextFact(value=skill),
        }
        if others:
            facts["others"] = ListFact(items=tuple(sorted(others)))
        log.info("character %s may not use %s", character.id, tool)
        return Outcome(key=NOT_PERMITTED, severity="warning", facts=facts)

    async def _delegate_or_last(self, character: Character, context: RequestContext) -> Outcome:
        """Home Assistant's outcome; or, when it did not understand the request or could not be
        asked, that of a last-resort tool whose sentence matches, such as small talk."""
        outcome = await self._delegate(character, context)
        if outcome.key not in _NOT_HANDLED:
            return outcome
        said = context.model_copy(update={"text": without_name(context.text, character.name)})
        call = self._match(said, last=True)
        if call is None:
            return outcome
        skill, match = call
        if not character.permissions.allows(self._owner(match.tool_id), match.tool_id):
            return outcome
        found = await self._call(skill, match, said)
        return outcome if found.key == DECLINED else found

    def _match(
        self, context: RequestContext, *, last: bool = False
    ) -> tuple[Skill, IntentMatch] | None:
        """The skill and tool call a sentence template gives, if any; with `last`, only from
        the last-resort tools'."""
        recognizer = self._modules.instance(INTENT_MODULE)
        if not isinstance(recognizer, IntentRecognizer):
            return None
        if last and not isinstance(recognizer, LastResortRecognizer):
            return None
        try:
            match = (
                recognizer.recognize_last(context.text, context)
                if last and isinstance(recognizer, LastResortRecognizer)
                else recognizer.recognize(context.text, context)
            )
        except Exception:
            log.exception("the intent module failed; delegating")
            return None
        if match is None:
            return None
        owner = self._modules.tools().get(match.tool_id)
        skill = self._modules.instance(owner[0]) if owner else None
        if not isinstance(skill, Skill):
            return None
        return skill, match

    async def _delegate(self, character: Character, context: RequestContext) -> Outcome:
        if not character.permissions.allows(DELEGATE_MODULE, DELEGATE_TOOL):
            return self._not_permitted(character, DELEGATE_MODULE, DELEGATE_TOOL)
        skill = self._modules.instance(DELEGATE_MODULE)
        if not isinstance(skill, Skill):
            return Outcome(key="ha.unavailable", severity="error")
        if (exchange := _exchange.get(None)) is not None:
            exchange.tool = DELEGATE_TOOL
        with self._tracer.start_as_current_span(
            "delegate", attributes={"seneschal.module": DELEGATE_MODULE}
        ) as span:
            try:
                outcome = await skill.run(DELEGATE_TOOL, {"text": context.text}, context)
            except Exception as err:
                log.exception("delegation failed")
                span.set_status(StatusCode.ERROR)
                span.set_attribute("error.type", type(err).__qualname__)
                return Outcome(key="error.internal", severity="error")
            span.set_attribute("seneschal.outcome", outcome.key)
            return outcome


def _named(person: PersonRef | None) -> dict[str, Fact]:
    return {} if person is None else {"person": TextFact(value=person.name)}


def _answered(pending: _Pending) -> None:
    """Note that the request answers a question, and which request led to it."""
    if (exchange := _exchange.get(None)) is not None:
        exchange.first = pending.said


def _heard() -> str:
    exchange = _exchange.get(None)
    return "" if exchange is None else exchange.heard
