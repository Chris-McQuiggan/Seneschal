"""One conversation request, from text to reply (design 3.3, steps 4 to 9).

The router asks the intent module which tools the request's words match, and tries them in turn,
best first: a tool may find that the request is not for it and pass it on. What no tool answers
goes to Home Assistant's own agent through `core.skill.homeassistant`. The character's response
packs word the outcome, and the plain responder answers where they have no line. Cues are removed
before the text leaves.

A request may say who is speaking ("it's Sam"): the claim is accepted unless the voice confidently
matched someone else (design 7.3). A tool that needs a person and lacks one makes the core ask
"Who's asking?" and keep the tool call, for one turn, as the conversation's pending question
(design 6.5). "Never mind" and the like end a conversation, and "say that again" repeats the last
reply. Several requests in one sentence are answered one after another (`several`). After any other
reply the satellite may listen for more (`Listening`), and what nobody
understands then was not said to the character.
Neither a voice nor a claim authorises anything (ADR-006).
"""

from __future__ import annotations

import itertools
import logging
import re
import time
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Literal, NamedTuple, Protocol

from opentelemetry import trace
from opentelemetry.trace import StatusCode, Tracer
from pydantic import BaseModel, ConfigDict

from seneschal.api import (
    DECLINED,
    Activity,
    Ask,
    Carried,
    Claim,
    ClaimRecognizer,
    Fact,
    HomeAssistantError,
    HomeAssistantUnavailable,
    IntentMatch,
    IntentRecognizer,
    LastResortRecognizer,
    ListFact,
    Outcome,
    OwnSentences,
    PersonNeed,
    PersonRef,
    Rehearsing,
    RequestContext,
    Responder,
    Rewording,
    SatellitePlace,
    SelectiveTools,
    Separating,
    Skill,
    Standing,
    TextFact,
    ToolSpec,
    WorldState,
    without_politeness,
)
from seneschal.api.politeness import politeness_before
from seneschal.core import markup, several
from seneschal.core.answering import Pictures
from seneschal.core.characters import Character
from seneschal.core.ending import (
    agrees,
    asks_again,
    called,
    ends,
    hushes,
    only_called,
    refuses,
    undoes,
    without_name,
    woken_by,
)
from seneschal.core.feedback import Exchange, place
from seneschal.core.followers import Followers
from seneschal.core.identity import Turn
from seneschal.core.ledger import normalise
from seneschal.core.listening import WAIT_S, Listening, Why
from seneschal.core.modules import ModuleHost
from seneschal.core.reasons import explains, is_how_it_is, without_reason
from seneschal.core.responder import has_words, plain_reply
from seneschal.core.rooms import Area
from seneschal.core.several import Call, Reading
from seneschal.core.tracing import trace_id_of

log = logging.getLogger(__name__)

DELEGATE_MODULE = "core.skill.homeassistant"
RESPONDER_MODULE = "core.responder.templates"
INTENT_MODULE = "core.intent.templates"
DELEGATE_TOOL = "core.ha.delegate"
#: The outcome when a request needs a skill or tool the character may not use (design 5.1).
NOT_PERMITTED = "core.character.not_permitted"
#: What becomes of words said to someone else while the satellite listened for more.
OVERHEARD = "core.conversation.overheard"
#: The last reply, said again.
AGAIN = "core.conversation.again"
#: Home Assistant did not understand a request, or could not be trusted to: each reason has a key
#: below this one.
NO_MATCH = "core.ha.no_match"
#: It understood one, and has nothing by that name.
NOTHING_THERE = "core.ha.error.no_valid_targets"
#: The answers to a question for it begin so.
ANSWERS = "core.ha.query_answer"
#: Some of what was asked was done, and some not.
PARTLY_DONE = "core.ha.partly_done"
#: What Home Assistant is to do after a while, and that it cannot be told not to.
LEFT_FOR_LATER = "core.ha.done.later"
ON_ITS_WAY = "core.ha.error.on_its_way"
#: Outcomes of Home Assistant's that leave a request to the sentences that are tried last.
_NOT_HANDLED = {NO_MATCH, NOTHING_THERE, "core.ha.unavailable", NOT_PERMITTED}
#: Those after which a tool that passed the request on says why: Home Assistant did not
#: understand it either, or has nothing it could be about.
_NOT_UNDERSTOOD = {NO_MATCH, NOTHING_THERE, NOT_PERMITTED}
#: Those after which a request is tried again without the name of whom it is for.
_NOT_FOLLOWED = {NO_MATCH, NOTHING_THERE}
#: Those that people say to each other as well: "are you coming tomorrow?".
_UNHEARD = {NO_MATCH, f"{NO_MATCH}.question", f"{NO_MATCH}.now_only"}
#: How long a question waits for its answer (design 6.5).
PENDING_S = 30.0
#: How long a reply can be said again (design 6.5).
AGAIN_S = 300.0
#: How long "it" is what the last reply was about.
AFTER_S = 60.0
#: What a sentence in a reply may end with.
_ENDS_A_SENTENCE = (".", "!", "?", "\u2026", ".\u201d", "!\u201d", "?\u201d", '."', '!"', '?"')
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


type _ToolCall = tuple[Skill, IntentMatch]


@dataclass(frozen=True)
class _Request:
    """A request on its way to a reply."""

    character: Character
    context: RequestContext
    turn: Turn
    #: What its follow-ups are known by: the conversation, else the device.
    key: str | None
    #: What its parts mean, if it is several in one.
    reading: Reading
    #: The answer to "which room?", which is for the others in that sentence as well; and whether
    #: the one to "who's asking?" was a name that nobody has, so that it is not asked again.
    room: str | None = None
    nobody: bool = False


@dataclass(frozen=True)
class _Pending:
    """A request waiting for a value the household can give in a word (design 6.5): who is
    speaking, the room (filled in as the tool's `room` argument), or which of several things."""

    request: _Request
    #: The tool call that asked, then the others the request matched, which are next in turn.
    calls: tuple[_ToolCall, ...]
    at: float
    need: Literal["person", "room", "choice"] = "person"
    #: For `choice`: the question the tool's outcome asked.
    ask: Ask | None = None
    #: What had been heard when the question was asked.
    said: str = ""
    #: Requests that were said along with it and have questions too, which are next.
    later: tuple[str, ...] = ()


class _Answer(NamedTuple):
    """What came of a request, or of each of several in one sentence."""

    #: In the order to say them.
    outcomes: tuple[Outcome, ...]
    context: RequestContext


class _Turns:
    """What came of requests that are answered one after another. Only one question can wait for
    its answer, and it is said last: a request that has another waits until that is answered."""

    def __init__(self, pending: dict[str, _Pending], key: str | None) -> None:
        self._pending = pending
        self._key = key
        self._done: list[Outcome] = []
        #: What was only said beside the requests, and is for nobody: "I opened the garage door".
        self._told: list[Outcome] = []
        self._question: tuple[Outcome, _Pending] | None = None
        self._later: list[str] = []
        #: The tools that these outcomes are from.
        self.tools: list[str | None] = []

    def add(self, text: str, outcome: Outcome) -> None:
        """What came of the request that was just run."""
        asked = self._pending.pop(self._key, None) if self._key is not None else None
        self.tools.append(_noted_tool())
        if asked is None and not_followed(outcome) and explains(text):
            self._told.append(outcome)
        elif asked is None:
            if outcome.severity == "info" or outcome not in self._done:  # "I can't" is said once
                self._done.append(outcome)
        elif self._question is None:
            self._question = outcome, asked
        else:
            self._later.append(text)

    def wait(self, texts: Iterable[str]) -> None:
        """These are next once the question is answered."""
        self._later += texts

    @property
    def asks(self) -> bool:
        return self._question is not None

    @property
    def last(self) -> Outcome | None:
        """What was last done."""
        return self._done[-1] if self._done else None

    def answer(self, context: RequestContext) -> _Answer:
        """What to say of them all, whose question waits from now on."""
        done = [o for o in self._done if o.key != NO_MATCH]
        if len(done) < len(self._done):
            # Which of them was not followed does not show from the line for a single request.
            rest = Outcome(key=PARTLY_DONE, severity="warning") if done else self._done[0]
            done.append(rest)
        if not done and self._question is None:
            done = self._told[:1]
        if self._question is not None and self._key is not None:
            outcome, asked = self._question
            self._pending[self._key] = replace(asked, later=(*self._later,))
            done.append(outcome)
        return _Answer((*done,), context)


