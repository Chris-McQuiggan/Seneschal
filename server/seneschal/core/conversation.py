"""One conversation request, from text to reply (design 3.3, steps 4 to 9).

The router asks the intent module for a match: a matched sentence runs that tool; anything else
goes to Home Assistant's own agent through `skill.homeassistant`. The character's response packs
word the outcome, and the plain responder answers where they have no line. Cues are removed
before the text leaves.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable

from pydantic import BaseModel, ConfigDict

from seneschal.api import (
    DECLINED,
    Fact,
    IntentMatch,
    IntentRecognizer,
    ListFact,
    Outcome,
    RequestContext,
    Responder,
    Skill,
    TextFact,
)
from seneschal.core import markup
from seneschal.core.characters import Character
from seneschal.core.identity import Turn
from seneschal.core.modules import ModuleHost
from seneschal.core.responder import plain_reply
from seneschal.core.rooms import Area

log = logging.getLogger(__name__)

DELEGATE_MODULE = "skill.homeassistant"
RESPONDER_MODULE = "responder.templates"
INTENT_MODULE = "intent.templates"
DELEGATE_TOOL = "ha.delegate"
#: The outcome when a request needs a skill or tool the character may not use (design 5.1).
NOT_PERMITTED = "character.not_permitted"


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
        turn: Callable[[str, str, str | None, str | None], Awaitable[Turn]] | None = None,
    ) -> None:
        self._modules = modules
        self._room = room
        self._characters = characters
        #: Who is speaking, from the character, the text, the conversation and the device; or
        #: what to answer instead, during an enrolment through a satellite (design 7.3).
        self._turn = turn
        #: Home Assistant's time zone, learnt once connected.
        self.timezone = "UTC"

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
        turn = Turn()
        if self._turn is not None:
            try:
                turn = await self._turn(character.id, text, conversation_id, device_id)
            except Exception:
                log.exception("the speaker could not be found; treating them as unknown")
        context = RequestContext(
            character_id=character.id,
            language=language or character.language,
            text=text,
            conversation_id=conversation_id,
            device_id=device_id,
            satellite_id=satellite_id,
            area_id=area.id if (area := self._room(device_id, satellite_id)) else None,
            person=turn.person,
            timezone=self.timezone,
        )
        outcome = turn.outcome or await self._route(character, context)
        return Reply(
            text=markup.plain(self._words(outcome, context)),
            continue_conversation=outcome.continue_conversation,
            outcome_key=outcome.key,
        )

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

    async def _route(self, character: Character, context: RequestContext) -> Outcome:
        call = self._match(context)
        if call is None:
            return await self._delegate(character, context)
        skill, match = call
        owner = self._owner(match.tool_id)
        if not character.permissions.allows(owner, match.tool_id):
            return self._not_permitted(character, owner, match.tool_id)
        try:
            outcome = await skill.run(match.tool_id, match.arguments, context)
        except Exception:
            log.exception("tool %s failed", match.tool_id)
            return Outcome(key="error.internal", severity="error")
        if outcome.key == DECLINED:
            return await self._delegate(character, context)
        return outcome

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

    def _match(self, context: RequestContext) -> tuple[Skill, IntentMatch] | None:
        """The skill and tool call a sentence template gives, if any."""
        recognizer = self._modules.instance(INTENT_MODULE)
        if not isinstance(recognizer, IntentRecognizer):
            return None
        try:
            match = recognizer.recognize(context.text, context)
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
        try:
            return await skill.run(DELEGATE_TOOL, {"text": context.text}, context)
        except Exception:
            log.exception("delegation failed")
            return Outcome(key="error.internal", severity="error")
