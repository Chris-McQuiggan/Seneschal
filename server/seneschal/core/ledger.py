"""The utterance ledger: joins Home Assistant's speech-to-text call to the conversation call that
follows it, so that the conversation knows whose voice spoke (design 7.3, ADR-006).

Home Assistant's two calls share no identifier. The speech-to-text path records the transcript
as soon as it is known, with the person still pending; the conversation request finds it by
character endpoint and normalised text within 30 seconds. Exactly one match gives the person;
none or several give `unknown`. Kept in memory only (design 13).
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field

from seneschal.api import PersonRef

KEEP_S = 30.0
WAIT_FOR_PERSON_S = 0.3


def normalise(text: str) -> str:
    """Case, width, punctuation and invisible characters do not matter for the join."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    kept: list[str] = []
    for ch in folded:
        category = unicodedata.category(ch)
        if category == "Cf":  # format characters, such as zero-width ones
            continue
        kept.append(" " if category[0] in "PSZ" else ch)
    return " ".join("".join(kept).split())


@dataclass
class Entry:
    endpoint: str
    text: str
    at: float
    person: asyncio.Future[PersonRef | None] = field(repr=False)
    #: The request's embedding, kept only while a satellite enrolment is on (design 7.3), and
    #: only as long as the entry.
    embedding: tuple[float, ...] | None = field(default=None, repr=False)
    #: The two people the voice was too close to call between, when it was (design 7.3).
    between: tuple[PersonRef, PersonRef] | None = field(default=None, repr=False)


class UtteranceLedger:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._entries: list[Entry] = []

    def __len__(self) -> int:
        self._expire()
        return len(self._entries)

    def record(self, endpoint: str, transcript: str) -> Entry:
        """Record a transcript as soon as it is known; the person follows with `resolve`."""
        self._expire()
        fut: asyncio.Future[PersonRef | None] = asyncio.get_running_loop().create_future()
        entry = Entry(endpoint=endpoint, text=normalise(transcript), at=self._clock(), person=fut)
        self._entries.append(entry)
        return entry

    @staticmethod
    def resolve(entry: Entry, person: PersonRef | None) -> None:
        """Fill in the person once the voice is matched (None when it is unknown)."""
        if not entry.person.done():
            entry.person.set_result(person)

    async def match(
        self, endpoint: str, text: str, wait_s: float = WAIT_FOR_PERSON_S
    ) -> PersonRef | None:
        """The person for a conversation request, or None (unknown)."""
        entry = await self.take(endpoint, text, wait_s)
        return None if entry is None or entry.person.cancelled() else entry.person.result()

    async def take(
        self, endpoint: str, text: str, wait_s: float = WAIT_FOR_PERSON_S
    ) -> Entry | None:
        """The one entry for a conversation request, removed, once its person is known or the
        wait is over (its person then cancelled); None when none or several match."""
        self._expire()
        key = normalise(text)
        found = [e for e in self._entries if e.endpoint == endpoint and e.text == key]
        if len(found) != 1:
            return None
        entry = found[0]
        self._entries.remove(entry)
        if not entry.person.done():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(entry.person), wait_s)
        if not entry.person.done():
            entry.person.cancel()
        return entry

    def _expire(self) -> None:
        now = self._clock()
        kept: list[Entry] = []
        for e in self._entries:
            if now - e.at < KEEP_S:
                kept.append(e)
            elif not e.person.done():
                e.person.cancel()
        self._entries = kept
