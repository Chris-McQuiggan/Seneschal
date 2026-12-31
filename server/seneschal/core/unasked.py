"""Requests that nobody makes just now, for modules (`seneschal.api.Requests`): what one would do,
and doing it later as if it had been said in a room (ADR-034 point 7)."""

from __future__ import annotations

from collections.abc import Collection, Iterator
from typing import TYPE_CHECKING

from seneschal.api import (
    Carried,
    IntentMatch,
    Outcome,
    Rehearsal,
    RequestContext,
    SatellitePlace,
    ToolSpec,
)
from seneschal.core.conversation import NO_MATCH, not_followed

if TYPE_CHECKING:
    from seneschal.core.app import Core, TriedSentence
    from seneschal.core.characters import Character

#: Those of Home Assistant's own intents that only ask begin so: `HassGetState`.
_ASKS = ("HassGet", "HassClimateGet", "HassTimerStatus")
_NOT_UNDERSTOOD = Outcome(key=NO_MATCH, severity="warning")
_NOBODY = Outcome(key="core.ha.unavailable", severity="error")


class Unasked:
    def __init__(self, core: Core) -> None:
        self._core = core

    def _character(self, id_: str) -> Character | None:
        return self._core.known.get(id_)

    def characters(self) -> dict[str, str]:
        return {id_: character.name for id_, character in self._core.known.items()}

    def matches(
        self, text: str, context: RequestContext, without: Collection[str] = ()
    ) -> tuple[tuple[IntentMatch, ToolSpec], ...]:
        said, tools = context.model_copy(update={"text": text}), self._core.modules.tools()
        found = self._core.conversation.matches(said, without=without)
        return tuple((match, tools[match.tool_id][1]) for match in found if match.tool_id in tools)

    async def rehearse(self, text: str, context: RequestContext) -> Rehearsal:
        character = self._character(context.character_id)
        if character is None:
            return Rehearsal(instead=_NOBODY)
        where = context.model_copy(update={"person": None, "after": None, "nameless": None})
        tried = await self._core.try_sentence(text, character.language, where)
        each = [self._comes(one, character, where) for one in _requests(tried)]
        why = next((one.instead for one in each if one.instead is not None), None)
        return Rehearsal(instead=why, reads=why is None and all(one.reads for one in each))

    def _comes(
        self, tried: TriedSentence, character: Character, where: RequestContext
    ) -> Rehearsal:
        """What would come of one request."""
        tools = self._core.modules.tools()

        def reads(tool: str) -> bool:
            return tool in tools and tools[tool][1].read_only

        conversation = self._core.conversation
        if tried.ends is not None or tried.again or tried.person is not None:
            return Rehearsal(instead=_NOT_UNDERSTOOD)
        if tried.matches:
            why = conversation.not_for(character, tried.matches)
            return Rehearsal(instead=why, reads=reads(tried.matches[0].tool_id))
        at_home = bool(tried.home) or tried.silent
        why = conversation.refusal(where) if at_home else None
        for asked in tried.home:
            if asked.instead is not None:
                why = why or asked.instead
            elif asked.says is None or asked.says.unknown:
                why = why or _NOT_UNDERSTOOD
        if at_home and why is None:
            asks = [a.says.intent.startswith(_ASKS) for a in tried.home if a.says is not None]
            return Rehearsal(reads=bool(asks) and all(asks))
        if tried.last is not None and (why is None or not_followed(why)):
            return Rehearsal(
                instead=conversation.not_for(character, (IntentMatch(tool_id=tried.last),)),
                reads=reads(tried.last),
            )
        return Rehearsal(instead=why or _NOT_UNDERSTOOD)

    async def carry_out(
        self, text: str, character_id: str, place: SatellitePlace | None, area_id: str | None
    ) -> tuple[Carried, ...]:
        character = self._character(character_id)
        if character is None:
            return (Carried(outcome=_NOBODY),)
        return await self._core.conversation.carry_out(
            text,
            character,
            area_id=area_id,
            device_id=None if place is None else place.device_id,
            satellite_id=None if place is None else place.entity_id,
        )


def _requests(tried: TriedSentence) -> Iterator[TriedSentence]:
    if not tried.requests:
        yield tried
    for _, one in tried.requests:
        yield from _requests(one)
