"""Who is speaking (design 7.3): request audio to the speaker ID service, the embedding matched
against voice profiles, and the person joined to the conversation through the utterance ledger.

Nothing here makes a person an authority (ADR-006): a match is context only. Logs name no one
and carry no scores (ADR-022).
"""

from __future__ import annotations

import contextlib
import difflib
import logging
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field

from opentelemetry import trace
from opentelemetry.trace import StatusCode, Tracer

import seneschal_wire as wire
from seneschal.api import AudioFormat, CountFact, Fact, Outcome, PersonRef, TextFact
from seneschal.core.ending import ends
from seneschal.core.ledger import Entry, UtteranceLedger, normalise
from seneschal.core.people import (
    IdentitySettings,
    Match,
    People,
    PeopleError,
    best_match,
    centroid,
)
from seneschal.core.vault import SecretsLocked
from seneschal.transports.companion import (
    REQUEST_OPEN_S,
    Companions,
    CompanionUnavailable,
    EmbeddingStream,
)

log = logging.getLogger(__name__)

#: How long a conversation keeps its person for follow-ups (design 7.3).
FOLLOW_UP_S = 300.0
#: Enrolment samples needed for a profile, and how long an unfinished enrolment is kept.
MIN_SAMPLES = 3
MAX_SAMPLES = 10
ENROLMENT_KEPT_S = 1800.0
#: Samples a satellite enrolment collects before it finishes by itself.
SATELLITE_SAMPLES = 5
#: How closely a satellite enrolment's transcript must follow its prompt (0 to 1).
PROMPT_LIKENESS = 0.6
#: Sentences to read when enrolling, in turn. English only, like v1's packs.
PROMPTS = (
    "The quick brown fox jumps over the lazy dog by the river.",
    "Please turn on the lights in the kitchen and close the curtains.",
    "What will the weather be like tomorrow morning when I leave?",
    "Set a timer for twelve minutes, then remind me to check the oven.",
    "I would like a cup of tea with a little milk and no sugar.",
    "Play some quiet music in the living room while I read.",
    "How many days are left until the end of the month?",
    "The library opens at nine and closes early on Saturdays.",
    "Could you tell me the time and the date, please?",
    "We walked along the beach and watched the boats come in.",
)
#: The longest enrolment sample, in seconds.
MAX_SAMPLE_S = 20
_FEED_BYTES = 32 * 1024


class Utterance:
    """One request's audio on its way to the speaker ID service, as speech-to-text hears it;
    without a stream, only its transcript is recorded."""

    def __init__(
        self, identity: Identity, character_id: str, stream: EmbeddingStream | None
    ) -> None:
        self._identity = identity
        self._character_id = character_id
        self._stream = stream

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
    #: The satellite's device, while enrolment through a satellite is on.
    satellite: str | None = None
    vectors: list[tuple[float, ...]] = field(default_factory=list[tuple[float, ...]])
    started: float = field(default_factory=time.monotonic)

    @property
    def prompt(self) -> str:
        return PROMPTS[len(self.vectors) % len(PROMPTS)]


@dataclass(frozen=True)
class Turn:
    """What the core knows about a conversation request's speaker: the person, or, during a
    satellite enrolment, the outcome to answer with instead of running the request."""

    person: PersonRef | None = None
    outcome: Outcome | None = None
    #: True when this request's own voice matched the person, rather than a follow-up's.
    matched: bool = False
    #: The two people the voice was too close to call between, when it was.
    between: tuple[PersonRef, PersonRef] | None = None