#: Words around a room given as an answer ("the kitchen", "in the kitchen"). English, like v1.
_ROOM_LEAD = re.compile(r"^(?:(?:it s|its|it is)\s+)?(?:in\s+)?(?:the\s+)?")
#: An answer that names a room nobody has is at most this many words.
_ROOM_WORDS = 3
#: Words around a choice given as an answer ("the kitchen one", "on the hall display").
_CHOICE_LEAD = re.compile(
    r"^(?:(?:it s|its|it is|i mean|i meant|i want|i d like)\s+)?(?:(?:on|in)\s+)?(?:the\s+)?"
)
_CHOICE_TAIL = re.compile(r"(?:\s+ones?)?(?:\s+please)?$")
#: What may come before those: "no, just the kitchen", "um, try the study". Left out only when that
#: names one choice.
_CHOICE_BEFORE = re.compile(
    r"^(?:(?:no|yes|yeah|yep|ok|okay|oh|um|uh|er|well|actually|maybe|perhaps|just|only|let s"
    r"|try|use|pick|choose|take|go (?:for|with)|make it|say (?:it|that)|play|open|show(?: me)?"
    r"|tell(?: them)?|ask)\s+)+"
)
#: What people call what they choose: "the second video". Left out of a choice and an answer
#: only when that does not make two choices the same.
_CHOICE_THING = re.compile(
    r"(?:\s+(?:ones?|video|clip|film|movie|song|track|tune|album|playlist|recipe|result|book|episode"
    r"|photo|picture|list|link|page|station|channel|show|app|option|item))?(?:\s+please)?$"
)
#: The fewest letters that count as a part of a choice's name ("veg", for "Veg curry").
_CHOICE_PART = 3


