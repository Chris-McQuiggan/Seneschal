"""Who is speaking (design 7.3): request audio to the speaker ID service, the embedding matched
against voice profiles, and the person joined to the conversation through the utterance ledger.

Nothing here makes a person an authority (ADR-006): a match is context only. Logs name no one
and carry no scores (ADR-022).
"""

from __future__ import annotations

import contextlib
import logging
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field

import seneschal_wire as wire
from seneschal.api import AudioFormat, PersonRef
from seneschal.core.ledger import Entry, UtteranceLedger
from seneschal.core.people import (
    IdentitySettings,
    Match,
    People,
    PeopleError,
    best_match,
    centroid,
)
from seneschal.core.vault import SecretsLocked
from seneschal.transports.companion import Companions, CompanionUnavailable, EmbeddingStream

log = logging.getLogger(__name__)

#: How long a conversation keeps its person for follow-ups (design 7.3).
FOLLOW_UP_S = 300.0
#: Enrolment samples needed for a profile, and how long an unfinished enrolment is kept.
MIN_SAMPLES = 3
MAX_SAMPLES = 10
ENROLMENT_KEPT_S = 1800.0
#: The longest enrolment sample, in seconds.
MAX_SAMPLE_S = 20
_FEED_BYTES = 32 * 1024


class Utterance:
    """One request's audio on its way to the speaker ID service, as speech-to-text hears it."""

    def __init__(self, identity: Identity, character_id: str, stream: EmbeddingStream) -> None:
        self._identity = identity
        self._character_id = character_id
        self._stream: EmbeddingStream | None = stream

    async def feed(self, audio: bytes) -> None:
        if self._stream is None:
            return
        try:
            await self._stream.feed(audio)
        except CompanionUnavailable:
            self._stream = None  # the transcript still goes into the ledger, as unknown

    def heard(self, transcript: str) -> None:
        """Record the transcript in the ledger now; the person follows once matched."""
        entry = self._identity.ledger.record(self._character_id, transcript)
        stream, self._stream = self._stream, None
        if stream is None:
            UtteranceLedger.resolve(entry, None)
            return
        self._identity.spawn(self._identity.resolve(entry, stream))

    async def abort(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            with contextlib.suppress(CompanionUnavailable):
                await stream.cancel()


@dataclass
class _Enrolment:
    model: str
    vectors: list[tuple[float, ...]] = field(default_factory=list[tuple[float, ...]])
    started: float = field(default_factory=time.monotonic)


class EnrolmentError(PeopleError):
    pass


class SampleResult:
    """What one enrolment sample gave: accepted, or too short to use."""

    def __init__(self, accepted: bool, speech_ms: int, samples: int) -> None:
        self.accepted = accepted
        self.speech_ms = speech_ms
        self.samples = samples


class Identity:
    def __init__(
        self,
        people: People,
        companions: Companions,
        settings: Callable[[], IdentitySettings],
        spawn: Callable[[Coroutine[object, object, None]], object],
        *,
        ledger: UtteranceLedger | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.people = people
        self.ledger = ledger or UtteranceLedger()
        self._companions = companions
        self._settings = settings
        self._spawn = spawn
        self._clock = clock
        self._follow_ups: dict[str, tuple[PersonRef, float]] = {}
        self._enrolments: dict[str, _Enrolment] = {}

    def spawn(self, work: Coroutine[object, object, None]) -> None:
        self._spawn(work)

    def _model(self) -> str | None:
        """The speaker ID service's model, when it is connected and ready."""
        info = self._companions.info(wire.SPEAKER_ID)
        if info is None or info.status.state == "down" or not info.status.model:
            return None
        return info.status.model

    # Requests.

    async def listen(self, character_id: str, fmt: AudioFormat) -> Utterance | None:
        """Start embedding a request's audio, or None when speaker ID cannot (then the request's
        person is unknown)."""
        if self._model() is None:
            return None
        try:
            stream = await self._companions.open_stream(fmt.rate, fmt.width, fmt.channels)
        except CompanionUnavailable:
            return None
        return Utterance(self, character_id, stream)

    async def resolve(self, entry: Entry, stream: EmbeddingStream) -> None:
        person: PersonRef | None = None
        try:
            embedding = await stream.close()
            if embedding.vector is not None:
                person = await self.identify(embedding.vector)
        except (CompanionUnavailable, SecretsLocked, ValueError) as err:
            log.warning("a request's speaker could not be matched: %s", type(err).__name__)
        finally:
            UtteranceLedger.resolve(entry, person)

    async def identify(self, vector: tuple[float, ...]) -> PersonRef | None:
        model = self._model()
        if model is None:
            return None
        profiles = await self.people.profiles(model)
        match: Match = best_match(vector, profiles, self._settings())
        await self.people.record_score(match)
        if match.person_id is None:
            return None
        name = next(p.name for p in profiles if p.person_id == match.person_id)
        return PersonRef(id=match.person_id, name=name, source="voice")

    async def person_for(
        self, character_id: str, text: str, conversation_id: str | None
    ) -> PersonRef | None:
        """The person for a conversation request: the voice matched through the ledger, or, in
        a follow-up, the person already known unless a confident match replaces them."""
        person = await self.ledger.match(character_id, text)
        now = self._clock()
        self._follow_ups = {k: v for k, v in self._follow_ups.items() if now - v[1] < FOLLOW_UP_S}
        if conversation_id is None:
            return person
        if person is not None:
            self._follow_ups[conversation_id] = (person, now)
            return person
        known = self._follow_ups.get(conversation_id)
        if known is None:
            return None
        self._follow_ups[conversation_id] = (known[0], now)
        return known[0]

    def forget(self, person_id: str) -> None:
        """Drop a removed or re-enrolled person from follow-ups and enrolment."""
        self._follow_ups = {k: v for k, v in self._follow_ups.items() if v[0].id != person_id}
        self._enrolments.pop(person_id, None)

    # Enrolment.

    def enrolment(self, person_id: str) -> int:
        """How many samples the person's unfinished enrolment holds."""
        self._expire_enrolments()
        current = self._enrolments.get(person_id)
        return 0 if current is None else len(current.vectors)

    async def enrol_sample(
        self, person_id: str, pcm: bytes, rate: int, channels: int
    ) -> SampleResult:
        """Embed one enrolment recording and keep its embedding until the enrolment finishes;
        the recording itself is not kept."""
        await self.people.get(person_id)
        model = self._model()
        if model is None:
            raise EnrolmentError("speaker_id_unavailable", "The speaker ID service is not ready.")
        if len(pcm) > MAX_SAMPLE_S * rate * 2 * channels:
            raise EnrolmentError(
                "sample_too_long", f"A recording may be at most {MAX_SAMPLE_S} seconds."
            )
        self._expire_enrolments()
        current = self._enrolments.get(person_id)
        if current is None or current.model != model:
            current = self._enrolments[person_id] = _Enrolment(model)
        if len(current.vectors) >= MAX_SAMPLES:
            raise EnrolmentError("enough_samples", f"At most {MAX_SAMPLES} recordings are used.")
        try:
            stream = await self._companions.open_stream(rate, 2, channels)
            for i in range(0, len(pcm), _FEED_BYTES):
                await stream.feed(pcm[i : i + _FEED_BYTES])
            embedding = await stream.close()
        except CompanionUnavailable as err:
            raise EnrolmentError("speaker_id_unavailable", str(err)) from err
        if embedding.vector is None:
            return SampleResult(False, embedding.speech_ms, len(current.vectors))
        current.vectors.append(embedding.vector)
        return SampleResult(True, embedding.speech_ms, len(current.vectors))

    async def finish_enrolment(self, person_id: str) -> None:
        """Make the person's voice profile from their samples, replacing any before."""
        self._expire_enrolments()
        current = self._enrolments.get(person_id)
        if current is None or len(current.vectors) < MIN_SAMPLES:
            raise EnrolmentError(
                "not_enough_samples", f"At least {MIN_SAMPLES} usable recordings are needed."
            )
        if current.model != self._model():
            self._enrolments.pop(person_id, None)
            raise EnrolmentError(
                "model_changed", "The speaker model changed during enrolment; start again."
            )
        await self.people.set_profile(
            person_id, current.model, centroid(current.vectors), len(current.vectors)
        )
        self.forget(person_id)

    def cancel_enrolment(self, person_id: str) -> None:
        self._enrolments.pop(person_id, None)

    def _expire_enrolments(self) -> None:
        now = time.monotonic()
        self._enrolments = {
            k: v for k, v in self._enrolments.items() if now - v.started < ENROLMENT_KEPT_S
        }

    def current_model(self) -> str | None:
        return self._model()
