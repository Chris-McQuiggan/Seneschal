"""Putting a request to Home Assistant's own agent (`conversation/process`).

A request goes to it as it was said, at once, when there is nothing in it that its looser matcher
could pass over (`asking`); any other as `deciding` puts it, or not at all.
"""

from __future__ import annotations

import asyncio
import secrets
import time
from collections.abc import Callable, Collection, Sequence

from seneschal.api import (
    HomeAssistantError,
    HomeAssistantUnavailable,
    ModuleHost,
    Outcome,
    RequestContext,
    Standing,
)
from seneschal.modules.skill_homeassistant.asking import Asking, asking, words
from seneschal.modules.skill_homeassistant.deciding import Deciding, Request, name_of, places
from seneschal.modules.skill_homeassistant.outcomes import (
    as_dict,
    as_list,
    as_text,
    error_code,
    fact_text,
    no_list,
    outcome_from_response,
    together,
)
from seneschal.modules.skill_homeassistant.understood import Understood, understood

#: How long Home Assistant keeps an idle conversation (its CONVERSATION_TIMEOUT, spike S2).
CONVERSATION_IDLE_S = 300.0
#: How much longer than the request itself its recognition may take, before the reply goes out in
#: Home Assistant's words.
RECOGNISE_GRACE_S = 0.3


