"""Speaking on a satellite where nobody has just spoken (`seneschal.api.Announcements`): messages
between rooms, questions, alerts and timers ringing elsewhere.

Home Assistant speaks an announcement with the satellite's own assistant, so its voice is that of
the character who answers there. The words are that character's too: the module gives an outcome,
and the character's packs word it (ADR-005). Where no character answers, the core's plain words
are used, in whatever voice the satellite has.

Nothing said here is logged: a message is somebody's own words. The last thing said on each
satellite is kept in memory for five minutes, as a reply is, so that it can be said again.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Protocol, cast

from seneschal.api import (
    Announced,
    HomeAssistantError,
    HomeAssistantUnavailable,
    Outcome,
    Places,
    SatellitePlace,
    SatelliteState,
)
from seneschal.core.characters import Character
from seneschal.core.conversation import Line
from seneschal.core.ending import asks_again

log = logging.getLogger(__name__)

#: How long a satellite that is listening or answering is waited for.
IDLE_WAIT_S = 15.0
#: How long an urgent announcement tries a satellite that is busy with another: longer than Home
#: Assistant's 60 s for an answer, with the question before it.
URGENT_WAIT_S = 90.0
RETRY_S = 2.0
#: How often a question is put to someone who did not catch it.
TIMES_ASKED = 3
#: Home Assistant answers once the announcement has been spoken.
SAY_WITHIN_S = 120.0
ASK_WITHIN_S = 180.0
_FREE = frozenset({None, "idle", "unavailable"})


class _Ha(Protocol):
    @property
    def connected(self) -> bool: ...

    async def command_within(self, within_s: float, type_: str, **payload: object) -> object: ...


class _Satellites(Protocol):
    async def answering(self, device_id: str) -> tuple[Character | None, ...]: ...

    async def can_ask(self, entity_id: str) -> bool: ...


class _Activity(Protocol):
    def answered(self, device_id: str) -> str | None: ...


class SatelliteAnnouncements:
    def __init__(
        self,
        ha: _Ha,
        places: Places,
        satellites: _Satellites,
        activity: _Activity,
        *,
        words: Callable[[Character | None, Outcome, SatellitePlace], Line],
        saying: Callable[[str, Character, Line], None],
        heard: Callable[[str, str], Awaitable[object]],
        said: Callable[[str, Outcome, str], None],
    ) -> None:
        self._ha = ha
        self._places = places
        self._satellites = satellites
        self._activity = activity
        self._words = words
        #: Told the device, the character and its line just before it is said.
        self._saying = saying
        #: Told the character and words of a reply to a question, which no request follows.
        self._heard = heard
        #: Told the device, the outcome and the words of what has been said.
        self._said = said
        #: One announcement at a time on each satellite: Home Assistant refuses a second.
        self._locks: dict[str, asyncio.Lock] = {}

    async def say(self, entity_id: str, outcome: Outcome, *, urgent: bool = False) -> Announced:
        if urgent:  # it does not queue behind another: Home Assistant says when it is free
            return await self._speak(entity_id, outcome, urgent=True)
        async with self._locks.setdefault(entity_id, asyncio.Lock()):
            await self._idle(entity_id)
            return await self._speak(entity_id, outcome)

    async def ask(self, entity_id: str, outcome: Outcome) -> Announced:
        try:
            if not await self._satellites.can_ask(entity_id):
                return Announced(result="cannot_ask")
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            log.warning("cannot tell whether %s can be asked: %s", entity_id, err)
        async with self._locks.setdefault(entity_id, asyncio.Lock()):
            await self._idle(entity_id)
            return await self._speak(entity_id, outcome, question=True)

    async def _idle(self, entity_id: str) -> None:
        """Wait for the satellite to finish what it is doing, but not for ever."""
        free = asyncio.Event()

        def changed(now: SatelliteState) -> None:
            if now.entity_id == entity_id and now.state in _FREE:
                free.set()

        stop = self._places.follow_satellites(changed)
        try:
            if self._places.satellite_state(entity_id) not in _FREE:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(free.wait(), IDLE_WAIT_S)
        finally:
            stop()

    async def _character(self, place: SatellitePlace) -> Character | None:
        """Who speaks there: the one who answered last, whose assistant Home Assistant goes on
        using, or the first wake word's."""
        try:
            assigned = await self._satellites.answering(place.device_id)
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            log.warning("cannot tell who answers on %s: %s", place.entity_id, err)
            return None
        last = self._activity.answered(place.device_id)
        for character in assigned:
            if character is not None and character.id == last:
                return character
        return assigned[0] if assigned else None

    async def _speak(
        self, entity_id: str, outcome: Outcome, *, urgent: bool = False, question: bool = False
    ) -> Announced:
        place = next((s for s in self._places.satellites() if s.entity_id == entity_id), None)
        if place is None or not self._ha.connected:
            return Announced(result="failed")
        if self._places.satellite_state(entity_id) == "unavailable":
            return Announced(result="failed")
        character = await self._character(place)
        line = self._words(character, outcome, place)
        text = line.text
        until = time.monotonic() + URGENT_WAIT_S
        asked = 0
        while True:
            if character is not None:
                self._saying(place.device_id, character, line)
            try:
                if not question:
                    await self._ha.command_within(
                        SAY_WITHIN_S,
                        "call_service",
                        domain="assist_satellite",
                        service="announce",
                        target={"entity_id": entity_id},
                        service_data={"message": text},
                    )
                    self._said(place.device_id, outcome, text)
                    return Announced(result="said")
                answer = _sentence(
                    await self._ha.command_within(
                        ASK_WITHIN_S,
                        "call_service",
                        domain="assist_satellite",
                        service="ask_question",
                        service_data={"entity_id": entity_id, "question": text},
                        return_response=True,
                    )
                )
                self._said(place.device_id, outcome, text)
                if answer is None:
                    return Announced(result="no_answer")
                if character is not None:
                    await self._heard(character.id, answer)
                if asks_again(answer, character.name if character is not None else "") is None:
                    return Announced(result="said", answer=answer)
                asked += 1
                if asked == TIMES_ASKED:
                    return Announced(result="no_answer")
                continue  # "What?": nobody expects to be spoken to
            except HomeAssistantUnavailable as err:
                log.warning("could not speak on %s: %s", entity_id, err)
                return Announced(result="failed")
            except HomeAssistantError as err:
                if question and err.key == "no_answer":
                    self._said(place.device_id, outcome, text)
                    return Announced(result="no_answer")
                if not _busy(err):
                    log.warning("could not speak on %s: %s", entity_id, err)
                    if character is not None:
                        self._saying(place.device_id, character, Line(""))  # nothing after all
                    return Announced(result="failed")
                if not urgent or time.monotonic() > until:
                    return Announced(result="busy")
            await asyncio.sleep(RETRY_S)


def _busy(err: HomeAssistantError) -> bool:
    """Whether the satellite is already announcing: the one error Home Assistant gives no
    message (`SatelliteBusyError`)."""
    return err.code == "home_assistant_error" and not err.message


def _sentence(result: object) -> str | None:
    """The reply in an `ask_question` response, as it was heard."""
    if not isinstance(result, dict):
        return None
    response = cast("dict[str, object]", result).get("response")
    if not isinstance(response, dict):
        return None
    sentence = cast("dict[str, object]", response).get("sentence")
    return sentence.strip() or None if isinstance(sentence, str) else None