class Reply(BaseModel):
    """What the conversation agent returns to Home Assistant."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str
    #: The picture of the character that suits it, for displays; None for no particular one.
    mood: str | None = None
    continue_conversation: bool = False
    #: The satellite keeps listening only in case there is more: the reply asks nothing.
    more: bool = False
    outcome_key: str


class Line(NamedTuple):
    """Words as they are spoken, and the mood of them (`Reply.mood`)."""

    text: str
    mood: str | None = None


@dataclass(frozen=True)
class _Said:
    """What was last said on a satellite or in a chat, kept a while so that it can be said again."""

    where: str
    reply: Reply
    #: Whose reply it was; None for an announcement, which anyone there may be asked for.
    character_id: str | None
    at: float
    #: What waits for an answer, if the reply asks something.
    pending: _Pending | None
    #: Whom it is for, if its tool needs to know who is speaking.
    person_id: str | None
    #: The entities that it was about.
    about: tuple[str, ...] = ()

    def rather_than(self, tool_id: str) -> bool:
        """Whether "read that again" means this reply and not what a tool can read out: it asks
        something, or was of the same kind, such as a recipe's ingredients and not its step."""
        return self.pending is not None or _kind(self.reply.outcome_key) == _kind(tool_id)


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
        floors: Callable[[], Mapping[str, str]] = dict,
        world: Callable[[str], WorldState | None] = lambda _tz: None,
        clock: Callable[[], float] = time.monotonic,
        tracer: Tracer | None = None,
        pictures: Callable[[str], Pictures] = lambda _c: Pictures(),
        capture: Callable[[str, str, str], None] = lambda _character, _trace, _text: None,
        meaning: Callable[[str], str | None] = lambda _t: None,
        remember: Callable[[str | None, Exchange], None] = lambda _place, _exchange: None,
        listening: Listening | None = None,
        wake_words: Callable[[str], Iterable[str]] = lambda _device: (),
    ) -> None:
        self._modules = modules
        #: A character's pictures for display clients, by its ID.
        self._pictures = pictures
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
        #: Its floors' likewise.
        self._floors = floors
        #: The world today, in a time zone.
        self._world = world
        self._clock = clock
        #: Questions waiting for their answer, by conversation (or device): one each.
        self._pending: dict[str, _Pending] = {}
        #: The last replies, by satellite or chat.
        self._said: dict[str, _Said] = {}
        #: Which satellites listen for more, and whether a request came from one that did.
        self._listening = listening if listening is not None else Listening(clock=clock)
        #: A satellite's wake words, as Home Assistant lists them.
        self._wake_words = wake_words
        #: Home Assistant's time zone, learnt once connected.
        self.timezone = "UTC"
        #: Requests arriving and answered, for display clients (design 3.3 step 8).
        self.activity = Followers[Activity]()
        self._turns = itertools.count(1)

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
        number = next(self._turns)

        def event(phase: Literal["thinking", "answered"], said: str) -> Activity:
            return self._event(phase, character, device_id, number).model_copy(
                update={
                    "text": said,
                    "mood": reply.mood if reply is not None else None,
                    "listening": reply is not None and reply.continue_conversation,
                    "wait_s": WAIT_S if reply is not None and reply.more else None,
                }
            )

        reply: Reply | None = None
        self.activity.emit(event("thinking", text))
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
                    number=number,
                )
                if reply.continue_conversation and (key := conversation_id or device_id):
                    unheard = reply.more and _among(reply.outcome_key, _NOT_FOLLOWED)
                    why: Why = "again" if unheard else "more" if reply.more else "asked"
                    self._listening.tell(key, character.id, device_id, why)
                span.set_attribute("seneschal.outcome", reply.outcome_key)
                if reply.outcome_key.startswith("core.error."):
                    span.set_status(StatusCode.ERROR)
            exchange.reply, exchange.outcome = reply.text, reply.outcome_key
            self._remember(place(device_id, conversation_id), exchange)
            self._keep(reply, exchange, device_id, conversation_id)
            return reply
        finally:  # a request that fails is over too: no display is left thinking
            _exchange.reset(entered)
            self.activity.emit(event("answered", reply.text if reply is not None else ""))

    def _event(
        self,
        phase: Literal["thinking", "answered", "announcing"],
        character: Character,
        device_id: str | None,
        turn: int,
    ) -> Activity:
        pictures = self._pictures(character.id)
        return Activity(
            phase=phase,
            character_id=character.id,
            character_name=character.name,
            accent=character.accent,
            portrait=pictures.portrait,
            portraits=dict(pictures.portraits),
            device_id=device_id,
            turn=turn,
        )

    async def _handle(
        self,
        character: Character,
        text: str,
        *,
        language: str | None,
        conversation_id: str | None,
        device_id: str | None,
        satellite_id: str | None,
        number: int,
    ) -> Reply:
        turn = Turn()
        if self._speakers is not None:
            with self._tracer.start_as_current_span("speaker"):
                try:
                    turn = await self._speakers.turn(character.id, text, conversation_id, device_id)
                except Exception:
                    log.exception("the speaker could not be found; treating them as unknown")
        heard = text
        text = self._uncalled(text, character, device_id)
        recent = self._recent(place(device_id, conversation_id))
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
            after=recent.reply.outcome_key if recent else None,
            about=recent.about if recent else (),
            turn=number,
        )
        key = conversation_id or device_id
        reading = self._reading(context)
        asked = _Request(character, context, turn, key, reading)
        if (urgent := await self._urgent(asked)) is not None:
            return self._say(urgent)
        if turn.outcome is not None:
            _exchange.get().request = False
            return self._reply(turn.outcome, context)
        pending = self._take_pending(key, character, turn)
        listening = self._listening.take(key, character.id)
        ask = pending.ask if pending is not None else None
        if (
            pending is not None
            and ask is not None
            and (value := self._answer_to(ask, asked))
            and (filled := await self._fill(pending, ask.argument, value)) is not None
        ):
            return filled
        # After the choices, one of which may be such a word; before what else could be an answer.
        about = await self._about_itself(asked, pending, listening=listening is not None)
        if about is not None:
            return about
        if pending is not None and (filled := await self._with_answer(pending, asked)) is not None:
            return filled
        asked_who = pending is not None and pending.need == "person"
        claim = await self._claim(text, context, answer=asked_who)
        if pending is not None:
            if asked_who and claim is not None and not claim.text:
                return await self._answer(pending, claim)
            log.info("a pending question was not answered; routing the request afresh")
        refused: Outcome | None = None
        if claim is not None and claim.person_id is not None:
            context, refused = await self._apply_claim(claim, turn, context)
            if not claim.text:
                outcome = refused or Outcome(
                    key="core.person.claimed",
                    facts=_named(context.person),
                    continue_conversation=True,
                )
                return self._reply(outcome, context)
            context = context.model_copy(update={"text": claim.text})
        if (meant := self._meaning(context.text)) is not None:
            context = context.model_copy(update={"text": meant})
        if is_last := (rest := several.without_end(context.text)) is not None:
            context = context.model_copy(update={"text": rest})
        answer = await self._answer_named(_Request(character, context, turn, key, reading))
        by_name = heard != text or self._nameless(text, character) != text
        unheard = all(map(_unheard, answer.outcomes))
        if listening == "more" and claim is None and not by_name and unheard:
            log.info("nothing took what was said while listening for more; saying nothing")
            _exchange.get().request = False
            return Reply(text="", outcome_key=OVERHEARD)
        # "That's all", or what may be a television.
        over = is_last or (listening == "again" and all(map(not_followed, answer.outcomes)))
        return self._say(answer, refused, over=over)

    async def _urgent(self, request: _Request) -> _Answer | None:
        """What came of a request for a tool for emergencies: before any waiting question, and
        whatever the character may do. None for any other request, and when the tool declines. It
        may be a part of what was said: what else that asks for comes after it, and nothing is said
        of what is not followed."""
        if not (always := self._emergencies()):
            return None
        plain = self._nameless(request.context.text, request.character)
        for text in dict.fromkeys(t for t in (plain, self._meaning(plain)) if t is not None):
            if (outcome := await self._alarm(text, request)) is not None:
                return _Answer((outcome,), request.context)
            turns, done = _Turns(self._pending, request.key), list[several.Span]()
            for start, end in several.urgent(text, request.reading, always):
                if (outcome := await self._alarm(text[start:end], request)) is not None:
                    turns.add(text[start:end], outcome)
                    done.append((start, end))
            if not done:
                continue
            rest = several.without(text, done)
            for part in await several.understood(rest, request.reading) if rest else ():
                outcome = await self._alone(part, request, turns.last)
                if not (_unheard(outcome) or not_followed(outcome)):
                    turns.add(part, outcome)
            return turns.answer(request.context)
        return None

    def _emergencies(self) -> set[str]:
        """The tools for emergencies."""
        return {spec.id for _module, spec in self._modules.tools().values() if spec.always}

    async def _alarm(self, text: str, request: _Request) -> Outcome | None:
        """The outcome of the tool for emergencies that takes a text; None when none does."""
        for skill, match in self._matches(request.context.model_copy(update={"text": text})):
            if not self._always(match.tool_id):
                continue
            outcome = await self._call(skill, match, request.context)
            if outcome.key == DECLINED:
                continue
            if request.key is not None:
                self._pending.pop(request.key, None)
                self._listening.take(request.key, request.character.id)
            return self._asking(outcome, ((skill, match),), request)
        return None

    def _said_as(self, text: str) -> tuple[str, ...]:
        """A text, and what the administrator says that it means."""
        meant = self._meaning(text)
        return (text,) if meant is None else (text, meant)

    def _answer_to(self, ask: Ask, request: _Request) -> str | None:
        """The value of the choice a request names, or of a plain yes; None when it is neither."""
        text, name = request.context.text, request.character.name
        value = _chosen(ask, text)
        if value is None and any(agrees(words, name) for words in self._said_as(text)):
            return ask.yes
        return value

    async def _with_answer(self, pending: _Pending, request: _Request) -> Reply | None:
        """The reply to what a question waits for, and to the requests that come after it: "ten
        minutes, and turn off the lights". None when it is no answer."""
        ask, context, more = pending.ask, request.context, None
        if not self._own_words(pending):
            plain = (self._plainly(request) or context).text
            # A "yes" before the rest is the answer, and no politeness.
            text = plain if context.text.startswith(plain) else context.text
            more = await several.after_answer(text, request.reading)
        for said, later in filter(None, (more, (context.text, ()))):
            waits = replace(pending, later=(*later, *pending.later))
            filled: Reply | None = None
            if pending.need == "room":
                filled = await self._answer_room(waits, said)
            elif ask is not None:
                alone = replace(request, context=context.model_copy(update={"text": said}))
                named = self._answer_to(ask, alone) or _chosen(ask, said, part=True)
                if (value := said.strip() if ask.words else named) is not None:
                    filled = await self._fill(waits, ask.argument, value)
            if filled is not None:
                return filled
        return None

    # What someone says about the conversation itself (design 6.5).

    async def _about_itself(
        self, request: _Request, pending: _Pending | None, *, listening: bool
    ) -> Reply | None:
        """The reply to words that end the conversation or ask to hear the last reply again, or
        to a phrase of the administrator's that means such words; None for any other. While a
        question is `pending`, "cancel that" is for the question."""
        ask = pending.ask if pending is not None else None
        ways, name = self._said_as(request.context.text), request.character.name
        meant = ways[-1]
        request = replace(request, context=request.context.model_copy(update={"text": meant}))
        refused = ask is not None and ask.yes is not None and any(refuses(w, name) for w in ways)
        cancelled = Outcome(key=ask.cancelled if ask else "core.ask.cancelled", ends=True)
        later = pending is None and request.context.after in {LEFT_FOR_LATER, ON_ITS_WAY}
        if later and any(undoes(words, name) for words in ways):
            # Home Assistant has no way to take it back, so "very well" would not be true.
            done = await self._silence(request) or await self._undone(request)
            on_its_way = Outcome(key=ON_ITS_WAY, severity="warning")
            return self._reply(done or on_its_way, request.context)
        if refused or any(ends(words, name, listening=listening) for words in ways):
            # Something may be sounding meanwhile: "stop" is for the timer that rings first.
            done = await self._silence(request)
            if done is None and pending is None and any(undoes(words, name) for words in ways):
                done = await self._undone(request)
            return self._reply(done or cancelled, request.context)
        if not self._own_words(pending) and several.taken_back(meant, request.reading):
            return self._reply(cancelled, request.context)
        if (again := asks_again(meant, name)) is not None:
            return await self._again(request, read=again == "read")
        # Where any words are the answer, those that end a sound still do.
        quiet = await self._silence(request) if ask is not None and ask.words else None
        return None if quiet is None else self._reply(quiet, request.context)

    def _keep(
        self, reply: Reply, exchange: Exchange, device_id: str | None, conversation_id: str | None
    ) -> None:
        """Keep a reply, with the question it asks, for five minutes after it was last said, or
        until another is said there."""
        self.forget_old()
        where, key = place(device_id, conversation_id), conversation_id or device_id
        if where is None or key is None or not reply.text or reply.outcome_key == AGAIN:
            return
        self._said[where] = _Said(
            where,
            reply.model_copy(update={"mood": None}),  # which is for the first time it is said
            exchange.character_id,
            self._clock(),
            self._pending.get(key),
            exchange.person_id if self._is_personal(exchange.tool) else None,
            exchange.about,
        )

    def _is_personal(self, tool_id: str | None) -> bool:
        spec = self._spec(tool_id) if tool_id is not None else None
        return spec is not None and self._need(spec) != "none"

    def announcing(self, device_id: str, character: Character, line: Line) -> None:
        """Say that a character is about to speak on a satellite where nobody had asked for it."""
        event = self._event("announcing", character, device_id, next(self._turns))
        self.activity.emit(event.model_copy(update={"mood": line.mood}))

    def announced(self, device_id: str, outcome: Outcome, text: str) -> None:
        """Keep what was said on a satellite where nobody had asked for it, as a reply is kept:
        whoever did not catch it says "say that again" there."""
        reply = Reply(text=text, outcome_key=outcome.key)
        self._said[device_id] = _Said(device_id, reply, None, self._clock(), None, None)

    def _recent(self, where: str | None) -> _Said | None:
        """What was last said on a satellite or in a chat; None when that was too long ago for
        "it" to be about it."""
        said = self._said.get(where or "")
        if said is None or self._clock() - said.at >= AFTER_S:
            return None
        return said

    def forget_old(self) -> None:
        """Drop the replies that are too old to be said again."""
        now = self._clock()
        self._said = {k: s for k, s in self._said.items() if now - s.at < AGAIN_S}

    async def _again(self, request: _Request, *, read: bool) -> Reply:
        """The last reply again. With none, a tool may still have something to say again, such as
        the step of the recipe that a display has open; nobody else is asked. What is to be *read*
        again may be the tool's before the last reply, as when a timer was set since."""
        said, calls = self._last_said(request.context), self._matches(request.context)
        if said is not None and (not read or not calls or said.rather_than(calls[0][1].tool_id)):
            return self._say_again(said, request)
        tried = await self._try(calls, request)
        if tried is not None and not tried[1].yields and tried[1].key != NOT_PERMITTED:
            _note_tool(tried[0])
            return self._reply(tried[1], request.context)
        if said is not None:
            return self._say_again(said, request)
        nothing = Outcome(key="core.ask.nothing_again", severity="warning")
        return self._reply(nothing, request.context)

    def _last_said(self, context: RequestContext) -> _Said | None:
        """The character's last reply here; None when there is none, or it was for somebody
        else."""
        self.forget_old()
        said = self._said.get(place(context.device_id, context.conversation_id) or "")
        if said is None or said.character_id not in {None, context.character_id}:
            return None
        person = context.person.id if context.person is not None else None
        return said if said.person_id is None or said.person_id == person else None

    def _say_again(self, said: _Said, request: _Request) -> Reply:
        """A reply again; what it asks waits for its answer again."""
        context, key, now = request.context, request.key, self._clock()
        _exchange.get().request = False  # "that's wrong" is still about the request before
        self._said[said.where] = replace(said, at=now)
        if said.pending is not None and key is not None:
            self._pending[key] = replace(said.pending, at=now)
        asks = said.reply.continue_conversation and not said.reply.more
        more = said.reply.more and self._listening.keeps(context.device_id)
        return said.reply.model_copy(
            update={"continue_conversation": asks or more, "more": more, "outcome_key": AGAIN}
        )

    async def _answer_named(self, request: _Request) -> _Answer:
        """What came of what was said: of each request in it, or of it as one."""
        context = request.context
        for text in dict.fromkeys((context.text, self._nameless(context.text, request.character))):
            said = context.model_copy(update={"text": text})
            if parts := await self.requests(said, request.reading):
                log.info("one sentence with %d requests", len(parts))
                turns = _Turns(self._pending, request.key)
                return await self._in_turn(parts, request, turns)
        outcome, context = await self._answer_one(request)
        return _Answer((outcome,), context)

    # Several requests in one sentence.

    def is_taken_back(self, context: RequestContext) -> bool:
        """Whether what was said ends with words that take it back: "oh, never mind"."""
        return several.taken_back(context.text, self._reading(context))

    def _own_words(self, pending: _Pending | None) -> bool:
        """Whether a question waits for somebody's own words, such as those of a message."""
        if pending is None or pending.ask is None:
            return False
        spec = self._spec(pending.calls[0][1].tool_id)
        return spec is not None and pending.ask.argument in spec.verbatim

    async def requests(
        self, context: RequestContext, reading: Reading | None = None
    ) -> tuple[str, ...]:
        """The requests in what was said, each as it would be said alone (`several`); empty when
        that is one. Nothing is run. A sentence that an administrator wrote in Home Assistant is
        always one."""
        said, reading = context.text, reading or self._reading(context)
        polite = politeness_before(said, "en")  # English, like v1
        parts = await several.requests(without_politeness(said, "en"), reading, polite=polite)
        places = (*self._areas(), *self._floors())
        if any(is_how_it_is(part, places) for part in parts):
            # "It's too dark in here" is a request alone, and beside "turn on the lights" is why.
            plain = self._reasonless(said)
            if plain != said:
                bare = context.model_copy(update={"text": plain})
                return await self.requests(bare, reading) or (plain,)
        if parts:
            for text in {said, self.plainly(said) or said}:
                if await self._written(context.model_copy(update={"text": text})):
                    return ()
        return parts

    async def taken_apart(self, context: RequestContext) -> tuple[str, ...]:
        """The same for the panel, with what is for an emergency first, as it is answered."""
        reading, said = self._reading(context), context.text
        always = self._emergencies()
        if any(call.tool in always for call in reading.calls(said)):
            return ()
        if not (urgent := several.urgent(said, reading, always)):
            return await self.requests(context, reading)
        first = (said[start:end] for start, end in urgent)
        rest = several.without(said, urgent)
        return (*first, *(await several.understood(rest, reading) if rest else ()))

    async def _in_turn(self, texts: Iterable[str], request: _Request, turns: _Turns) -> _Answer:
        """Answer requests one after another, each as if it had been said alone."""
        for text in texts:
            turns.add(text, await self._alone(text, request, turns.last))
        _note_tool(next(filter(self._is_personal, turns.tools), turns.tools[-1]))
        return turns.answer(request.context)

    async def _alone(self, text: str, request: _Request, after: Outcome | None) -> Outcome:
        """The outcome of one of the requests in a sentence, `after` that of the one before."""
        update: dict[str, object] = {"text": text}
        if after is not None:
            update |= {"after": after.key, "about": after.about}
        context = request.context.model_copy(update=update)
        outcome, _ = await self._answer_one(replace(request, context=context))
        return outcome

    async def _go_on(self, pending: _Pending, outcome: Outcome, request: _Request) -> _Answer:
        """What came of a request whose question was answered, and of those that waited for
        that."""
        if not pending.later:
            return _Answer((outcome,), request.context)
        turns = _Turns(self._pending, request.key)
        turns.add(request.context.text, outcome)
        if not turns.asks:
            return await self._in_turn(pending.later, request, turns)
        turns.wait(pending.later)
        return turns.answer(request.context)

    def _reading(self, context: RequestContext) -> Reading:
        """What the parts of a request mean to the tools here and to Home Assistant."""
        skill = self._modules.instance(DELEGATE_MODULE)
        awake = self._wake_words(context.device_id) if context.device_id is not None else ()
        names = {
            *(character.name for character in self._characters()),
            *(woken_by(word) for word in awake),
        }

        def calls(text: str, last: bool) -> tuple[Call, ...]:
            asked = context.model_copy(update={"text": text})
            return tuple(
                Call(match.tool_id, match.arguments, spec.verbatim)
                for _, match in self._matches(asked, last=last)
                if (spec := self._spec(match.tool_id)) is not None
            )

        async def standing(text: str) -> Standing:
            if not isinstance(skill, Separating):
                return "no"
            try:
                return await skill.standing(text, context.model_copy(update={"text": text}))
            except (HomeAssistantError, HomeAssistantUnavailable, TimeoutError):
                return "no"
            except Exception:
                log.exception("could not tell whether a part of a request is one")
                return "no"

        async def followed(text: str) -> bool:
            if not isinstance(skill, Rehearsing):
                return False
            try:
                comes = await skill.rehearse(text, context.model_copy(update={"text": text}))
            except (HomeAssistantError, HomeAssistantUnavailable, TimeoutError):
                return False
            except Exception:
                log.exception("could not tell what would come of a part of a request")
                return False
            return all(isinstance(one, str) or one.severity == "error" for one in comes)

        return Reading(
            calls=calls,
            meaning=self._meaning,
            plain=self._reasonless,
            called=lambda text: any(only_called(text, name) for name in names),
            standing=standing,
            followed=followed,
        )

    @staticmethod
    def _declined(instead: Outcome | None) -> bool:
        """Whether a skill says that a request is not for its tool, and no more."""
        return instead is not None and instead.key == DECLINED

    # One request.

    async def _answer_one(self, request: _Request) -> tuple[Outcome, RequestContext]:
        """The outcome of a request, and the request as it was understood: without the name of whom
        it is for, when nobody understands it with that ("turn on the lights Isabeau"), and then
        without the politeness and the reason that it came with ("it's dark in here, turn on the
        lights"). Not before: "play Isabeau" may be a song. Nor when the outcome says why it was not
        followed: "can I open the door?" is no request to open it. A name alone is answered by
        asking what is wanted."""
        context = request.context
        asked = self._plainly(request)
        if asked is not None and not self._matches(context) and self._matches(asked):
            # A tool here takes it so, which Home Assistant would otherwise guess at.
            request, asked = replace(request, context=asked), None
        outcome, context = await self._answer_called(request)
        if asked is not None and not_followed(outcome) and not says_why(outcome):
            outcome, context = await self._answer_called(replace(request, context=asked))
        names = self._names(request.character, context.device_id)
        if not_followed(outcome) and any(only_called(context.text, n) for n in names):
            outcome = Outcome(key="core.ask.called", continue_conversation=True)
        return outcome, context

    async def _answer_called(self, request: _Request) -> tuple[Outcome, RequestContext]:
        """The same with the name of whom it is for, and without it once that is not followed."""
        context = request.context
        bare = context.model_copy(update={"text": self._nameless(context.text, request.character)})
        if bare != context and not self._matches(bare):
            # No tool here takes it without the name either, so Home Assistant may be asked both.
            both = context.model_copy(update={"nameless": bare.text})
            request = replace(request, context=both)
        outcome = await self._answer_request(request)
        if not_followed(outcome) and bare != context:
            context = bare
            outcome = await self._answer_request(replace(request, context=context))
        return outcome, context

    def plainly(self, text: str) -> str | None:
        """What a text asks for, without the politeness and the reason that come with it; None when
        there are none."""
        asked = self._reasonless(without_politeness(text, "en"))  # English, like v1
        return None if asked == text else asked

    def _reasonless(self, text: str) -> str:
        """A request without the reason that comes with it."""
        return without_reason(text, (*self._areas(), *self._floors()))

    def _plainly(self, request: _Request) -> RequestContext | None:
        """The same for a request, and without the name between: "it's dark, Isabeau, turn on the
        lights"."""
        context = request.context
        if (asked := self.plainly(context.text)) is None:
            return None
        asked = self._uncalled(asked, request.character, context.device_id)
        return context.model_copy(update={"text": asked})

    # Being called by name.

    def _names(self, character: Character, device_id: str | None) -> tuple[str, ...]:
        """What a character is called on a satellite: its name, and the satellite's wake words,
        which people say again while it still listens and they cannot wake it."""
        words = self._wake_words(device_id) if device_id is not None else ()
        return character.name, *(woken_by(word) for word in words)

    def _uncalled(self, text: str, character: Character, device_id: str | None) -> str:
        """The text without what the character is called before it, or set apart after it."""
        for name in self._names(character, device_id):
            text = called(text, name)
        return text

    def _nameless(self, text: str, character: Character) -> str:
        """The text without a character's name before or after it. It may be another's: the one
        that listens answers."""
        for name in (character.name, *(c.name for c in self._characters())):
            text = without_name(text, name)
        return text

    async def _answer_request(self, request: _Request) -> Outcome:
        with self._tracer.start_as_current_span("intent") as span:
            calls = self._matches(request.context)
            span.set_attribute("seneschal.route", "tool" if calls else "delegate")
        return await self._route(calls, request)

    def _world_now(self) -> WorldState | None:
        try:
            return self._world(self.timezone)
        except Exception:
            log.exception("the world's state could not be worked out")
            return None

    def _say(self, answer: _Answer, refused: Outcome | None = None, *, over: bool = False) -> Reply:
        """The reply to all that was asked, after what was `refused`. It ends the conversation if
        that is `over`."""
        *before, outcome = answer.outcomes
        if over and not outcome.continue_conversation:
            outcome = outcome.model_copy(update={"ends": True})
        first = () if refused is None else (refused,)
        return self._reply(outcome, answer.context, before=(*first, *before))

    def _reply(
        self, outcome: Outcome, context: RequestContext, before: Sequence[Outcome] = ()
    ) -> Reply:
        if (exchange := _exchange.get(None)) is not None:
            exchange.area_id = context.area_id
            exchange.person_id = context.person.id if context.person else None
            exchange.about = tuple(dict.fromkeys(e for o in (*before, outcome) for e in o.about))
        with self._tracer.start_as_current_span(
            "respond", attributes={"seneschal.outcome": outcome.key}
        ):
            # One outcome a display shows is still acknowledged, or the satellite would fall
            # silent; its pack lines say so shortly (docs/modules/surface-ha-satellite.md).
            said = [self._line(o, context) for o in (*before, outcome)]
        asks = any(o.continue_conversation for o in (*before, outcome))
        more = not asks and not any(o.ends for o in before) and self._more(outcome, context)
        return Reply(
            text=_joined(line.text for line in said if line.text),
            mood=next((line.mood for line in said if line.mood is not None), None),
            continue_conversation=asks or more,
            more=more,
            outcome_key=outcome.key,
        )

    def _more(self, outcome: Outcome, context: RequestContext) -> bool:
        """Whether to listen for more after a reply that asks nothing (design 6.5). Not once the
        conversation is over, nor after a failure: the next request would fail too."""
        if outcome.continue_conversation or outcome.ends:
            return False
        failed = outcome.severity == "error" and not not_followed(outcome)
        return not failed and self._listening.keeps(context.device_id)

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
                key="core.person.claim_refused",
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

    def _take_pending(self, key: str | None, character: Character, turn: Turn) -> _Pending | None:
        """The conversation's question, if one waits, with who may be answering it: it lasts one
        turn either way."""
        now = self._clock()
        for old in [k for k, v in self._pending.items() if now - v.at >= PENDING_S]:
            del self._pending[old]
        if key is None:
            return None
        pending = self._pending.pop(key, None)
        if pending is None or pending.request.character.id != character.id:
            return None
        return replace(pending, request=replace(pending.request, character=character, turn=turn))

    async def _answer(self, pending: _Pending, claim: Claim) -> Reply:
        """Go on with the waiting request for the person named; a name nobody has gets the usual
        reply for a missing person."""
        request = pending.request
        _answered(pending)
        if claim.person_id is None:
            unknown = Outcome(key="core.person.unknown", severity="warning")
            return self._say(await self._go_on(pending, unknown, replace(request, nobody=True)))
        context, refused = await self._apply_claim(claim, request.turn, request.context)
        request = replace(request, context=context)
        outcome = await self._route(pending.calls, request)
        return self._say(await self._go_on(pending, outcome, request), refused)

    async def _answer_room(self, pending: _Pending, text: str) -> Reply | None:
        """Go on with the waiting request in the room named; None when the text is no answer."""
        said = _ROOM_LEAD.sub("", normalise(text))
        areas = {normalise(name): area_id for name, area_id in self._areas().items()}
        area_id = areas.get(said)
        if area_id is None:
            if not said or len(said.split()) > _ROOM_WORDS or said == normalise(text):
                return None
            _answered(pending)
            outcome = Outcome(
                key="core.room.unknown", severity="warning", facts={"room": TextFact(value=said)}
            )
            return self._say(await self._go_on(pending, outcome, pending.request))
        return await self._fill(pending, "room", area_id)

    async def _fill(self, pending: _Pending, argument: str, value: str) -> Reply | None:
        """Go on with the waiting request, the answer filled in as the tools' argument. Only
        those that take it are tried, and Home Assistant is not asked: it would hear the request
        without the answer. None for words that are no answer to the tool that asked."""
        _answered(pending)
        calls: list[_ToolCall] = []
        for n, (skill, match) in enumerate(pending.calls):
            spec = self._spec(match.tool_id)
            if n == 0 or (spec is not None and argument in spec.arguments):
                arguments = {**match.arguments, argument: value}
                calls.append((skill, match.model_copy(update={"arguments": arguments})))
        tried = await self._try(tuple(calls), pending.request)
        if tried is None and pending.ask is not None and pending.ask.words:
            _exchange.get().first = ""
            return None
        outcome = Outcome(key="core.error.internal", severity="error")
        if tried is not None:
            tool, outcome = tried
            _note_tool(tool)
        room = value if argument == "room" else pending.request.room
        return self._say(await self._go_on(pending, outcome, replace(pending.request, room=room)))

    def _needs(self, spec: ToolSpec | None, request: _Request) -> Outcome | None:
        """What to say instead of running a tool that needs a person it lacks; None to run it."""
        if spec is None or spec.anyones:
            return None
        need = self._need(spec)
        person, turn = request.context.person, request.turn
        if need == "none" or (need == "any" and person is not None):
            return None
        if need == "voice":
            if person is not None and person.source == "voice":
                return None
            if self._speakers is None or not self._speakers.ready():
                return Outcome(key="core.person.voice_unavailable", severity="warning")
            return Outcome(key="core.person.unknown", severity="warning")
        return self._who(turn)

    @staticmethod
    def _who(turn: Turn) -> Outcome:
        """The question who is speaking: which of two, where the voice could be either's."""
        if turn.between is not None:
            first, second = turn.between
            return Outcome(
                key="core.ask.person_between",
                facts={
                    "first": TextFact(value=first.name),
                    "second": TextFact(value=second.name),
                },
                continue_conversation=True,
            )
        return Outcome(key="core.ask.person", continue_conversation=True)

    def _need(self, spec: ToolSpec) -> PersonNeed:
        """What a tool needs of a person: what the administrator says, else what it declares."""
        return self._person_needs().get(spec.id, spec.person)

    def line(self, character: Character, outcome: Outcome) -> str:
        """Plain text for an outcome outside a request, such as the fallback line."""
        context = RequestContext(
            character_id=character.id,
            language=character.language,
            text="",
            timezone=self.timezone,
        )
        return self._line(outcome, context).text

    def line_at(self, character: Character | None, outcome: Outcome, place: SatellitePlace) -> Line:
        """What is said of an outcome on a satellite where nobody has just spoken; without a
        character, in the core's plain words."""
        context = RequestContext(
            character_id=character.id if character else "",
            character_name=character.name if character else None,
            language=character.language if character else "en",
            text="",
            device_id=place.device_id,
            satellite_id=place.entity_id,
            area_id=place.area_id,
            timezone=self.timezone,
            world=self._world_now(),
        )
        if character is None:
            return Line(plain_reply(outcome, context.timezone))
        return self._line(outcome, context)

    def _line(self, outcome: Outcome, context: RequestContext) -> Line:
        """An outcome's words without their cues. The first cue that the character has a picture
        for is the mood of them all (ADR-031)."""
        said = markup.parse(self._words(outcome, context))
        if not said.cues:
            return Line(said.text)
        pictures = self._pictures(context.character_id).portraits
        return Line(said.text, next((c.name for c in said.cues if c.name in pictures), None))

    def _words(self, outcome: Outcome, context: RequestContext) -> str:
        responder = self._modules.instance(RESPONDER_MODULE)
        if isinstance(responder, Responder):
            try:
                line = responder.respond(outcome, context, catch_all=not has_words(outcome))
            except Exception:
                log.exception("the responder failed; using the plain responder")
                line = None
            if line is not None and markup.plain(line):
                return line
        return plain_reply(outcome, context.timezone)

    async def _route(self, calls: tuple[_ToolCall, ...], request: _Request) -> Outcome:
        """The outcome of the first of a request's tool calls to answer it, else what Home
        Assistant makes of it, or a tool with a sentence that is tried last. When they do not
        understand it either, what a tool that passed it on says of it."""
        tried = await self._try(calls, request)
        if tried is None or tried[1].yields:
            ways = (request.context.text,) if tried is None else await self._ways(calls, request)
            other = await self._delegate_or_last(request, ways, calls)
            quiet = hushes(request.context.text, request.character.name)
            if tried is None and other.key == NO_MATCH and quiet:
                return Outcome(key="core.ask.cancelled", ends=True)
            if tried is None or not _among(other.key, _NOT_UNDERSTOOD):
                return other
        tool, outcome = tried
        _note_tool(tool)
        return outcome

    async def _ways(self, calls: tuple[_ToolCall, ...], request: _Request) -> Sequence[str]:
        """How to ask Home Assistant for what these calls passed on: it may not know the words
        that a tool here does, or may take them for something else. A tool that asks it itself
        has found nothing there to ask for."""
        skill = self._modules.instance(DELEGATE_MODULE)
        said = (request.context.text,)
        matches = [match for _, match in calls if not self._delegates(match.tool_id)]
        if not isinstance(skill, Rewording) or not matches:
            return said
        try:
            return await skill.reword(matches, request.context)
        except Exception:
            log.exception("could not put a request in Home Assistant's words")
            return said

    async def _silence(self, request: _Request) -> Outcome | None:
        """End what is sounding, if the request can; None when it ended nothing."""
        sounds = await self._sounds(self._matches(request.context), request)
        if not sounds or not _did(sounds[0][1]):
            return None
        _note_tool(sounds[0][0])
        return sounds[0][1]

    async def _sounds(
        self, calls: tuple[_ToolCall, ...], request: _Request
    ) -> list[tuple[str, Outcome]]:
        """What came of every call that can end a sound: one "stop" ends them all. One that did
        comes first. Whoever wants quiet has no more to ask."""
        tried = [await self._first((c,), request) for c in calls if self._silences(c)]
        ended = [(t[0], t[1].model_copy(update={"ends": True})) for t in tried if t is not None]
        return sorted(ended, key=lambda t: not _did(t[1]))

    async def _undone(self, request: _Request) -> Outcome | None:
        """What a tool did about words such as "cancel that", for what was just done; None when no
        tool takes them so."""
        calls = tuple(c for c in self._matches(request.context) if not self._silences(c))
        tried = await self._first(calls, request)
        if tried is None or not _did(tried[1]):
            return None
        _note_tool(tried[0])
        return tried[1]

    def _silences(self, call: _ToolCall) -> bool:
        spec = self._spec(call[1].tool_id)
        return spec is not None and spec.silences

    def _delegates(self, tool: str) -> bool:
        spec = self._spec(tool)
        return spec is not None and spec.delegates

    async def _try(
        self, calls: tuple[_ToolCall, ...], request: _Request
    ) -> tuple[str, Outcome] | None:
        """The answer to a request, as its tool and outcome: that of a sound it ended, else the
        first of the other calls'."""
        sounds = await self._sounds(calls, request)
        if sounds and _did(sounds[0][1]):
            return sounds[0]
        others = tuple(c for c in calls if not self._silences(c))
        return await self._first(others, request) or (sounds[0] if sounds else None)

    async def _first(
        self, calls: tuple[_ToolCall, ...], request: _Request
    ) -> tuple[str, Outcome] | None:
        """The first of the calls to answer the request, as its tool and outcome. When none does,
        that the character may not use one of them, if so; else an outcome that `yields`, from
        the first that ran or, failing that, the first whose tool the request was not for. None
        when there is nothing to say of it."""
        character = request.character
        refused: tuple[str, Outcome] | None = None
        ran: tuple[str, Outcome] | None = None
        elsewhere: tuple[str, Outcome] | None = None
        for n, (skill, match) in enumerate(calls):
            tool = match.tool_id
            if (instead := self._not_for(skill, match, request.context)) is not None:
                if not self._declined(instead):
                    elsewhere = elsewhere or (tool, instead)
                continue
            owner = self._owner(tool)
            spec = self._spec(tool)
            anyones = spec is not None and spec.anyones
            if not anyones and not character.permissions.allows(owner, tool):
                refused = refused or (tool, self._not_permitted(character, owner, tool))
                continue
            if self._delegates(tool) and await self._written(request.context):
                continue
            outcome = await self._run(calls[n:], request)
            if outcome.key == DECLINED:
                continue
            if not outcome.yields:
                return tool, outcome
            ran = ran or (tool, outcome)
        return refused or ran or elsewhere

    @staticmethod
    def _not_for(skill: Skill, match: IntentMatch, context: RequestContext) -> Outcome | None:
        """What a skill says of a request that is not for this tool of its own, such as another
        room's display; None when it is for it."""
        if not isinstance(skill, SelectiveTools):
            return None
        try:
            instead = skill.not_for(match.tool_id, match.arguments, context)
        except Exception:
            log.exception("could not tell whether the request is for %s", match.tool_id)
            return None
        return None if instead is None else instead.model_copy(update={"yields": True})

    async def _written(self, context: RequestContext) -> bool:
        """Whether an administrator wrote a sentence in Home Assistant for what was said, which
        then comes before a tool that would ask it for the same in other words."""
        skill = self._modules.instance(DELEGATE_MODULE)
        if not isinstance(skill, OwnSentences):
            return False
        try:
            return await skill.written(context)
        except Exception:
            log.exception("could not tell whether Home Assistant has a sentence for a request")
            return False

    async def _run(self, calls: tuple[_ToolCall, ...], request: _Request) -> Outcome:
        """The outcome of the first of the calls, or the question it needs answered first. The
        rest wait with it then: the answer may be for one of them."""
        skill, match = calls[0]
        instead = self._needs(self._spec(match.tool_id), request)
        if instead is not None:
            return self._asking_who(instead, calls, request)
        outcome = await self._call(skill, match, request.context)
        if outcome.key == "core.ask.person":  # only the tool could tell that it needs one
            return self._asking_who(self._who(request.turn), calls, request)
        if outcome.key == "core.ask.room" and request.room is not None:
            arguments = {**match.arguments, "room": request.room}
            there = match.model_copy(update={"arguments": arguments})
            outcome = await self._call(skill, there, request.context)
        return outcome if outcome.yields else self._asking(outcome, calls, request)

    def _asking_who(
        self, instead: Outcome, calls: tuple[_ToolCall, ...], request: _Request
    ) -> Outcome:
        """What is said instead of running a tool that needs a person, with the calls kept when it
        is the question who that is."""
        if not instead.key.startswith("core.ask."):
            return instead
        if request.key is None or self._speakers is None or request.nobody:
            return Outcome(key="core.person.unknown", severity="warning")
        self._pending[request.key] = _Pending(request, calls, self._clock(), said=_heard())
        return instead

    def _asking(self, outcome: Outcome, calls: tuple[_ToolCall, ...], request: _Request) -> Outcome:
        """The outcome of the first of the calls, with its question kept when it asks for the
        room or a choice. An answer may bring another question: which display, then which of the
        recipes there."""
        need: Literal["room", "choice"]
        key = request.key
        if outcome.key == "core.ask.room":
            if key is None:
                return Outcome(key="core.room.unknown", severity="warning")
            need = "room"
        elif outcome.ask is not None and key is not None:
            need = "choice"
        else:
            return outcome
        self._pending[key] = _Pending(
            request, calls, self._clock(), need=need, ask=outcome.ask, said=_heard()
        )
        return outcome.model_copy(update={"continue_conversation": True})

    async def _call(self, skill: Skill, match: IntentMatch, context: RequestContext) -> Outcome:
        _note_tool(match.tool_id)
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
                return Outcome(key="core.error.internal", severity="error")
            span.set_attribute("seneschal.outcome", outcome.key)
            return outcome

    def _spec(self, tool_id: str) -> ToolSpec | None:
        owner = self._modules.tools().get(tool_id)
        return owner[1] if owner else None

    def _always(self, tool_id: str) -> bool:
        spec = self._spec(tool_id)
        return spec is not None and spec.always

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

    async def _delegate_or_last(
        self, request: _Request, ways: Sequence[str], tried: tuple[_ToolCall, ...]
    ) -> Outcome:
        """Home Assistant's outcome for the first of these ways to ask that it understands; or,
        when it understood none or could not be asked, that of the first tool to answer with a
        sentence that is tried last, such as small talk. One that was `tried` has passed it on,
        unless the request was not for it as it was understood then."""
        character, context = request.character, request.context
        outcome = Outcome(key=NO_MATCH, severity="warning")
        for words in ways:
            asked = context
            if words != context.text:
                asked = context.model_copy(update={"text": words, "nameless": None})
            outcome = await self._delegate(character, asked)
            if not not_followed(outcome):
                break
        if not left_to_last(outcome):
            return outcome
        said = context.model_copy(update={"text": without_name(context.text, character.name)})
        before = {
            match.tool_id for skill, match in tried if self._not_for(skill, match, context) is None
        }
        calls = tuple(
            call
            for call in self._matches(said, last=True)
            if (tool := call[1].tool_id) not in before
            and character.permissions.allows(self._owner(tool), tool)
        )
        by = _noted_tool()
        found = await self._first(calls, replace(request, context=said))
        if found is not None and not found[1].yields:
            return found[1]
        _note_tool(by)
        return outcome

    async def carry_out(
        self,
        text: str,
        character: Character,
        *,
        area_id: str | None,
        device_id: str | None,
        satellite_id: str | None,
    ) -> tuple[Carried, ...]:
        """Do what a text asks for, said by nobody in a room (`seneschal.api.Requests`)."""
        context = RequestContext(
            character_id=character.id,
            language=character.language,
            character_name=character.name,
            text=self._meaning(text) or text,
            device_id=device_id,
            satellite_id=satellite_id,
            area_id=area_id,
            timezone=self.timezone,
            world=self._world_now(),
            turn=next(self._turns),
        )
        # Without a key no question waits: it would take the next thing said there for its answer.
        request = _Request(character, context, Turn(), None, self._reading(context), nobody=True)
        entered = _exchange.set(Exchange(character_id=character.id, text=text))
        try:
            with self._tracer.start_as_current_span(
                "later", attributes={"seneschal.character": character.id}
            ):
                done: list[Carried] = []
                parts = await self.requests(context, request.reading) or (context.text,)
                for part in parts:
                    outcome = await self._alone(part, request, done[-1].outcome if done else None)
                    done.append(Carried(outcome=outcome, reads=self._read(outcome)))
                return tuple(done)
        finally:
            _exchange.reset(entered)

    def _read(self, outcome: Outcome) -> bool:
        """Whether what was just done only answered a question."""
        spec = self._spec(_noted_tool() or "")
        return outcome.key.startswith(ANSWERS) or (spec is not None and spec.read_only)

    def not_for(self, character: Character, matches: Sequence[IntentMatch]) -> Outcome | None:
        """Why a character may do none of these for nobody in particular; None when it may."""
        why: Outcome | None = None
        for match in matches:
            spec = self._spec(match.tool_id)
            if spec is None:
                continue
            owner = self._owner(match.tool_id)
            if not spec.anyones and not character.permissions.allows(owner, match.tool_id):
                why = why or self._not_permitted(character, owner, match.tool_id)
            elif not spec.anyones and self._need(spec) != "none":
                why = why or Outcome(key="core.person.unknown", severity="warning")
            else:
                return None
        return why

    def matches(
        self, context: RequestContext, *, last: bool = False, without: Collection[str] = ()
    ) -> tuple[IntentMatch, ...]:
        """The tool calls a request would be tried as, for the panel; nothing is run."""
        return tuple(match for _, match in self._matches(context, last=last, without=without))

    def _matches(
        self, context: RequestContext, *, last: bool = False, without: Collection[str] = ()
    ) -> tuple[_ToolCall, ...]:
        """The tool calls the sentence templates give, best first, but for those that their skill
        says they are not for; with `last`, those of the sentences that are tried last. A skill
        that asks this to tell whether a tool is for it leaves that tool out (`without`)."""
        recognizer = self._modules.instance(INTENT_MODULE)
        if not isinstance(recognizer, IntentRecognizer):
            return ()
        if last and not isinstance(recognizer, LastResortRecognizer):
            return ()
        try:
            matches = (
                recognizer.recognize_last(context.text, context)
                if last and isinstance(recognizer, LastResortRecognizer)
                else recognizer.recognize(context.text, context)
            )
        except Exception:
            log.exception("the intent module failed; delegating")
            return ()
        tools = self._modules.tools()
        calls: list[_ToolCall] = []
        for match in matches:
            if match.tool_id in without:
                continue
            owner = tools.get(match.tool_id)
            skill = self._modules.instance(owner[0]) if owner else None
            if isinstance(skill, Skill) and not self._declined(
                self._not_for(skill, match, context)
            ):
                calls.append((skill, match))
        return tuple(calls)

    async def delegate(self, text: str, context: RequestContext) -> Outcome:
        """What comes of a request to Home Assistant's own agent that a tool puts in other words
        (`seneschal.api.ModuleHost.delegate`)."""
        character = next((c for c in self._characters() if c.id == context.character_id), None)
        if character is None:
            return Outcome(key="core.ha.unavailable", severity="error")
        by = _noted_tool()
        asked = context.model_copy(update={"text": text, "nameless": None})
        outcome = await self._delegate(character, asked)
        _note_tool(by)
        return outcome

    def refusal(self, context: RequestContext) -> Outcome | None:
        """Why this character may not have a request passed on to Home Assistant
        (`seneschal.api.ModuleHost.refusal`)."""
        character = next((c for c in self._characters() if c.id == context.character_id), None)
        if character is None:
            return Outcome(key="core.ha.unavailable", severity="error")
        return self._refusal(character)

    def _refusal(self, character: Character) -> Outcome | None:
        if character.permissions.allows(DELEGATE_MODULE, DELEGATE_TOOL):
            return None
        return self._not_permitted(character, DELEGATE_MODULE, DELEGATE_TOOL)

    async def _delegate(self, character: Character, context: RequestContext) -> Outcome:
        if (refused := self._refusal(character)) is not None:
            return refused
        skill = self._modules.instance(DELEGATE_MODULE)
        if not isinstance(skill, Skill):
            return Outcome(key="core.ha.unavailable", severity="error")
        _note_tool(DELEGATE_TOOL)
        with self._tracer.start_as_current_span(
            "delegate", attributes={"seneschal.module": DELEGATE_MODULE}
        ) as span:
            try:
                outcome = await skill.run(DELEGATE_TOOL, {"text": context.text}, context)
            except Exception as err:
                log.exception("delegation failed")
                span.set_status(StatusCode.ERROR)
                span.set_attribute("error.type", type(err).__qualname__)
                return Outcome(key="core.error.internal", severity="error")
            span.set_attribute("seneschal.outcome", outcome.key)
            return outcome