class ConversationIds:
    """Seneschal's own conversation IDs for delegation, one per character and pipeline
    conversation, kept while Home Assistant keeps the conversation.

    Home Assistant lets only the user who started a conversation continue it, and replaces a
    ULID it does not know, so the pipeline's ID is never reused (spike S2).
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._ids: dict[tuple[str, str], tuple[str, float]] = {}

    def for_request(self, character_id: str, pipeline_conversation_id: str | None) -> str:
        now = self._clock()
        self._ids = {k: v for k, v in self._ids.items() if now - v[1] < CONVERSATION_IDLE_S}
        if pipeline_conversation_id is None:
            return _new_id(character_id)
        key = (character_id, pipeline_conversation_id)
        current = self._ids.get(key)
        cid = current[0] if current else _new_id(character_id)
        self._ids[key] = (cid, now)
        return cid


def _new_id(character_id: str) -> str:
    # Not a ULID: lower-case words and hex, so HA keeps it as given.
    return f"seneschal-{character_id}-{secrets.token_hex(8)}"


class Delegation:
    """Requests to Home Assistant's own agent, and what it makes of them."""

    def __init__(self, host: ModuleHost) -> None:
        self._host = host
        self._conversations = ConversationIds()
        self._recognise_failed = False

    async def ask(self, text: str, context: RequestContext) -> Outcome:
        """The outcome of a request, whether or not Home Assistant is given it."""
        how = asking(context.language)
        if how is None or how.plain(text, places(self._host)):
            return await self._at_once(how, text, context)
        return together(
            [
                one if isinstance(one, Outcome) else await self._send(how, one, context)
                for one in await self.plan(text, context)
            ]
        )

    async def plan(
        self, text: str, context: RequestContext, stand_ins: Collection[str] = ()
    ) -> Sequence[Request | Outcome]:
        """What Home Assistant is to be given, in turn, for each thing that a request wants, or
        what to say of it instead; nothing is run. The `stand_ins` are words in it that stand for
        whatever is said in their place."""
        if (how := asking(context.language)) is None:
            return (Request(text, None),)

        async def recognise(sentences: Sequence[str]) -> list[object] | None:
            return await self.recognise(sentences, context)

        nameless = context.nameless if text == context.text else None
        return await Deciding(self._host, how, recognise, stand_ins).decide(text, nameless)

    async def standing(self, text: str, context: RequestContext) -> Standing:
        """Whether a text is a request to Home Assistant as it stands; not when that does not say
        what it has sentences for."""
        if (how := asking(context.language)) is None:
            return "no"
        said = True

        async def recognise(sentences: Sequence[str]) -> list[object] | None:
            nonlocal said
            found = await self.recognise(sentences, context)
            said = said and found is not None
            return found

        stands = await Deciding(self._host, how, recognise).standing(text)
        return stands if said else "no"

    # Sending it.

    async def _send(self, how: Asking | None, request: Request, context: RequestContext) -> Outcome:
        result = await self._process(request.text, context)
        return await self._outcome(how, request, result, context)

    async def _at_once(self, how: Asking | None, text: str, context: RequestContext) -> Outcome:
        """The outcome of a request that is sent as it was said. What Home Assistant understands
        of it is asked at the same time; if it does not say, the reply is in its own words."""
        recognising = asyncio.create_task(self.recognise((text,), context))
        grace_s = RECOGNISE_GRACE_S
        try:
            if not context.satellite_id:
                # Home Assistant keeps what it has worked out so far by sentence, device and
                # satellite. Asked twice at once, it can take the first one's unfinished result
                # for the answer to the second, and say that it did not follow. The recognition
                # never names a satellite, so a satellite's request cannot meet it.
                await asyncio.wait({recognising}, timeout=grace_s)
                grace_s = 0
            result = await self._process(text, context)
            await asyncio.wait({recognising}, timeout=grace_s)
            recognised = recognising.result() if recognising.done() else None
        finally:
            recognising.cancel()
        found = understood(recognised[0]) if recognised else None
        return await self._outcome(how, Request(text, found), result, context)

    async def _process(self, text: str, context: RequestContext) -> object:
        cid = self._conversations.for_request(context.character_id, context.conversation_id)
        payload: dict[str, object] = {
            "text": text,
            "language": context.language,
            "agent_id": "conversation.home_assistant",
            "conversation_id": cid,
        }
        if context.device_id:
            payload["device_id"] = context.device_id
        if context.satellite_id:
            payload["satellite_id"] = context.satellite_id
        return await self._host.home_assistant.command("conversation/process", **payload)

    async def _outcome(
        self, how: Asking | None, request: Request, result: object, context: RequestContext
    ) -> Outcome:
        found = request.found
        if how and found and found.intent in how.lists and error_code(result) == "unknown":
            return await self._on_another_list(how, found, context)
        return outcome_from_response(result, found, how, request.text)

    async def _on_another_list(
        self, how: Asking, found: Understood, context: RequestContext
    ) -> Outcome:
        """The outcome of a request about the shopping list, for a to-do list that things to buy
        go on. Home Assistant's sentences for "the shopping list" are for its own Shopping List
        integration, which not every home has."""
        states = as_list(await self._host.home_assistant.command("get_states"))
        lists = sorted(
            name
            for state in states
            if as_text(as_dict(state).get("entity_id")).startswith("todo.")
            and (name := name_of(state))
        )
        name = next((n for n in lists if not how.shopping.isdisjoint(words(n))), None)
        if name is None:
            return no_list(lists)
        text = how.lists[found.intent].format(item=fact_text(found.facts, "item"), list=name)
        recognised = await self.recognise((text,), context)
        result = await self._process(text, context)
        return outcome_from_response(
            result, understood(recognised[0]) if recognised else None, how, text
        )

    # What it makes of it.

    async def recognise(
        self, sentences: Sequence[str], context: RequestContext
    ) -> list[object] | None:
        """What Home Assistant's own sentences make of each of these, without running it; None if
        it does not say. The command is one of its panel's own tools, so it may change."""
        payload: dict[str, object] = {"sentences": list(sentences), "language": context.language}
        if context.device_id:
            payload["device_id"] = context.device_id
        try:
            answer = await self._host.home_assistant.command(
                "conversation/agent/homeassistant/debug", **payload
            )
        except (HomeAssistantUnavailable, TimeoutError):
            return None
        except HomeAssistantError as err:
            if not self._recognise_failed:
                self._recognise_failed = True
                self._host.logger.warning(
                    "Home Assistant does not say what it understood (%s): replies about the home "
                    "are in its words",
                    err.code,
                )
            return None
        self._recognise_failed = False
        results = as_list(as_dict(answer).get("results"))
        return results if results and len(results) == len(sentences) else None


__all__ = ["RECOGNISE_GRACE_S", "ConversationIds", "Delegation"]
