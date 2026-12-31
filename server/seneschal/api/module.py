"""The interfaces between the core and its modules (ADR-003).

A module is a class with a manifest, a settings model, and a lifecycle. Kind-specific
behaviour is a protocol the module also implements: `SttProvider`, `TtsProvider`, `Skill`,
`Responder`, `IntentRecognizer`.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Callable, Collection, Mapping, Sequence
from typing import ClassVar, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field
from whenever import Instant

from seneschal.api.context import RequestContext
from seneschal.api.display import DisplayClient, DisplayClients
from seneschal.api.health import Health
from seneschal.api.manifest import Manifest, ToolSpec
from seneschal.api.outcome import Outcome


class NoSettings(BaseModel):
    """Settings model for a module without settings."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class HomeAssistantError(Exception):
    """Home Assistant answered a command with an error."""

    def __init__(self, code: str, message: str, key: str | None = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        #: Home Assistant's own name for the error, whatever the language; most have none.
        self.key = key


class HomeAssistantUnavailable(Exception):
    """There is no connection to Home Assistant."""


class HomeAssistant(Protocol):
    """The part of the core's Home Assistant connection a module may use (design 9.1)."""

    @property
    def connected(self) -> bool: ...

    async def command(self, type_: str, **payload: object) -> object:
        """Send a WebSocket command and return its result.

        Raises `HomeAssistantError` on an error result and `HomeAssistantUnavailable` when
        there is no connection."""
        ...

    async def follow(
        self, handler: Callable[[dict[str, object]], None], type_: str, **payload: object
    ) -> Callable[[], None]:
        """Send a subscription command, and call `handler` with each event until the function
        returned is called. It is subscribed again after every reconnection. Raises as `command`
        does when it cannot be subscribed now, and is then not followed."""
        ...


class AreaRef(BaseModel):
    """A Home Assistant area: a room (design 8)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    #: What else it is called.
    aliases: tuple[str, ...] = ()
    floor_id: str | None = None


class FloorRef(BaseModel):
    """A Home Assistant floor, which has areas."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    aliases: tuple[str, ...] = ()


class KnownPerson(BaseModel):
    """Someone that the administrator added on the People page."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str


class SatellitePlace(BaseModel):
    """A voice satellite and the room Seneschal gives it: Home Assistant's area, or the
    administrator's override (design 8)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    device_id: str
    entity_id: str
    name: str
    area_id: str | None


class SatelliteState(BaseModel):
    """A voice satellite's state in Home Assistant: `idle`, `listening`, `processing`,
    `responding`, or `unavailable`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    entity_id: str
    state: str


class Places(Protocol):
    """The rooms and satellites the core knows, from Home Assistant's registries. Read-only."""

    def areas(self) -> Sequence[AreaRef]: ...

    def floors(self) -> Sequence[FloorRef]: ...

    def satellites(self) -> Sequence[SatellitePlace]:
        """The satellites, by name; those that the administrator chose to hold their rooms' timers
        come first."""
        ...

    def quiet_until(self, area_id: str | None, at: Instant | None = None) -> Instant | None:
        """When the quiet time that is on in a room at a moment, now unless given, ends; None when
        none is. Nothing is said in it then that nobody there asked for, except in an emergency
        and what somebody asked for in that very room, such as a timer to ring there."""
        ...

    def room_of(self, entity_id: str) -> str | None:
        """The area ID of an entity's own area in Home Assistant, else its device's."""
        ...

    def satellite_state(self, entity_id: str) -> str | None:
        """A satellite's last known state; None before Home Assistant has said."""
        ...

    def follow_satellites(self, callback: Callable[[SatelliteState], None]) -> Callable[[], None]:
        """Call `callback` as satellites' states change; returns what stops it."""
        ...


def area_of(client: DisplayClient, places: Places) -> str | None:
    """The room a display client is in: the one the administrator gave it, else its satellite's."""
    if client.area_id:
        return client.area_id
    device = client.satellite_device_id
    return next((p.area_id for p in places.satellites() if p.device_id == device), None)


class Activity(BaseModel):
    """The core at work on a request: `thinking` when one arrives, `answered` with the reply's
    words decided. Never the person. `announcing` when a character is about to say something there
    that nobody asked for just then, such as that a timer has finished.

    Later, for the satellite where a character last spoke: `changed` when its name, accent or
    pictures do, `removed` when it is deleted."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    phase: Literal["thinking", "answered", "announcing", "changed", "removed"]
    character_id: str
    character_name: str
    accent: str | None = None
    #: The character's portrait path for display clients, which changes with the portrait.
    portrait: str | None = None
    #: The same for its pictures of states and moods, by name.
    portraits: dict[str, str] = Field(default_factory=dict[str, str])
    device_id: str | None = None
    #: The request this is about: each has a higher number than the one before.
    turn: int = 0
    #: What was heard (`thinking`), or what is said, which may be nothing (`answered`).
    text: str = ""
    #: The mood of what is said (`answered`, `announcing`): one of `portraits`, or None.
    mood: str | None = None
    #: Whether the satellite listens again after the reply.
    listening: bool = False
    #: When that is only in case there is more: how long to wait for someone to speak.
    wait_s: float | None = None


class ActivityFeed(Protocol):
    def follow(self, callback: Callable[[Activity], None]) -> Callable[[], None]:
        """Call `callback` as requests arrive and are answered; returns what stops it."""
        ...

    def last(self, device_id: str) -> Activity | None:
        """The last activity on a satellite that says who its character is, which is any but
        `thinking`; None if none has spoken there since the core started."""
        ...


class FeedbackBox(Protocol):
    """Where someone's word that a reply was wrong goes, for the administrator."""

    @property
    def ready(self) -> bool:
        """Whether a report could be kept now."""
        ...

    def last(self, context: RequestContext) -> str | None:
        """The last request on the same satellite or chat, as it was heard; None when there was
        none lately."""
        ...

    async def send(self, context: RequestContext, expected: str) -> bool:
        """Report that request, with what the person expected; False if it was not kept."""
        ...


class Announced(BaseModel):
    """How an announcement or a question on a satellite went."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: `busy`: the satellite was already announcing something. `no_answer`: a question was
    #: asked and nobody replied. `cannot_ask`: it can speak, but cannot listen for a reply.
    #: `failed`: it is away, or cannot announce.
    result: Literal["said", "busy", "no_answer", "cannot_ask", "failed"]
    #: What was replied to a question, as it was heard.
    answer: str | None = None


class Announcements(Protocol):
    """Speaking on a satellite nobody has just spoken to, in the words of the character who
    answers there (ADR-005) and its voice."""

    async def say(self, entity_id: str, outcome: Outcome, *, urgent: bool = False) -> Announced:
        """Say an outcome on a satellite, and return when it has been said. One that is listening
        or answering is waited for, up to 15 seconds; an `urgent` announcement does not wait."""
        ...

    async def ask(self, entity_id: str, outcome: Outcome) -> Announced:
        """The same with a question, then listen for the reply without the wake word."""
        ...


class Rehearsal(BaseModel):
    """What would come of a request, which was not run (`Requests.rehearse`)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Why nothing would, as the outcome that says so; None where it would be done or answered.
    instead: Outcome | None = None
    #: Whether it only asks something, and would change nothing.
    reads: bool = False


class Carried(BaseModel):
    """What came of a request, or of one of several in a sentence (`Requests.carry_out`)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    outcome: Outcome
    #: Whether it only asked something: the outcome is the answer.
    reads: bool = False


class Requests(Protocol):
    """Requests that nobody makes just now, such as one for later."""

    def characters(self) -> Mapping[str, str]:
        """The characters' names, by their IDs."""
        ...

    def matches(
        self, text: str, context: RequestContext, without: Collection[str] = ()
    ) -> tuple[tuple[IntentMatch, ToolSpec], ...]:
        """The tools that a text would be tried as, best first, but for some; nothing is run."""
        ...

    async def rehearse(self, text: str, context: RequestContext) -> Rehearsal:
        """What would come of a text if the character of the request at hand was asked for it in
        the same place by nobody in particular. Nothing is run."""
        ...

    async def carry_out(
        self, text: str, character_id: str, place: SatellitePlace | None, area_id: str | None
    ) -> tuple[Carried, ...]:
        """Do what a text asks for as if it had been said to a character in that room, on that
        satellite where there is one, by nobody in particular. What it may do is what that
        character may. Nothing is said, and no question waits for an answer."""
        ...


class ModuleHost(Protocol):
    """What the core offers a module while it runs."""

    @property
    def logger(self) -> logging.Logger: ...

    @property
    def home_assistant(self) -> HomeAssistant: ...

    @property
    def places(self) -> Places: ...

    @property
    def displays(self) -> DisplayClients: ...

    @property
    def activity(self) -> ActivityFeed: ...

    @property
    def feedback(self) -> FeedbackBox: ...

    @property
    def announcements(self) -> Announcements: ...

    @property
    def requests(self) -> Requests: ...

    async def people(self) -> Sequence[KnownPerson]:
        """The people that Seneschal knows, for requests that name one: "what is Sam doing?" Who is
        speaking is in the request's context."""
        ...

    async def note(self) -> str:
        """What the module noted for itself with `keep_note`, also before a restart; else empty."""
        ...

    async def keep_note(self, note: str) -> None:
        """Keep one short note, instead of the one before. For where the module was, not for what
        somebody said or did: it is not encrypted, and is in every backup."""
        ...

    def may_control(self, entity_id: str) -> bool:
        """Whether the administrator lets Seneschal's own tools control an entity (ADR-012
        point 5). Nothing may be while the module that keeps that list is off."""
        ...

    async def delegate(self, text: str, context: RequestContext) -> Outcome:
        """What comes of a request to Home Assistant's own agent, put in `text`, for the character,
        the satellite and the conversation of the one at hand. For a tool that `delegates`: what
        Home Assistant has no words for as it was said, it may have in others. The character needs
        the same permission as for any request that is passed on."""
        ...

    def refusal(self, context: RequestContext) -> Outcome | None:
        """What `delegate` answers a character that may not have requests passed on to Home
        Assistant; None where it may. For a tool that `delegates` and does some of it itself: it
        asks before it acts, so that what the character may do does not depend on the way."""
        ...

    def report_health(self, health: Health) -> None: ...


class Module[S: BaseModel](ABC):
    """Base class for every module. `S` is its settings model."""

    settings_model: ClassVar[type[BaseModel]] = NoSettings

    def __init__(self, host: ModuleHost, settings: S) -> None:
        self.host = host
        self.settings = settings

    @classmethod
    @abstractmethod
    def manifest(cls) -> Manifest:
        """The module's manifest, available without starting it."""

    async def start(self) -> None:  # noqa: B027 - optional hook
        """Start the module. Raising leaves only this module down."""

    async def stop(self) -> None:  # noqa: B027 - optional hook
        """Stop the module and release its connections."""

    @abstractmethod
    def health(self) -> Health:
        """The module's current health."""


class AudioFormat(BaseModel):
    """Raw PCM audio's format."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rate: int
    width: int
    channels: int


class SttSession(Protocol):
    """One utterance on its way to an upstream speech-to-text server."""

    async def feed(self, audio: bytes, fmt: AudioFormat) -> None: ...

    async def finish(self) -> str:
        """Signal the end of audio and return the transcript."""
        ...

    async def abort(self) -> None: ...


@runtime_checkable
class SttProvider(Protocol):
    """A module of kind `stt`."""

    async def open_session(self, language: str | None) -> SttSession: ...


@runtime_checkable
class SttTester(Protocol):
    """An `stt` module that can have one server transcribe a sample, used or not. Optional."""

    async def test_server(
        self, uri: str, audio: bytes, fmt: AudioFormat, language: str | None, timeout_s: float
    ) -> str:
        """The transcript. Raises ValueError for a server's address that cannot be one, and
        ConnectionError, OSError or TimeoutError when the server gives none."""
        ...


class Voice(BaseModel):
    """A character's voice on the text-to-speech servers (design 7.2)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    speaker: str | None = None
    volume: float = 1.0


class SpeechChunk(BaseModel):
    """A piece of synthesised audio."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    fmt: AudioFormat
    audio: bytes
    #: The voice that spoke it, when it stands in for the one asked for.
    substitute: str | None = None


@runtime_checkable
class TtsProvider(Protocol):
    """A module of kind `tts`."""

    def synthesize(
        self,
        text: str,
        voice: Voice,
        language: str | None,
        *,
        first_audio_timeout_s: float | None = None,
    ) -> AsyncIterator[SpeechChunk]:
        """Stream the speech of `text`. Raises `SpeechUnavailable` before any audio if no server
        can speak it. `first_audio_timeout_s` overrides the module's own limit on waiting for the
        first audio, for a caller that can wait longer than a conversation, such as a preview of
        a voice the server must first fetch or load."""
        ...


@runtime_checkable
class SubstituteSpeaker(Protocol):
    """A `tts` module that can speak in another voice when the one asked for cannot speak, so
    that a reply is still heard in words (design 6.4). Optional: with a provider that lacks it,
    the character's fallback line is played instead."""

    def synthesize_or_substitute(
        self, text: str, voice: Voice, language: str | None
    ) -> AsyncIterator[SpeechChunk]:
        """As `TtsProvider.synthesize`, but if no server can speak in `voice`, in another voice
        for `language`, named in each chunk's `substitute`."""
        ...


class VoiceOption(BaseModel):
    """A voice a text-to-speech server offers, for the panel's voice choice (design 5.1)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    description: str = ""
    languages: tuple[str, ...] = ()
    speakers: tuple[str, ...] = ()
    installed: bool = True


@runtime_checkable
class VoiceCatalogue(Protocol):
    """A `tts` module that can list the voices its servers offer. Optional: a provider without
    it still speaks, and the panel then asks for a voice name."""

    async def voice_options(self) -> list[VoiceOption]: ...


class VoiceCheck(BaseModel):
    """Whether one server spoke a voice, from a check an administrator ran (design 5.1)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    server: str
    listed: bool
    ready: bool
    first_audio_ms: int | None = None
    problem: str | None = None


@runtime_checkable
class ServerStates(Protocol):
    """A module that calls upstream servers and can say whether each answered its last call: for
    the availability metric (ADR-022 point 2). Optional. A server not yet called counts as up."""

    def server_states(self) -> Mapping[str, bool]: ...


@runtime_checkable
class VoiceChecker(Protocol):
    """A `tts` module that can ask each of its servers to speak a voice, so that a server which
    downloads or loads a voice on first use has it ready before a reply needs it. Optional."""

    async def check_voice(
        self, text: str, voice: Voice, language: str | None, timeout_s: float
    ) -> list[VoiceCheck]: ...


class ReadyVoice(BaseModel):
    """A voice to keep ready on every server, with the text that readies it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    voice: Voice
    language: str | None = None
    text: str


@runtime_checkable
class VoiceKeeper(Protocol):
    """A `tts` module that keeps voices ready by itself: when a voice joins the list, and when a
    server comes back after being unreachable, such as after a restart. Optional."""

    def keep_ready(self, voices: Sequence[ReadyVoice]) -> None: ...


class SpeechUnavailable(Exception):
    """No upstream server could speak the text."""


class LinePreview(BaseModel):
    """One line of an outcome's lines in a pack, as the pack editor previews it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: The variant's place in the outcome's list, and the line's place in its `say` list.
    group: int
    line: int
    source: str
    #: The line rendered with the facts, as reply markup; None when it would not be used.
    text: str | None = None
    #: Why the line would not be used with these facts, or what is wrong with it.
    reason: str | None = None
    #: What looks wrong even when the line is used, such as a condition naming a fact the
    #: outcome does not carry, with the likely name when there is one.
    warnings: tuple[str, ...] = ()


class Reference(BaseModel):
    """A way a pack can use one of an outcome's facts, or the request's context, and what it
    gives with the facts at hand."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: `line` for a placeholder in a line (`{now:time}`), `condition` for a name in a `when`
    #: condition (`facts.now`).
    kind: Literal["line", "condition"]
    #: Exactly what to write.
    text: str
    #: What it gives: the words a placeholder says, or the value a condition compares, written
    #: as a condition would write it; None when it gives nothing with these facts.
    value: str | None
    #: The fact it comes from; None for the request's context and person.
    fact: str | None = None


@runtime_checkable
class PackEditor(Protocol):
    """A `responder` whose response packs the panel can check and preview before saving
    (design 6.2). Optional."""

    def check_pack(self, text: str) -> list[str]:
        """The problems in a pack's JSON text; empty when it would load cleanly."""
        ...

    def preview_lines(
        self, text: str, key: str, outcome: Outcome, context: RequestContext
    ) -> list[LinePreview]:
        """Each line written for `key` in the pack, rendered with `outcome`'s facts."""
        ...

    def references(self, outcome: Outcome, context: RequestContext) -> list[Reference]:
        """Every placeholder and condition name the outcome's facts and the context offer,
        with what each gives."""
        ...


@runtime_checkable
class Skill(Protocol):
    """A module of kind `skill`: runs its tools and returns outcomes."""

    async def run(
        self, tool_id: str, arguments: Mapping[str, object], context: RequestContext
    ) -> Outcome: ...


#: What a satellite can do when a timer kept elsewhere finishes: ring as for its own, only say so,
#: or neither.
type Rings = Literal["rings", "speaks", "no"]


@runtime_checkable
class RingChecker(Protocol):
    """A skill that rings timers in other rooms, for the panel to say where it can. Optional."""

    async def ringing(self) -> Mapping[str, Rings]:
        """By satellite device ID. Raises `HomeAssistantError` or `HomeAssistantUnavailable`."""
        ...


@runtime_checkable
class ControlList(Protocol):
    """The module that keeps what Seneschal's own tools may control (ADR-012 point 5)."""

    def may_control(self, entity_id: str) -> bool: ...


class PlayerRef(BaseModel):
    """A music player in Home Assistant, for the administrator to choose."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    area_id: str | None


@runtime_checkable
class MusicPlayers(Protocol):
    """A skill that plays music on Home Assistant's players. Optional."""

    async def players(self) -> Sequence[PlayerRef]:
        """The players it may use, by name. Raises `HomeAssistantError` or
        `HomeAssistantUnavailable`."""
        ...


class SettingChoice(BaseModel):
    """A value a setting may have, with the name people know it by."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    value: str
    name: str


@runtime_checkable
class SettingChoices(Protocol):
    """A module that knows what some of its settings may be, such as one of Home Assistant's
    lists. Such a setting has the format `module-choice` in the settings' JSON Schema, and one with
    a choice for each person `module-choice-per-person`: a map from their IDs. Optional."""

    async def setting_choices(self, field: str) -> Sequence[SettingChoice]:
        """What a setting may be, by name. Raises `HomeAssistantError` or
        `HomeAssistantUnavailable`."""
        ...


class AlertDevice(BaseModel):
    """Something in Home Assistant that can be told of an alert."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    #: Whether it can sound even while it is silenced.
    critical: bool


@runtime_checkable
class Alerter(Protocol):
    """A skill that can tell devices of an emergency, for the panel to list and test. Optional."""

    async def alert_devices(self) -> Sequence[AlertDevice]:
        """The devices to choose from. Raises `HomeAssistantError` or
        `HomeAssistantUnavailable`."""
        ...

    async def test_alert(self, device: str) -> None:
        """Send one device a test, as an alert would be sent. Raises as `alert_devices` does."""
        ...


@runtime_checkable
class SelectiveTools(Protocol):
    """A skill some of whose tools are for one place only, such as one display's. Optional: the
    core asks before it looks at whether the character may use the tool or who is speaking, so
    that nobody is refused, or asked who they are, for a tool their request is not for. So may one
    whose sentences take more than it does, such as a sum's "what is" and anything."""

    def not_for(
        self, tool_id: str, arguments: Mapping[str, object], context: RequestContext
    ) -> Outcome | None:
        """None when the request is for this tool, as its words say; else what to say if nothing
        else understands it: `DECLINED` for nothing."""
        ...


@runtime_checkable
class Rewording(Protocol):
    """A skill that requests are passed on to, and that may need one in other words than were said.
    Optional: the core asks when other skills' tools understood a request but passed it on."""

    async def reword(self, calls: Sequence[IntentMatch], context: RequestContext) -> Sequence[str]:
        """How to put `context.text`, which these calls are what it means: each to be tried until
        one is understood. None when nothing that the skill passes requests to does it."""
        ...


@runtime_checkable
class OwnSentences(Protocol):
    """A skill that requests are passed on to, and that knows which of them an administrator wrote
    a sentence for there. Optional: the core asks before a tool that `delegates` runs."""

    async def written(self, context: RequestContext) -> bool:
        """Whether there is such a sentence for `context.text`, as it was said."""
        ...


@runtime_checkable
class Rehearsing(Protocol):
    """A skill that requests are passed on to, and that can say what it would make of one, for the
    panel. Optional."""

    async def rehearse(
        self, text: str, context: RequestContext, stand_ins: Collection[str] = ()
    ) -> Sequence[str | Outcome]:
        """For each thing that a request wants, in turn, what the skill would ask for, or what
        would come of it instead; nothing is run. The `stand_ins` are words in it that stand for
        whatever is said in their place. Raises `HomeAssistantError` or
        `HomeAssistantUnavailable`."""
        ...


#: Whether some words are a request as they stand: yes; likely, since they begin as one and are
#: about a home, though not in words that the skill has; perhaps, when they name something that
#: may not be in one; open, when that is for later and so may be what is said after it, as in "in
#: ten minutes turn off the lights"; or no.
Standing = Literal["yes", "likely", "perhaps", "open", "no"]


@runtime_checkable
class Separating(Protocol):
    """A skill that requests are passed on to, and that can tell a request to it from the rest of
    one, for a sentence with several. Optional: without it, or `Rehearsing`, a sentence is taken
    apart only where the other skills' tools take every part."""

    async def standing(self, text: str, context: RequestContext) -> Standing:
        """Whether a text is one request as it stands, such as "turn off the hall lights", and not
        only what one is about, such as "the hall lights"; nothing is run."""
        ...


@runtime_checkable
class Responder(Protocol):
    """A module of kind `responder`: words outcomes in a character's voice (design 6.2).

    The core reads each character's packs and hands them over as text, keyed by locale, so that a
    responder never reads the data directory itself. `respond` returns reply markup, or None when
    the character has no line for the outcome; the core then uses its plain responder. Without
    `catch_all`, the character's line for anything at all, such as "Done.", is not one: the core
    has words that say more.
    """

    def load_packs(self, character_id: str, packs: Mapping[str, str]) -> tuple[str, ...]:
        """Replace the character's packs; returns the problems found, empty when all is well."""
        ...

    def respond(
        self, outcome: Outcome, context: RequestContext, *, catch_all: bool = True
    ) -> str | None: ...


@runtime_checkable
class SharedPacks(Protocol):
    """A responder that also takes lines for every character: used for an outcome the
    character's own pack has no line for, before a more general key's line. Optional."""

    def load_shared_packs(self, packs: Mapping[str, str]) -> tuple[str, ...]:
        """Replace the shared packs, keyed by locale; returns the problems found."""
        ...


@runtime_checkable
class SharedLines(Protocol):
    """A skill whose outcomes an administrator words for every character at once. Optional."""

    def shared_packs(self) -> Mapping[str, str]:
        """Those lines as packs, keyed by locale."""
        ...


type ArgumentValue = str | int | float | bool


class IntentMatch(BaseModel):
    """A request matched to a tool call by an intent module (design 3.3, step 5)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tool_id: str
    arguments: dict[str, ArgumentValue] = Field(default_factory=dict[str, ArgumentValue])


@runtime_checkable
class IntentRecognizer(Protocol):
    """A module of kind `intent`: matches a transcript to one of the running tools.

    The core hands over every sentence source as text, keyed by source name and then by locale,
    with the specs of the tools that are running; a match names one of those tools. The core tries
    the matches in turn until one answers, since a tool may pass a request on.
    """

    def load_sentences(
        self, sources: Mapping[str, Mapping[str, str]], tools: Mapping[str, ToolSpec]
    ) -> tuple[str, ...]:
        """Replace all sentences; returns the problems found, empty when all is well."""
        ...

    def recognize(self, text: str, context: RequestContext) -> tuple[IntentMatch, ...]:
        """Each tool whose sentences the text matches, once, best first."""
        ...


@runtime_checkable
class LastResortRecognizer(Protocol):
    """An `intent` module that matches the sentences that are tried last apart from the others:
    all those of `last_resort` tools, and those of other tools that are marked so. Optional: without
    one, they are never matched."""

    def recognize_last(self, text: str, context: RequestContext) -> tuple[IntentMatch, ...]:
        """The tools with such a sentence that the text matches, best first. `recognize` leaves
        these sentences out."""
        ...


class SentenceState(BaseModel):
    """How the loaded sentences stand, for the panel."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    problems: tuple[str, ...] = ()
    #: Tools whose sentences the module's settings leave unmatched.
    disabled_tools: tuple[str, ...] = ()


@runtime_checkable
class SentenceEditor(Protocol):
    """An `intent` module whose sentences the panel can check before saving. Optional."""

    def sentence_state(self) -> SentenceState: ...

    def sentence_problem(self, tool: ToolSpec, locale: str, sentence: str) -> str | None:
        """Why the sentence cannot call the tool, or None when it can."""
        ...


class Claim(BaseModel):
    """A person a request says is speaking: "it's Sam", "this is Sam", "I'm Sam" (design 7.3).
    Context, never authorisation (ADR-006)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: The person named, from the people offered; None only for an answer that named someone
    #: who is not among them.
    person_id: str | None
    #: The rest of the request, without the claim; empty when the claim was all of it.
    text: str


@runtime_checkable
class ClaimRecognizer(Protocol):
    """An `intent` module that also hears claims. Optional: without one, nobody can say who
    they are."""

    def claim(
        self,
        text: str,
        context: RequestContext,
        people: Mapping[str, str],
        *,
        answer: bool = False,
    ) -> Claim | None:
        """The claim in a request, given the people by ID and name; None when there is none.

        With `answer`, the text answers "who's asking?": the name alone counts, and a claim
        naming someone not among the people gives a Claim without a person.
        """
        ...