@dataclass(frozen=True)
class EnrolmentState:
    samples: int
    satellite: str | None
    prompt: str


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
        tracer: Tracer | None = None,
    ) -> None:
        self.people = people
        self._tracer: Tracer = tracer or trace.NoOpTracer()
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

    async def listen(self, character_id: str, fmt: AudioFormat) -> Utterance:
        """Start embedding a request's audio. When speaker ID cannot, the transcript still goes
        into the ledger, with the person unknown, so that health sees whether it is answered."""
        if self._model() is None:
            return Utterance(self, character_id, None)
        try:
            stream = await self._companions.open_stream(
                fmt.rate, fmt.width, fmt.channels, REQUEST_OPEN_S
            )
        except CompanionUnavailable:
            return Utterance(self, character_id, None)
        return Utterance(self, character_id, stream)

    async def resolve(self, entry: Entry, stream: EmbeddingStream) -> None:
        """Match the request's voice. Its span says known, unknown or too short: never who, and
        never the score (ADR-022)."""
        person: PersonRef | None = None
        with self._tracer.start_as_current_span(
            "speaker_id", record_exception=False, set_status_on_exception=False
        ) as span:
            try:
                embedding = await stream.close()
                if embedding.vector is not None and self.satellite_enrolling():
                    entry.embedding = embedding.vector
                if embedding.vector is not None:
                    person, entry.between = await self._identify(embedding.vector)
                if embedding.too_short:
                    span.set_attribute("seneschal.outcome", "speaker.too_short")
                else:
                    known = "speaker.known" if person is not None else "speaker.unknown"
                    span.set_attribute("seneschal.outcome", known)
            except (CompanionUnavailable, SecretsLocked, ValueError) as err:
                log.warning("a request's speaker could not be matched: %s", type(err).__name__)
                span.set_attribute("error.type", type(err).__name__)
                span.set_status(StatusCode.ERROR)
            finally:
                UtteranceLedger.resolve(entry, person)

    async def identify(self, vector: tuple[float, ...]) -> PersonRef | None:
        return (await self._identify(vector))[0]

    async def _identify(
        self, vector: tuple[float, ...]
    ) -> tuple[PersonRef | None, tuple[PersonRef, PersonRef] | None]:
        """The person the voice matched; or, when it was like two people but too close to call
        between them, those two (design 7.3: "Is that Sam or Alex?")."""
        model = self._model()
        if model is None:
            return None, None
        profiles = await self.people.profiles(model)
        settings = self._settings()
        match: Match = best_match(vector, profiles, settings)
        await self.people.record_score(match)
        names = {p.person_id: p.name for p in profiles}
        if match.person_id is not None:
            return PersonRef(id=match.person_id, name=names[match.person_id], source="voice"), None
        if match.best_id is None or match.second_id is None or match.score < settings.threshold:
            return None, None
        first, second = match.best_id, match.second_id
        return None, (
            PersonRef(id=first, name=names[first], source="voice"),
            PersonRef(id=second, name=names[second], source="voice"),
        )

    async def person_for(
        self, character_id: str, text: str, conversation_id: str | None
    ) -> PersonRef | None:
        return (await self.turn(character_id, text, conversation_id, None)).person

    async def turn(
        self, character_id: str, text: str, conversation_id: str | None, device_id: str | None
    ) -> Turn:
        """The person for a conversation request: the voice matched through the ledger, or, in
        a follow-up, the person already known unless a confident match replaces them. On a
        satellite in enrolment, the request is a sample instead."""
        entry = await self.ledger.take(character_id, text)
        session = self._satellite_session(device_id)
        if session is not None:
            return Turn(outcome=await self._enrolment_turn(*session, entry, text))
        person = None
        if entry is not None and entry.person.done() and not entry.person.cancelled():
            person = entry.person.result()
        between = entry.between if entry is not None and person is None else None
        return Turn(
            person=self._follow_up(person, conversation_id),
            matched=person is not None,
            between=between,
        )

    def claim(self, conversation_id: str | None, person: PersonRef) -> None:
        """A person the speaker said they are: kept for the conversation's follow-ups, like a
        voice match (design 7.3). Never a sample for a voice profile."""
        self._follow_up(person, conversation_id)

    async def names(self) -> dict[str, str]:
        """Everyone's name by ID, for hearing claims."""
        return {p.id: p.name for p in await self.people.all()}

    def ready(self) -> bool:
        """Whether voices can be recognised now."""
        return self._model() is not None

    def _follow_up(self, person: PersonRef | None, conversation_id: str | None) -> PersonRef | None:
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
        state = self.enrolment_state(person_id)
        return 0 if state is None else state.samples

    def enrolment_state(self, person_id: str) -> EnrolmentState | None:
        self._expire_enrolments()
        current = self._enrolments.get(person_id)
        if current is None:
            return None
        return EnrolmentState(len(current.vectors), current.satellite, current.prompt)

    async def start_enrolment(
        self, person_id: str, *, satellite: str | None = None, confirmed: bool = False
    ) -> EnrolmentState:
        """Start a person's enrolment afresh: in the browser, or through a satellite, whose
        requests then become samples until it finishes. A child's needs `confirmed`."""
        person = await self.people.get(person_id)
        if person.child and not confirmed:
            raise EnrolmentError(
                "confirmation_needed", "Enrolling a child needs an administrator to confirm it."
            )
        model = self._model()
        if model is None:
            raise EnrolmentError("speaker_id_unavailable", "The speaker ID service is not ready.")
        self._expire_enrolments()
        if satellite is not None and any(
            k != person_id and v.satellite == satellite for k, v in self._enrolments.items()
        ):
            raise EnrolmentError("satellite_busy", "Someone else is enrolling on that satellite.")
        self._enrolments[person_id] = _Enrolment(model, satellite)
        state = self.enrolment_state(person_id)
        assert state is not None
        return state

    async def enrol_sample(
        self, person_id: str, pcm: bytes, rate: int, channels: int
    ) -> SampleResult:
        """Embed one enrolment recording and keep its embedding until the enrolment finishes;
        the recording itself is not kept."""
        person = await self.people.get(person_id)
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
            if person.child:
                raise EnrolmentError(
                    "confirmation_needed", "Enrolling a child needs an administrator to confirm it."
                )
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

    def satellite_enrolling(self) -> bool:
        """Whether anyone is enrolling through a satellite."""
        self._expire_enrolments()
        return any(v.satellite is not None for v in self._enrolments.values())

    def _satellite_session(self, device_id: str | None) -> tuple[str, _Enrolment] | None:
        if device_id is None:
            return None
        self._expire_enrolments()
        for person_id, session in self._enrolments.items():
            if session.satellite == device_id:
                return person_id, session
        return None

    async def _enrolment_turn(
        self, person_id: str, session: _Enrolment, entry: Entry | None, text: str
    ) -> Outcome:
        """One sentence said to a satellite in enrolment: kept when it is the prompt, in a voice
        the speaker ID service could embed; the reply says the next one, and keeps listening."""
        if ends(text, "", listening=True):
            self.cancel_enrolment(person_id)
            return Outcome(key="core.ask.cancelled", ends=True)
        prompt = session.prompt
        vector = entry.embedding if entry is not None else None
        likeness = difflib.SequenceMatcher(None, normalise(text), normalise(prompt)).ratio()
        if vector is None or likeness < PROMPT_LIKENESS or session.model != self._model():
            facts: dict[str, Fact] = {"prompt": TextFact(value=prompt)}
            return Outcome(key="core.enrolment.again", facts=facts, continue_conversation=True)
        session.vectors.append(vector)
        if len(session.vectors) < SATELLITE_SAMPLES:
            return Outcome(
                key="core.enrolment.next",
                facts={
                    "prompt": TextFact(value=session.prompt),
                    "count": CountFact(value=len(session.vectors)),
                    "needed": CountFact(value=SATELLITE_SAMPLES),
                },
                continue_conversation=True,
            )
        try:
            person = await self.people.get(person_id)
            await self.finish_enrolment(person_id)
        except Exception:
            # The sentence was a sample, not a request, so it must not be run as one; and the
            # satellite must answer requests again.
            log.exception("an enrolment through a satellite could not be finished")
            self.cancel_enrolment(person_id)
            return Outcome(key="core.error.internal", severity="error")
        log.info("an enrolment through a satellite finished")
        return Outcome(key="core.enrolment.done", facts={"person": TextFact(value=person.name)})

    def _expire_enrolments(self) -> None:
        now = time.monotonic()
        self._enrolments = {
            k: v for k, v in self._enrolments.items() if now - v.started < ENROLMENT_KEPT_S
        }

    def current_model(self) -> str | None:
        return self._model()
