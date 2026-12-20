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
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from seneschal.api import PersonRef

KEEP_S = 30.0
WAIT_FOR_PERSON_S = 0.3
#: How many transcripts in a row that never reach a character's conversation agent degrade its
#: health.
MISSES = 3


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
        #: Called with an entry's endpoint when a conversation request takes it, and when it
        #: expires with none having taken it.
        self.on_taken: list[Callable[[str], None]] = []
        self.on_expired: list[Callable[[str], None]] = []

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
        for callback in self.on_taken:
            callback(endpoint)
        if not entry.person.done():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(entry.person), wait_s)
        if not entry.person.done():
            entry.person.cancel()
        return entry

    def sweep(self) -> None:
        """Expire old entries now, rather than at the next record or take."""
        self._expire()

    def _expire(self) -> None:
        now = self._clock()
        kept: list[Entry] = []
        gone: list[Entry] = []
        for e in self._entries:
            if now - e.at < KEEP_S:
                kept.append(e)
            else:
                gone.append(e)
                if not e.person.done():
                    e.person.cancel()
        self._entries = kept
        for e in gone:
            for callback in self.on_expired:
                callback(e.endpoint)


class TranscriptReach:
    """Whether each character's recent transcripts reached its conversation agent, for when the
    pipelines' settings cannot be read. A transcript that no conversation request takes within
    KEEP_S never did: Home Assistant handled it itself, or sent it to another agent, or the run
    was cancelled. MISSES in a row is a problem; the next one that arrives clears it.

    While `settings_known`, nothing counts: the settings show every wrong pipeline, so what is
    missed then is a cancelled run or an automation's sentence trigger, which Home Assistant
    handles before any agent."""

    def __init__(
        self, ledger: UtteranceLedger, settings_known: Callable[[], bool] = lambda: False
    ) -> None:
        self._settings_known = settings_known
        self._recent: dict[str, deque[bool]] = {}
        ledger.on_taken.append(lambda endpoint: self._note(endpoint, reached=True))
        ledger.on_expired.append(lambda endpoint: self._note(endpoint, reached=False))

    def _note(self, endpoint: str, *, reached: bool) -> None:
        if self._settings_known():
            self._recent.clear()
            return
        self._recent.setdefault(endpoint, deque(maxlen=MISSES)).append(reached)

    def problem(self, endpoint: str) -> str | None:
        recent = self._recent.get(endpoint)
        if self._settings_known() or recent is None or len(recent) < MISSES or any(recent):
            return None
        return (
            f"the last {MISSES} transcripts never reached its conversation agent, and its "
            "pipelines cannot be read: they may use another agent or have Prefer handling "
            "commands locally on"
        )