def _joined(lines: Iterable[str]) -> str:
    """What is said of several things, each a sentence of its own."""
    said = [line for line in map(str.strip, lines) if line]
    return " ".join(
        line if n == len(said) or line.endswith(_ENDS_A_SENTENCE) else f"{line}."
        for n, line in enumerate(said, 1)
    )


def _named(person: PersonRef | None) -> dict[str, Fact]:
    return {} if person is None else {"person": TextFact(value=person.name)}


def _chosen(ask: Ask, text: str, *, part: bool = False) -> str | None:
    """The value of the choice a text names; with `part`, by words that only one has in its
    names ("the veg one"). None when it names none."""

    def bare(words: str, tail: re.Pattern[str] = _CHOICE_TAIL) -> str:
        return tail.sub("", _CHOICE_LEAD.sub("", normalise(words)))

    said = bare(text)
    if not part:
        for spoken, value in ask.choices.items():
            if bare(spoken) == said:
                return value
        for said in (text, _CHOICE_BEFORE.sub("", normalise(text))):
            thing = bare(said, _CHOICE_THING)
            fits = {v for spoken, v in ask.choices.items() if bare(spoken, _CHOICE_THING) == thing}
            if len(fits) == 1:
                return fits.pop()
        return None
    if len(said) < _CHOICE_PART:
        return None
    fits = {value for spoken, value in ask.choices.items() if f" {said} " in f" {bare(spoken)} "}
    return fits.pop() if len(fits) == 1 else None


def left_to_last(outcome: Outcome) -> bool:
    """Whether the sentences that are tried last are for a request that came to this at Home
    Assistant."""
    return _among(outcome.key, _NOT_HANDLED)


def not_followed(outcome: Outcome) -> bool:
    """Whether Home Assistant did not understand a request, or has nothing that it could be about.
    It is tried again without the name of whom it is for."""
    return _among(outcome.key, _NOT_FOLLOWED)


def says_why(outcome: Outcome) -> bool:
    """Whether an outcome tells what of a request was not followed, such as that it is a question
    or sets a condition, which without the words around it need not be so any more."""
    return outcome.key.startswith(f"{NO_MATCH}.")


def _among(key: str, keys: Collection[str]) -> bool:
    """Whether an outcome's key is one of these, or a reason for a `NO_MATCH` that is."""
    return key in keys or (NO_MATCH in keys and key.startswith(f"{NO_MATCH}."))


def _unheard(outcome: Outcome) -> bool:
    """Whether nothing took a request: no tool, and not Home Assistant, or it is not this
    character's to ask."""
    if outcome.yields or outcome.key in _UNHEARD:
        return True
    tool = outcome.facts.get("tool")
    return (
        outcome.key == NOT_PERMITTED and isinstance(tool, TextFact) and tool.value == DELEGATE_TOOL
    )


def _did(outcome: Outcome) -> bool:
    """Whether a tool did what was asked."""
    return outcome.severity == "info" and not outcome.yields


def _kind(name: str) -> str:
    """What a tool or an outcome is about: "core.recipe" for "core.recipe.step"."""
    return name.rpartition(".")[0]


def _note_tool(tool_id: str | None) -> None:
    """Note which tool the reply is from, so that a wrong one can be reported."""
    if (exchange := _exchange.get(None)) is not None:
        exchange.tool = tool_id


def _noted_tool() -> str | None:
    exchange = _exchange.get(None)
    return None if exchange is None else exchange.tool


def _answered(pending: _Pending) -> None:
    """Note that the request answers a question, and which request led to it."""
    if (exchange := _exchange.get(None)) is not None:
        exchange.first = pending.said


def _heard() -> str:
    exchange = _exchange.get(None)
    return "" if exchange is None else exchange.heard
