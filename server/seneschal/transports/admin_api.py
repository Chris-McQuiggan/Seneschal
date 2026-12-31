"""The Admin API, private to the bundled panel, and the panel's static files (ADR-014, ADR-023).

Every request under `/api/admin/` except reading the setup state, creating the first account and
signing in needs a session. A request that changes something must carry the session's CSRF token
in `X-CSRF-Token`, and is refused if its `Origin` is another site's.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
from collections.abc import Awaitable, Callable, Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal, cast
from urllib.parse import urlparse

import seneschal_surface as surface
from aiohttp import BodyPartReader, web
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError
from pydantic.json_schema import models_json_schema
from whenever import Instant

import seneschal_wire as wire
from seneschal import __version__
from seneschal.api import (
    AlertDevice,
    Alerter,
    Fact,
    Health,
    HomeAssistantError,
    HomeAssistantUnavailable,
    LinePreview,
    MusicPlayers,
    PersonNeed,
    Reference,
    RingChecker,
    Rings,
    ServerStates,
    SettingChoices,
    TextFact,
    Voice,
    VoiceCheck,
    VoiceOption,
    WorldState,
)
from seneschal.core import ha_sentences, markup, speech
from seneschal.core.accounts import LIFETIME_MS, Account, AccountError, Session
from seneschal.core.backup import (
    PASSPHRASE_MAX,
    BackupError,
    BackupManifest,
    cancel_restore,
    pending_restore,
    stage_undo,
    undo_available,
)
from seneschal.core.capture import CAPTURE_SETTINGS, Captured, CaptureSettings
from seneschal.core.characters import (
    ARCHIVE_MAX_TOTAL,
    PORTRAIT_FILE,
    PORTRAIT_NAME,
    PORTRAITS_MAX,
    ArchivedCharacter,
    ArchiveSummary,
    Character,
    CharacterDraft,
    CharacterError,
    portrait_problem,
    shipped_cast,
)
from seneschal.core.companions import KINDS, NewPairing, Pairing, PairingError, in_use
from seneschal.core.config import CORE_SETTINGS, HA_TOKEN_SECRET, CoreSettings
from seneschal.core.displays import (
    DISPLAY_MEMORY,
    DISPLAY_MODULE,
    PRESENCE_MODULE,
    DisplayError,
    DisplayMemory,
    DisplayName,
    DisplayPairing,
    DisplayPlace,
    NewDisplay,
)
from seneschal.core.export import HEADERS_SECRET, HeadersError, parse_headers
from seneschal.core.ha_setup import HaSetupError, SetupReport, pipeline_name
from seneschal.core.identity import (
    MAX_SAMPLES,
    MIN_SAMPLES,
    PROMPTS,
    SATELLITE_SAMPLES,
    EnrolmentState,
)
from seneschal.core.listening import (
    LISTENING_SETTINGS,
    ListeningMode,
    ListeningSettings,
)
from seneschal.core.metrics import MONITORING_SETTINGS, MonitoringSettings
from seneschal.core.modules import LoadedModule, settings_key
from seneschal.core.monitoring import MonitoringToken, NewMonitoringToken
from seneschal.core.packs import CatalogueEntry
from seneschal.core.passkeys import Passkey, Site
from seneschal.core.people import (
    IDENTITY_SETTINGS,
    PERSON_NEEDS,
    IdentitySettings,
    PeopleError,
    Person,
    PersonDraft,
    PersonNeeds,
    Score,
)
from seneschal.core.phrases import PhraseSettings
from seneschal.core.quiet import QUIET_SETTINGS, QuietTimes
from seneschal.core.rooms import ROOM_SETTINGS, RoomSettings
from seneschal.core.satellites import (
    AreaOut,
    Assignment,
    AssignmentResult,
    SatelliteError,
    SatelliteOut,
)
from seneschal.core.sentences import (
    MAX_LENGTH,
    MAX_SENTENCES,
    PANEL_SOURCE,
    SentencesError,
)
from seneschal.core.settings import RETENTION_SETTINGS, RetentionSettings
from seneschal.core.settings_export import (
    SectionCheck,
    SettingsImportError,
    changes,
    check,
    document,
    fingerprint,
)
from seneschal.core.tracing import SpanOut, TraceSummary
from seneschal.core.updates import UPDATE_SETTINGS, UpdateSettings, UpdateState
from seneschal.core.vault import SecretsLocked
from seneschal.core.world import (
    LICENCE_MAX,
    LORE_MAX,
    WORLD_SETTINGS,
    BridgesFile,
    CalendarFile,
    Hemisphere,
    World,
    WorldError,
    WorldInfo,
    WorldMeta,
    WorldSettings,
    read_archive,
    read_world,
    world_texts,
    write_archive,
)
from seneschal.modules.skill_reminders import RemindersSettings
from seneschal.modules.skill_timers import TimersSettings
from seneschal.modules.stt_wyoming import WyomingSttSettings
from seneschal.modules.tts_wyoming import WyomingTtsSettings
from seneschal.transports.character_endpoint import program_names

if TYPE_CHECKING:
    from seneschal.core.app import Core, TriedSentence
    from seneschal.core.ha_sentences import Asked

log = logging.getLogger(__name__)

PREFIX = "/api/admin"
COOKIE = "seneschal_session"
_OPEN = {
    ("GET", f"{PREFIX}/setup"),
    ("POST", f"{PREFIX}/setup"),
    ("GET", f"{PREFIX}/session"),
    ("POST", f"{PREFIX}/session"),
    ("POST", f"{PREFIX}/session/passkey/begin"),
    ("POST", f"{PREFIX}/session/passkey"),
}
_SAFE = {"GET", "HEAD", "OPTIONS"}
_DEVICE = "[A-Za-z0-9_.-]{1,128}"
CALLS_MODULE = "core.skill.calls"
MUSIC_MODULE = "core.skill.music_assistant"
TIMERS_MODULE = "core.skill.timers"
REMINDERS_MODULE = "core.skill.reminders"
STT_MODULE = "core.stt.wyoming"
TTS_MODULE = "core.tts.wyoming"
#: How far ahead the world page lists what is on.
COMING_DAYS = 60
_LOCALE = "[a-z]{2,3}(?:-[A-Z]{2})?"
_ID = "[a-z][a-z0-9_-]{0,31}"
# The well-known URL for changing passwords, and the panel page it leads to (ADR-023 10).
CHANGE_PASSWORD_URL = "/.well-known/change-password"
CHANGE_PASSWORD_PAGE = "/accounts?change-password=1"
_SESSION = web.RequestKey("session", Session)
_STATUS = {
    "rate_limited": 429,
    "sign_in_failed": 401,
    "code_needed": 401,
    "code_wrong": 403,
    "code_locked": 503,
    "two_step_on": 409,
    "two_step_off": 409,
    "no_authenticator": 409,
    "passkey_unknown": 401,
    "passkey_wrong": 401,
    "passkey_expired": 409,
    "passkeys_unavailable": 409,
    "enough_passkeys": 409,
    "setup_code_wrong": 401,
    "setup_done": 409,
    "name_taken": 409,
    "not_found": 404,
    "exists": 409,
    "invalid_portrait": 422,
    "portrait_needed": 409,
    "too_many_portraits": 409,
    "last_account": 409,
    "password_wrong": 403,
    "no_such_slot": 422,
    "unknown_option": 422,
    "state_unknown": 409,
    "state_expired": 409,
    "ha_not_set_up": 409,
    "ha_sign_in_failed": 502,
    "ha_unreachable": 502,
    "last_character": 409,
    "speech_unavailable": 503,
    "invalid_pack": 422,
    "invalid_archive": 422,
    "invalid_locale": 422,
    "invalid_sentence": 422,
    "intent_off": 409,
    "unreadable": 409,
    "packs_unavailable": 503,
    "not_read_only": 409,
    "sample_failed": 504,
    "speaker_id_unavailable": 503,
    "sample_too_long": 413,
    "enough_samples": 409,
    "not_enough_samples": 409,
    "model_changed": 409,
    "satellite_busy": 409,
    "confirmation_needed": 403,
}
HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        # Voice previews play the audio the core sent from a blob: URL the panel makes.
        "media-src 'self' blob:; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}

type Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


class Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SetupState(Model):
    needs_account: bool
    #: Whether any passkey works on the host name the panel was opened by (ADR-027).
    passkeys: bool
    #: This run of the core: it changes at every start, so the panel can tell a restarted core
    #: from one that has not stopped yet.
    run: str


class SetupRequest(Model):
    code: str = Field(max_length=64)
    name: str = Field(max_length=256)
    password: str = Field(max_length=4096)


class SignIn(Model):
    name: str = Field(max_length=256)
    password: str = Field(max_length=4096)
    #: From the authenticator app, or a recovery code; asked for with `code_needed` (ADR-027).
    code: str | None = Field(default=None, max_length=64, repr=False)


class AccountOut(Model):
    id: int
    name: str
    created_ms: int
    two_step: bool
    #: Recovery codes not used yet.
    recovery_codes: int


class SessionOut(Model):
    account: AccountOut
    csrf: str


class NewAccount(Model):
    name: str = Field(max_length=256)
    password: str = Field(max_length=4096)


class PasswordChange(Model):
    current: str = Field(max_length=4096)
    new: str = Field(max_length=4096)


class PasswordCheck(Model):
    """The signed-in administrator's own password, for a step that asks for it again."""

    password: str = Field(max_length=4096, repr=False)


class NewAuthenticatorOut(Model):
    secret: str
    uri: str


class AuthenticatorCode(Model):
    code: str = Field(max_length=64, repr=False)


class RecoveryCodesOut(Model):
    codes: list[str]


class PasskeyOut(Model):
    id: int
    name: str
    #: The host name it works on.
    host: str
    created_ms: int
    last_used_ms: int | None


class PasskeysOut(Model):
    #: The host name a new passkey would work on; null where the panel cannot offer one, such as
    #: at an IP address.
    host: str | None
    passkeys: list[PasskeyOut]


class PasskeyOptions(Model):
    """What to ask the browser for, as WebAuthn's JSON."""

    options: dict[str, Any]


class NewPasskey(Model):
    name: str = Field(max_length=256)
    #: The browser's answer, as WebAuthn's RegistrationResponseJSON.
    credential: dict[str, Any] = Field(repr=False)


class PasskeySignIn(Model):
    #: The browser's answer, as WebAuthn's AuthenticationResponseJSON.
    credential: dict[str, Any] = Field(repr=False)


class CoreSettingsOut(Model):
    value: CoreSettings
    json_schema: dict[str, Any]
    ha_token_set: bool
    secrets_unlocked: bool


class MonitoringOut(Model):
    value: MonitoringSettings
    #: Whether headers for the OTLP receiver are stored; never the headers themselves.
    otlp_headers_set: bool
    secrets_unlocked: bool


class MonitoringIn(Model):
    value: MonitoringSettings
    #: The OTLP receiver's headers, one `Name: value` a line; empty removes them, absent keeps
    #: them.
    otlp_headers: str | None = Field(default=None, max_length=8192)


class CoreSettingsIn(Model):
    value: CoreSettings
    ha_token: str | None = Field(default=None, max_length=4096)


class AuditEntry(Model):
    at_ms: int
    actor: str
    action: str
    detail: dict[str, Any]


class TlsOut(Model):
    fingerprint: str | None
    self_signed: bool


class CompanionOut(Model):
    """A kind of companion service: whether it is set up (paired with another host, or this
    host's pairing used) and connected, and its own health."""

    kind: wire.Kind
    paired: bool
    connected: bool
    version: str | None
    address: str | None
    connected_ms: int | None
    state: Literal["ok", "degraded", "down"] | None
    reason: str
    model: str
    #: Why the last one to connect was refused, until one is welcomed.
    refusal: str | None


class CompanionsOut(Model):
    companions: list[CompanionOut]
    pairings: list[Pairing]
    version: str
    fingerprint: str | None


class PairingCreated(Model):
    """A new pairing, with its token: shown this once and never again."""

    pairing: Pairing
    token: str
    fingerprint: str | None


class DisplayCommandOut(Model):
    """A voice command a display client declared."""

    id: str
    description: str
    #: Its sentences in the core's languages, as the client wrote them; for one of Seneschal's own
    #: actions, examples of what to say.
    sentences: list[str]
    #: Whether Seneschal offers it to voice (`core.skill.display` `disabled_commands`).
    voice: bool
    #: Why the client says it is not available on its screen now; None when it is.
    unavailable: str | None
    #: Whether the client wants to know who asked.
    person: bool = False


class DisplayVoice(Model):
    """What Seneschal does with a display client's voice commands and presence."""

    disabled_commands: list[str] = Field(default_factory=list[str], max_length=64)
    #: The delay from the satellite's reply starting to the display showing it speaking.
    speaking_offset_ms: int = Field(default=0, ge=0, le=5000)
    #: Whether the display is told who asked, for the commands that want to know.
    tell_who: bool = False
    #: Whether the display is sent what was heard and said, if it can show it.
    captions: bool = True
    #: Whether it is sent alarms and reminders, if it can show them, and whether they can be
    #: answered, added, changed and cancelled there.
    reminders: bool = True
    change_reminders: bool = True


class WorldDayOut(Model):
    """One coming day with something on: the real days, days off and world events."""

    date: str
    days: list[str]
    days_off: list[str]
    events: list[str]


class WorldIn(Model):
    """The world as the panel edits it: every file of `world/`."""

    info: WorldInfo
    meta: WorldMeta = WorldMeta()
    lore: str = Field(default="", max_length=LORE_MAX)
    licence: str = Field(default="", max_length=LICENCE_MAX)
    calendar: CalendarFile = CalendarFile()
    bridges: BridgesFile = BridgesFile()


class SettingsCheckIn(Model):
    """A settings export to compare with the settings in use."""

    document: JsonValue


class SettingsChange(Model):
    #: Dotted path within the section; empty for the whole section.
    path: str
    before: JsonValue
    after: JsonValue


class SettingsProblem(Model):
    #: Dotted path within the section; empty for the whole section.
    path: str
    message: str


class SettingsSectionCheck(Model):
    """One section of an import, checked on its own. Only a section that is `changed` can be
    applied; fix an `invalid` one in the file and check again, or skip it."""

    section: str
    status: Literal["changed", "unchanged", "invalid", "unknown"]
    problems: list[SettingsProblem]
    changes: list[SettingsChange]


class SettingsCheckOut(Model):
    """The dry run of an import: each section in the file, and the settings it was compared
    with. Pass `base` back to apply it."""

    base: str
    sections: list[SettingsSectionCheck]


class SettingsImportIn(Model):
    document: JsonValue
    base: str = Field(max_length=64)
    #: The sections to apply; each must have no problems. A section that would not change is
    #: left alone.
    sections: list[str] = Field(max_length=500)


class SettingsFailure(Model):
    section: str
    message: str


class SettingsImported(Model):
    """The chosen sections that changed, all stored in one transaction; and any of them that
    were stored but failed to be put to use, which take effect at the next start."""

    sections: list[str]
    failed: list[SettingsFailure]


class BackupIn(Model):
    passphrase: str = Field(max_length=PASSPHRASE_MAX)
    #: Include voice profiles, encrypted under the passphrase (design 3.5); off by default.
    include_voice: bool = False


class BackupInfo(Model):
    created_ms: int
    core_version: str
    voice: bool


class BackupStatus(Model):
    """A restore staged for the next start, and what the last restore replaced, if kept."""

    pending: BackupInfo | None
    undo: BackupInfo | None


#: The largest backup the panel may upload.
BACKUP_UPLOAD_MAX = 512 * 1024**2


class WorldOut(Model):
    """The world, today in it and the coming weeks; or, for a world that does not load, why."""

    world: WorldIn | None
    problem: str | None
    today: WorldState | None
    coming: list[WorldDayOut]
    #: The names of the calendar's entries, and of the holidays read from Home Assistant, by ID.
    names: dict[str, str]
    #: Home Assistant's weather entities and their conditions, while the core follows them.
    weather: dict[str, str]
    #: Home Assistant's calendars, for the world's holidays to come from.
    calendars: list[str] = []
    #: Home Assistant's sun entities and moon sensors (the Moon integration's, whatever their
    #: names), for the sun and moon bridges.
    suns: list[str] = []
    moons: list[str] = []
    #: Why the holidays could not be read, if they could not.
    holidays_problem: str | None = None
    #: The household's settings for the world, which are not in its files or its archive.
    settings: WorldSettings = WorldSettings()
    #: The hemisphere in use for the seasons: the one set, or from Home Assistant's latitude.
    hemisphere: Hemisphere = "north"


class DisplayOut(Model):
    """A paired display client, and what it said of itself when it last connected."""

    pairing: DisplayPairing
    connected: bool
    instance: str | None
    capabilities: list[str]
    software: str
    address: str | None
    connected_ms: int | None
    refusal: str | None
    #: Its commands: as it declares them while connected or within its grace period after,
    #: else as it last declared them.
    commands: list[DisplayCommandOut]
    voice: DisplayVoice
    #: When it was last connected, while Seneschal remembers it; None when it never was, or
    #: has been forgotten.
    last_seen_ms: int | None = None


class DisplaysOut(Model):
    displays: list[DisplayOut]
    #: How long a display client that has not connected is remembered.
    memory: DisplayMemory
    #: The Surface API versions this core speaks.
    protocols: list[str]


class DisplayCreated(Model):
    """A new display client's pairing, and the code to give it, which holds its token: shown this
    once and never again."""

    pairing: DisplayPairing
    code: str


class MonitoringTokenCreated(Model):
    """A new monitoring token: shown this once and never again."""

    monitoring_token: MonitoringToken
    token: str


class PersonOut(Model):
    person: Person
    #: Their voice profile was made with another speaker model than the one in use.
    needs_enrolment: bool
    #: Recordings in their unfinished enrolment.
    pending_samples: int
    #: The satellite's device while they are enrolling through it.
    enrolling_satellite: str | None = None
    #: The sentence their enrolment asks for next.
    prompt: str | None = None


class PeopleOut(Model):
    people: list[PersonOut]
    #: The speaker ID service's model, or None while it is not ready.
    model: str | None
    settings: IdentitySettings
    min_samples: int
    max_samples: int
    #: Sentences an enrolment through a satellite collects before finishing by itself.
    satellite_samples: int
    #: The sentences to read when enrolling, in turn.
    prompts: list[str]
    secrets_unlocked: bool


class EnrolmentStart(Model):
    """Start an enrolment: in the browser, or through a satellite (its device ID). A child's
    needs the administrator's own password, to confirm it (design 7.3)."""

    satellite: str | None = Field(default=None, max_length=200)
    password: str | None = Field(default=None, max_length=1024, repr=False)


class SampleOut(Model):
    """One enrolment recording: accepted, or too short once silence was trimmed."""

    accepted: bool
    speech_ms: int
    samples: int


class DevicesOut(Model):
    satellites: list[SatelliteOut]
    areas: list[AreaOut]
    #: Per room (area ID), the satellite (device ID) chosen to hold timers started there by
    #: name; a room not listed uses its first satellite by name (`core.skill.timers`).
    timer_satellites: dict[str, str]
    #: What each satellite (device ID) can do for a timer kept in another room; empty while it
    #: cannot be told.
    ringing: dict[str, Rings]


class TimerSatellite(Model):
    """The satellite to hold a room's timers; None goes back to the first by name."""

    device_id: str | None = Field(default=None, max_length=256)


class ListenForMore(Model):
    """Whether a satellite listens for more after a reply."""

    more: ListeningMode


class RoomOverride(Model):
    """The area to use for a device in Seneschal's own tools; None follows Home Assistant."""

    area_id: str | None = Field(default=None, max_length=256)


class CharacterSetup(Model):
    """What a character's pipeline should hold, for the setup and its manual steps."""

    id: str
    name: str
    language: str
    port: int
    voice: str
    stt_name: str
    tts_name: str
    agent_name: str
    pipeline_name: str
    problems: list[str]


class DeletedOut(Model):
    """A deleted character Home Assistant may still have."""

    id: str
    name: str
    pipeline: bool


class HaSetupInfo(Model):
    characters: list[CharacterSetup]
    deleted: list[DeletedOut]
    ha_url: str
    announce_address: str | None
    #: Whether a calendar for alarms and reminders can be made: none is chosen.
    calendar: bool = False


class HaSetupStart(Model):
    ha_url: str = Field(max_length=2048, pattern=r"^https?://[^\s]+$")
    wyoming_host: str = Field(default="", max_length=253, pattern=r"^[A-Za-z0-9.:\-\[\]]*$")
    remove: list[str] = Field(default=[], max_length=64)
    #: Whether to make a calendar for alarms and reminders.
    calendar: bool = False


class CharacterOut(Model):
    character: Character
    running: bool
    problem: str | None
    ha_problems: list[str]
    renamed: bool
    #: Whether it has a portrait (`GET /characters/{id}/portrait`).
    portrait: bool = False


class ShippedCharacterOut(Model):
    """A character Seneschal ships that is not in use, for the panel to offer."""

    character: ArchivedCharacter
    packs: list[str]
    portrait: bool


class PictureOut(Model):
    """A picture that a character can have besides its portrait (ADR-031)."""

    #: A state's name, or a mood's, which is a cue's.
    name: str
    state: bool
    #: How many of the lines the character may say have that cue.
    lines: int
    #: Whether it has one (`GET /characters/{id}/portraits/{name}`).
    present: bool


class PicturesOut(Model):
    """Each state, then the moods that the character's lines use or that it has pictures of."""

    pictures: list[PictureOut]
    #: How many it may have, states and moods together.
    most: int


class VoicesOut(Model):
    """The voices the speech servers offer; `listed` is false when the module cannot say."""

    voices: list[VoiceOption]
    listed: bool


class VoiceChecksOut(Model):
    """Each speech server's answer when asked to speak a character's voice."""

    checks: list[VoiceCheck]


class PackOut(Model):
    """A response pack's text, and the problems that would keep lines from loading."""

    locale: str
    text: str
    problems: list[str]


class PacksOut(Model):
    """A character's packs, the outcomes a pack can word, and the locales Seneschal ships the
    default character's lines in, to start a pack from."""

    packs: list[PackOut]
    outcomes: list[CatalogueEntry]
    shipped: list[str]


class PackIn(Model):
    text: str = Field(max_length=1_000_000)


class PackPreviewIn(Model):
    key: str = Field(pattern=r"^(_default|[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+)$")
    text: str = Field(max_length=1_000_000)
    #: Whether the sample facts include those an outcome may leave out.
    optional: bool = True
    #: Facts the administrator set: each replaces the sample, and null leaves the fact out.
    facts: dict[Annotated[str, Field(pattern=r"^[a-z_][a-z0-9_]*$")], Fact | None] = Field(
        default_factory=dict[str, Fact | None], max_length=100
    )


class LinePreviewOut(LinePreview):
    #: The rendered line without its cues, as Home Assistant and TTS would get it.
    spoken: str | None = None


class PackPreviewOut(Model):
    facts: dict[str, Fact]
    lines: list[LinePreviewOut]
    #: The household's time zone, in which the lines say instants and the panel shows them.
    timezone: str
    #: Every placeholder and condition name these facts and the request offer, and what each
    #: gives.
    references: list[Reference]


class ToolOut(Model):
    id: str
    description: str
    read_only: bool
    #: What the tool needs of a person (design 7.3): the administrator's choice, or else what
    #: the tool declares (`person_default`).
    person: PersonNeed
    person_default: PersonNeed
    #: A tool for emergencies, or one that ends a sound: neither permissions nor `person` keep it
    #: from running.
    always: bool = False


class ModuleToolOut(Model):
    id: str
    description: str


class ModuleOut(Model):
    """An installed module, from its manifest, and how it is now (ADR-014: the Modules page)."""

    id: str
    #: Null for a module whose manifest could not be read.
    version: str | None
    kinds: list[str]
    #: False when the administrator has switched it off: it is not started and has no health.
    enabled: bool
    running: bool
    #: Null while switched off.
    health: Health | None
    #: Whether restarting it alone may help: it failed to start.
    restartable: bool
    isolation: str | None
    resources: str | None
    locales: list[str]
    #: Hosts it may contact (design 4.2).
    network: list[str]
    ha_domains: list[str]
    ha_actions: list[str]
    ha_commands: list[str]
    secrets: list[str]
    tools: list[ModuleToolOut]
    #: True when it adds tools at run time, such as display clients' commands.
    runtime_tools: bool


class ModuleEnabledIn(Model):
    enabled: bool


class SentenceGroup(Model):
    """Where some of a tool's sentences come from, in one language."""

    locale: str
    #: `own` ones are edited in the panel; a `file` one is the administrator's, edited by hand.
    origin: Literal["module", "file", "own"]
    #: The source's name: a module, with the display client that declared them, or the file.
    source: str
    sentences: list[str]


class ToolSentences(Model):
    tool: str
    #: Null for a tool no running module has, which only the administrator's sentences name.
    module: str | None
    description: str
    #: False while `core.intent.templates` leaves its sentences unmatched, as its settings say.
    matched: bool
    groups: list[SentenceGroup]


class SentencesOut(Model):
    """Every sentence Seneschal matches, by tool (the Modules page)."""

    tools: list[ToolSentences]
    #: The languages there are sentences in.
    locales: list[str]
    problems: list[str]


class SentencesIn(Model):
    sentences: list[Annotated[str, Field(min_length=1, max_length=MAX_LENGTH)]] = Field(
        max_length=MAX_SENTENCES
    )


class SentenceTryIn(Model):
    text: str = Field(min_length=1, max_length=MAX_LENGTH)
    locale: str = Field(pattern=f"^{_LOCALE}$")


class SentenceMatchOut(Model):
    tool: str
    arguments: dict[str, str | int | float | bool]


class HomeAssistantSaysOut(Model):
    """What comes of something that a request no tool matches wants of Home Assistant; nothing
    is run."""

    #: `unknown`: it understands the request, but not a name in it. `no_match`: no sentence
    #: matches, though it may still work it out. `kept`: it is not asked, since it would do
    #: something else than was said, or knows no such thing. `silent`: it did not say, as when it
    #: is away.
    status: Literal["understood", "unknown", "no_match", "kept", "silent"]
    #: What it is asked, where that is in other words than were tried.
    asks: str = ""
    #: The outcome that is said instead of asking it.
    instead: str = ""
    #: Its own sentences, the administrator's files or an automation's.
    source: Literal["builtin", "custom", "trigger"] | None = None
    intent: str = ""
    values: dict[str, str] = {}
    unknown: dict[str, str] = {}


class RequestDoesOut(Model):
    """What one of the requests in a sentence would do."""

    #: The request as it is answered, with what it left to the one before it to say.
    said: str
    #: The tool it runs, or what comes of each thing it wants of Home Assistant.
    tool: str | None
    home_assistant: list[HomeAssistantSaysOut]
    #: The tool that answers if Home Assistant does not understand it, or is not asked.
    last_resort: str | None


class SentenceTryOut(Model):
    """What a sentence would do; nothing is run."""

    #: The person it says is speaking ("it's Sam, …"), if any.
    person: str | None
    #: What it is treated as, when it is one of the administrator's phrases.
    meaning: str | None
    #: The tools it matches, in the order they are tried until one answers; none means that Home
    #: Assistant is asked.
    matches: list[SentenceMatchOut]
    #: For each thing it wants of Home Assistant. Empty when a tool matches, the last-resort one
    #: included if Home Assistant is not asked, and when it always ends the conversation or asks
    #: for the last reply again.
    home_assistant: list[HomeAssistantSaysOut]
    #: It ends the conversation: always, or only while the character is listening for more, when
    #: the rest says what it does otherwise.
    ends: Literal["always", "listening"] | None
    #: It asks for the last reply again; what it matches is tried only when there is none.
    again: bool
    #: The tool that answers if Home Assistant does not understand it, or is not asked, such as
    #: small talk.
    last_resort: str | None
    #: When it is several requests in one, each of them, in turn, instead of what it matches and
    #: wants of Home Assistant.
    requests: list[RequestDoesOut]


class PhraseIn(Model):
    says: list[str]
    means: str


class PhrasesIn(Model):
    phrases: list[PhraseIn]


class MeaningIn(Model):
    means: str = Field(min_length=1, max_length=MAX_LENGTH)


class MeaningOut(Model):
    """What a phrase's meaning would do; nothing is run."""

    #: The tool it runs, or what comes of each thing it wants of Home Assistant.
    tool: str | None
    home_assistant: list[HomeAssistantSaysOut]
    #: It ends the conversation: always, or only while the character is listening for more, when
    #: the rest says what it does otherwise.
    ends: Literal["always", "listening"] | None
    #: It asks for the last reply again; the tool is tried only when there is none.
    again: bool
    #: The tool that answers if Home Assistant does not understand it, or is not asked, such as
    #: small talk.
    last_resort: str | None
    #: When it is several requests in one, each of them, in turn, instead of the tool and what it
    #: wants of Home Assistant.
    requests: list[RequestDoesOut]


class PhrasesOut(Model):
    """The administrator's phrases (the Phrases page)."""

    phrases: list[PhraseIn]
    #: The languages the characters speak.
    languages: list[str]


class HaExampleOut(Model):
    say: str
    intent: str


class HaTopicOut(Model):
    topic: str
    examples: list[HaExampleOut]


class HaIntentOut(Model):
    intent: str
    sentences: list[str]


class HaSentencesOut(Model):
    """The sentences built into Home Assistant."""

    #: The Home Assistant release they are for, and the one connected.
    release: str
    ha_version: str | None
    topics: list[HaTopicOut]
    intents: list[HaIntentOut]


class ModuleSettingsOut(Model):
    """A module's settings, with the JSON Schema the panel builds its form from (design 4.2)."""

    value: dict[str, Any]
    json_schema: dict[str, Any]
    module: ModuleOut


class SettingChoiceOut(Model):
    """What a setting of the format `module-choice` may be."""

    value: str
    name: str


class ModuleSettingsIn(Model):
    value: dict[str, Any]


class SpeechServerOut(Model):
    uri: str
    #: Whether it answered the module's last call to it; true before the first.
    answered: bool


class SpeechKindOut(Model):
    """One kind of speech module (speech-to-text or text-to-speech) and its servers in order."""

    module: str
    installed: bool
    enabled: bool
    #: Null while the module is off or not installed.
    health: Health | None
    servers: list[SpeechServerOut]


class SpeechOut(Model):
    """The Speech page (ADR-014): the upstream servers in order, and the speaker ID service."""

    stt: SpeechKindOut
    tts: SpeechKindOut
    #: The speaker ID service's health; null until one is paired.
    speaker_id: Health | None


class DescribeIn(Model):
    uri: str = Field(max_length=300)


class ProfileIn(Model):
    """Where speech runs, as the setup wizard asks it (ADR-013 point 4)."""

    profile: speech.Profile
    #: The other computer's name or address, for `remote_speech`; a URL is accepted too.
    host: str = Field(default="", max_length=300)
    #: For `remote_speech`: keep this computer's speech servers as the fallback.
    keep_local: bool = True


class PersonNeedIn(Model):
    """What a tool needs of a person; null goes back to what the tool declares."""

    person: PersonNeed | None


class SkillOut(Model):
    """A skill a character's permissions can deny, with its tools."""

    id: str
    running: bool
    tools: list[ToolOut]


class PackSampleIn(Model):
    """A read-only tool to run for real facts, and its arguments."""

    tool: str = Field(max_length=200)
    arguments: dict[str, Annotated[str, Field(max_length=1000)]] = Field(
        default_factory=dict[str, str], max_length=20
    )


class PackSampleOut(Model):
    """What the tool really returned: its outcome key, which may not be the one asked about,
    and its facts."""

    key: str
    severity: str
    facts: dict[str, Fact]


class PreviewIn(Model):
    text: str = Field(min_length=1, max_length=200)
    voice: Voice
    language: str = Field(default="en", max_length=16)


class HaSetupRedirect(Model):
    authorize_url: str


class HaSetupFinish(Model):
    state: str = Field(max_length=128)
    code: str = Field(max_length=4096)


class UpdatesOut(Model):
    """The panel's Updates card: what the last check found, and its settings."""

    state: UpdateState
    value: UpdateSettings


class UpdateSettingsIn(Model):
    value: UpdateSettings


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def error(status: int, code: str, message: str, **extra: object) -> web.Response:
    return web.json_response({"error": {"code": code, "message": message, **extra}}, status=status)


def reply(model: BaseModel | list[Any], status: int = 200) -> web.Response:
    if isinstance(model, list):
        body = "[" + ",".join(m.model_dump_json() for m in cast(list[BaseModel], model)) + "]"
    else:
        body = model.model_dump_json()
    return web.Response(text=body, status=status, content_type="application/json")


async def body[M: BaseModel](request: web.Request, model: type[M]) -> M:
    if request.content_type != "application/json":
        raise ApiError(415, "json_required", "Send JSON.")
    raw = await request.text()
    try:
        return model.model_validate_json(raw)
    except ValidationError as err:
        raise ApiError(422, "invalid", f"{err.error_count()} problems in the request.") from err


def _spaced(text: str) -> str:
    return " ".join(text.split())


def _home_says(tried: TriedSentence) -> list[HomeAssistantSaysOut]:
    if tried.silent:
        return [HomeAssistantSaysOut(status="silent")]
    return [_asked(one) for one in tried.home]


def _tool(tried: TriedSentence) -> str | None:
    return tried.matches[0].tool_id if tried.matches else None


def _each_does(tried: TriedSentence) -> list[RequestDoesOut]:
    return [
        RequestDoesOut(
            said=said, tool=_tool(one), home_assistant=_home_says(one), last_resort=one.last
        )
        for said, one in tried.requests
    ]


def _asked(one: Asked) -> HomeAssistantSaysOut:
    if one.instead is not None:
        name = one.instead.facts.get("unknown")
        unknown = {"name": name.value} if isinstance(name, TextFact) else {}
        return HomeAssistantSaysOut(status="kept", instead=one.instead.key, unknown=unknown)
    if one.says is None:
        return HomeAssistantSaysOut(status="no_match", asks=one.text)
    return HomeAssistantSaysOut(
        status="unknown" if one.says.unknown else "understood",
        asks=one.text,
        source=one.says.source,
        intent=one.says.intent,
        values=one.says.values,
        unknown=one.says.unknown,
    )


def _account(a: Account) -> AccountOut:
    return AccountOut(
        id=a.id,
        name=a.name,
        created_ms=a.created_ms,
        two_step=a.two_step,
        recovery_codes=a.recovery_codes,
    )


def _passkey(p: Passkey) -> PasskeyOut:
    return PasskeyOut(
        id=p.id, name=p.name, host=p.host, created_ms=p.created_ms, last_used_ms=p.last_used_ms
    )


def _same_origin(request: web.Request) -> bool:
    origin = request.headers.get("Origin")
    if origin is None:
        return True
    parsed = urlparse(origin)
    return parsed.scheme == request.scheme and parsed.netloc == request.host


def _site(request: web.Request) -> Site | None:
    return Site.at(request.scheme, request.host)


class AdminApi:
    """The Admin API's routes, bound to a running core."""

    def __init__(self, core: Core, panel_dir: Path | None = None) -> None:
        #: Held from reading a setting to keeping what was changed in it, so that of two
        #: changes made at once neither undoes the other.
        self._changing = asyncio.Lock()
        self.core = core
        self.panel_dir = panel_dir
        self._run = secrets.token_hex(8)

    def add_to(self, app: web.Application) -> None:
        app.middlewares.append(self._middleware)
        r = app.router
        r.add_get(f"{PREFIX}/setup", self.get_setup)
        r.add_post(f"{PREFIX}/setup", self.post_setup)
        r.add_get(f"{PREFIX}/session", self.get_session)
        r.add_post(f"{PREFIX}/session", self.post_session)
        r.add_delete(f"{PREFIX}/session", self.delete_session)
        r.add_get(f"{PREFIX}/health", self.get_health)
        self._add_accounts(r)
        r.add_get(f"{PREFIX}/audit", self.get_audit)
        r.add_get(f"{PREFIX}/tls", self.get_tls)
        r.add_get(f"{PREFIX}/characters", self.get_characters)
        r.add_post(f"{PREFIX}/characters", self.post_character)
        r.add_put(f"{PREFIX}/characters/{{id:{_ID}}}", self.put_character)
        r.add_delete(f"{PREFIX}/characters/{{id:{_ID}}}", self.delete_character)
        r.add_get(f"{PREFIX}/voices", self.get_voices)
        r.add_post(f"{PREFIX}/voices/preview", self.post_preview)
        r.add_get(f"{PREFIX}/skills", self.get_skills)
        r.add_get(f"{PREFIX}/characters/{{id:{_ID}}}/export", self.get_export)
        r.add_post(f"{PREFIX}/character-imports/inspect", self.post_import_inspect)
        r.add_post(f"{PREFIX}/character-imports", self.post_import)
        r.add_post(f"{PREFIX}/characters/{{id:{_ID}}}/voice-check", self.post_voice_check)
        r.add_get(f"{PREFIX}/characters/{{id:{_ID}}}/packs", self.get_packs)
        pack = f"{PREFIX}/characters/{{id:{_ID}}}/packs/{{locale:{_LOCALE}}}"
        r.add_put(pack, self.put_pack)
        r.add_delete(pack, self.delete_pack)
        r.add_post(f"{pack}/preview", self.post_pack_preview)
        r.add_post(f"{pack}/sample", self.post_pack_sample)
        r.add_get(f"{PREFIX}/shipped-packs/{{locale:{_LOCALE}}}", self.get_shipped_pack)
        self._add_cast(r)
        r.add_get(f"{PREFIX}/ha-setup", self.get_ha_setup)
        r.add_post(f"{PREFIX}/ha-setup/start", self.post_ha_setup_start)
        r.add_post(f"{PREFIX}/ha-setup/finish", self.post_ha_setup_finish)
        r.add_get(f"{PREFIX}/companions", self.get_companions)
        self._add_displays(r)
        self._add_world(r)
        self._add_settings(r)
        r.add_post(f"{PREFIX}/companions/pairings", self.post_pairing)
        r.add_delete(f"{PREFIX}/companions/pairings/{{id:\\d+}}", self.delete_pairing)
        self._add_people(r)
        self._add_skills(r)
        r.add_get(f"{PREFIX}/satellites", self.get_satellites)
        r.add_put(f"{PREFIX}/satellites/{{device:{_DEVICE}}}", self.put_assignment)
        r.add_put(f"{PREFIX}/satellites/{{device:{_DEVICE}}}/room", self.put_room)
        r.add_put(f"{PREFIX}/satellites/{{device:{_DEVICE}}}/more", self.put_more)
        r.add_put(f"{PREFIX}/areas/{{area:{_DEVICE}}}/timer-satellite", self.put_timer_satellite)
        r.add_route("*", f"{PREFIX}/{{tail:.*}}", self.not_found)
        r.add_get(CHANGE_PASSWORD_URL, self.change_password)
        r.add_get("/{tail:.*}", self.panel)

    def _add_accounts(self, r: web.UrlDispatcher) -> None:
        r.add_get(f"{PREFIX}/accounts", self.get_accounts)
        r.add_post(f"{PREFIX}/accounts", self.post_account)
        r.add_delete(f"{PREFIX}/accounts/{{id:\\d+}}", self.delete_account)
        r.add_post(f"{PREFIX}/account/password", self.post_password)
        r.add_post(f"{PREFIX}/account/authenticator", self.post_authenticator)
        r.add_put(f"{PREFIX}/account/authenticator", self.put_authenticator)
        r.add_post(f"{PREFIX}/account/recovery-codes", self.post_recovery_codes)
        r.add_post(f"{PREFIX}/accounts/{{id:\\d+}}/two-step-off", self.post_two_step_off)
        r.add_get(f"{PREFIX}/account/passkeys", self.get_passkeys)
        r.add_post(f"{PREFIX}/account/passkeys", self.post_passkey)
        r.add_post(f"{PREFIX}/account/passkeys/begin", self.post_passkey_begin)
        r.add_post(f"{PREFIX}/account/passkeys/{{id:\\d+}}/remove", self.post_passkey_remove)
        r.add_post(f"{PREFIX}/session/passkey/begin", self.post_session_passkey_begin)
        r.add_post(f"{PREFIX}/session/passkey", self.post_session_passkey)

    async def change_password(self, _request: web.Request) -> web.Response:
        """Password managers open this to change a password (ADR-023 10)."""
        raise web.HTTPFound(CHANGE_PASSWORD_PAGE)

    def _add_world(self, r: web.UrlDispatcher) -> None:
        r.add_get(f"{PREFIX}/world", self.get_world)
        r.add_put(f"{PREFIX}/world", self.put_world)
        r.add_put(f"{PREFIX}/world/settings", self.put_world_settings)
        r.add_post(f"{PREFIX}/world/reset", self.post_world_reset)
        r.add_get(f"{PREFIX}/world/export", self.get_world_export)
        r.add_post(f"{PREFIX}/world/import", self.post_world_import)

    def _add_settings(self, r: web.UrlDispatcher) -> None:
        r.add_get(f"{PREFIX}/settings/core", self.get_core_settings)
        r.add_put(f"{PREFIX}/settings/core", self.put_core_settings)
        r.add_get(f"{PREFIX}/settings/export", self.get_settings_export)
        r.add_post(f"{PREFIX}/settings/import/check", self.post_settings_check)
        r.add_post(f"{PREFIX}/settings/import", self.post_settings_import)
        r.add_post(f"{PREFIX}/backup", self.post_backup)
        r.add_get(f"{PREFIX}/updates", self.get_updates)
        r.add_post(f"{PREFIX}/updates/check", self.post_updates_check)
        r.add_put(f"{PREFIX}/updates/settings", self.put_update_settings)
        r.add_post(f"{PREFIX}/restart", self.post_restart)
        r.add_post(f"{PREFIX}/modules/{{id:{_DEVICE}}}/restart", self.post_module_restart)
        r.add_get(f"{PREFIX}/modules", self.get_modules)
        r.add_get(f"{PREFIX}/speech", self.get_speech)
        r.add_post(f"{PREFIX}/speech/describe", self.post_speech_describe)
        r.add_post(f"{PREFIX}/speech/test", self.post_speech_test)
        r.add_post(f"{PREFIX}/speech/discover", self.post_speech_discover)
        r.add_post(f"{PREFIX}/speech/profile", self.post_speech_profile)
        r.add_put(f"{PREFIX}/modules/{{id:{_DEVICE}}}/enabled", self.put_module_enabled)
        r.add_get(f"{PREFIX}/modules/{{id:{_DEVICE}}}/settings", self.get_module_settings)
        r.add_put(f"{PREFIX}/modules/{{id:{_DEVICE}}}/settings", self.put_module_settings)
        r.add_get(f"{PREFIX}/sentences", self.get_sentences)
        r.add_post(f"{PREFIX}/sentences/try", self.post_sentence_try)
        r.add_get(f"{PREFIX}/sentences/home-assistant/{{locale:{_LOCALE}}}", self.get_ha_sentences)
        r.add_get(f"{PREFIX}/phrases", self.get_phrases)
        r.add_put(f"{PREFIX}/phrases", self.put_phrases)
        r.add_post(f"{PREFIX}/phrases/check", self.post_phrase_check)
        r.add_put(f"{PREFIX}/sentences/{{tool}}/{{locale:{_LOCALE}}}", self.put_sentences)
        r.add_get(f"{PREFIX}/monitoring-tokens", self.get_monitoring_tokens)
        r.add_get(f"{PREFIX}/feedback", self.get_feedback)
        r.add_get(f"{PREFIX}/feedback/count", self.get_feedback_count)
        r.add_get(f"{PREFIX}/feedback/notifiers", self.get_notifiers)
        r.add_put(f"{PREFIX}/feedback/{{id:[0-9]{{1,18}}}}", self.put_feedback)
        r.add_delete(f"{PREFIX}/feedback/{{id:[0-9]{{1,18}}}}", self.delete_feedback)
        r.add_get(f"{PREFIX}/traces", self.get_traces)
        r.add_get(f"{PREFIX}/settings/monitoring", self.get_monitoring_settings)
        r.add_put(f"{PREFIX}/settings/monitoring", self.put_monitoring_settings)
        r.add_get(f"{PREFIX}/traces/{{id:[0-9a-f]{{32}}}}", self.get_trace)
        r.add_get(f"{PREFIX}/traces/{{id:[0-9a-f]{{32}}}}/capture", self.get_capture)
        r.add_get(f"{PREFIX}/traces/{{id:[0-9a-f]{{32}}}}/audio", self.get_capture_audio)
        r.add_delete(f"{PREFIX}/captures", self.delete_captures)
        r.add_get(f"{PREFIX}/settings/capture", self.get_capture_settings)
        r.add_put(f"{PREFIX}/settings/capture", self.put_capture_settings)
        r.add_post(f"{PREFIX}/monitoring-tokens", self.post_monitoring_token)
        r.add_delete(f"{PREFIX}/monitoring-tokens/{{id:\\d+}}", self.delete_monitoring_token)
        r.add_get(f"{PREFIX}/backup/restore", self.get_restore)
        r.add_post(f"{PREFIX}/backup/restore", self.post_restore)
        r.add_delete(f"{PREFIX}/backup/restore", self.delete_restore)
        r.add_post(f"{PREFIX}/backup/undo", self.post_restore_undo)

    def _add_displays(self, r: web.UrlDispatcher) -> None:
        r.add_get(f"{PREFIX}/displays", self.get_displays)
        r.add_post(f"{PREFIX}/displays", self.post_display)
        r.add_delete(f"{PREFIX}/displays/{{id:\\d+}}", self.delete_display)
        r.add_put(f"{PREFIX}/displays/{{id:\\d+}}/name", self.put_display_name)
        r.add_put(f"{PREFIX}/displays/{{id:\\d+}}/place", self.put_display_place)
        r.add_put(f"{PREFIX}/displays/{{id:\\d+}}/voice", self.put_display_voice)
        r.add_delete(f"{PREFIX}/displays/{{id:\\d+}}/remembered", self.delete_display_remembered)
        r.add_put(f"{PREFIX}/displays/memory", self.put_display_memory)

    def _add_skills(self, r: web.UrlDispatcher) -> None:
        """What the pages of single skills ask for."""
        r.add_get(f"{PREFIX}/calls/devices", self.get_alert_devices)
        r.add_post(f"{PREFIX}/calls/test", self.post_alert_test)
        r.add_get(f"{PREFIX}/music/players", self.get_music_players)
        r.add_get(
            f"{PREFIX}/modules/{{id:{_DEVICE}}}/settings/{{field:[a-z][a-z0-9_]{{0,63}}}}/choices",
            self.get_setting_choices,
        )

    def _add_people(self, r: web.UrlDispatcher) -> None:
        person = f"{PREFIX}/people/{{id:p[0-9a-f]{{12}}}}"
        r.add_get(f"{PREFIX}/people", self.get_people)
        r.add_post(f"{PREFIX}/people", self.post_person)
        r.add_put(person, self.put_person)
        r.add_delete(person, self.delete_person)
        r.add_delete(f"{person}/profile", self.delete_profile)
        r.add_post(f"{person}/samples", self.post_sample)
        r.add_post(f"{person}/enrolment/start", self.post_enrolment_start)
        r.add_get(f"{person}/export", self.get_person_export)
        r.add_post(f"{person}/enrolment", self.post_enrolment)
        r.add_delete(f"{person}/enrolment", self.delete_enrolment)
        r.add_get(f"{person}/scores", self.get_scores)
        r.add_put(f"{PREFIX}/settings/identity", self.put_identity_settings)
        r.add_get(f"{PREFIX}/settings/quiet-times", self.get_quiet_times)
        r.add_put(f"{PREFIX}/settings/quiet-times", self.put_quiet_times)
        r.add_get(f"{PREFIX}/settings/retention", self.get_retention_settings)
        r.add_put(f"{PREFIX}/settings/retention", self.put_retention_settings)
        r.add_put(f"{PREFIX}/tools/{{tool}}/person", self.put_person_need)

    # Middleware: headers, origin, session and CSRF.

    @web.middleware
    async def _middleware(self, request: web.Request, handler: Handler) -> web.StreamResponse:
        response = await self._guarded(request, handler)
        response.headers.update(HEADERS)
        if request.path.startswith(PREFIX):
            response.headers["Cache-Control"] = "no-store"
        return response

    async def _guarded(self, request: web.Request, handler: Handler) -> web.StreamResponse:
        if not request.path.startswith(PREFIX + "/"):
            return await handler(request)
        unsafe = request.method not in _SAFE
        if unsafe and not _same_origin(request):
            return error(403, "origin", "This request came from another site.")
        if (request.method, request.path) not in _OPEN:
            session = await self._session(request)
            if session is None:
                return error(401, "signed_out", "Sign in first.")
            if unsafe and request.headers.get("X-CSRF-Token") != session.csrf:
                return error(403, "csrf", "The request lacks this session's CSRF token.")
            request[_SESSION] = session
        try:
            return await handler(request)
        except ApiError as err:
            return error(err.status, err.code, str(err))
        except AccountError as err:
            return error(_STATUS.get(err.code, 400), err.code, str(err))
        except CharacterError as err:
            return error(_STATUS.get(err.code, 400), err.code, str(err))
        except HaSetupError as err:
            return error(_STATUS.get(err.code, 400), err.code, str(err))
        except SatelliteError as err:
            return error(_STATUS.get(err.code, 400), err.code, str(err))
        except PairingError as err:
            return error(_STATUS.get(err.code, 400), err.code, str(err))
        except (PeopleError, SentencesError, DisplayError) as err:
            return error(_STATUS.get(err.code, 400), err.code, str(err))
        except SecretsLocked as err:
            return error(503, "secrets_locked", str(err))
        except HomeAssistantUnavailable as err:
            return error(503, "ha_unavailable", f"Home Assistant is not connected: {err}")
        except HomeAssistantError as err:
            return error(502, "ha_error", f"Home Assistant refused: {err.message}")

    async def _session(self, request: web.Request) -> Session | None:
        session_id = request.cookies.get(COOKIE)
        if not session_id or len(session_id) > 128:
            return None
        return await self.core.accounts.session(session_id)

    @staticmethod
    def _current(request: web.Request) -> Session:
        return request[_SESSION]

    def _actor(self, request: web.Request) -> str:
        return self._current(request).account.name

    @staticmethod
    def _client(request: web.Request) -> str:
        return request.remote or "unknown"

    def _signed_in(self, session_id: str, session: Session) -> web.Response:
        response = reply(SessionOut(account=_account(session.account), csrf=session.csrf))
        response.set_cookie(
            COOKIE,
            session_id,
            max_age=LIFETIME_MS // 1000,
            path="/",
            secure=True,
            httponly=True,
            samesite="Strict",
        )
        return response

    # Setup and sessions.

    async def get_setup(self, request: web.Request) -> web.Response:
        return reply(
            SetupState(
                needs_account=not await self.core.accounts.any(),
                passkeys=await self.core.passkeys.usable(_site(request)),
                run=self._run,
            )
        )

    async def post_setup(self, request: web.Request) -> web.Response:
        data = await body(request, SetupRequest)
        client = self._client(request)
        await self.core.accounts.create_first(data.code, data.name, data.password, client)
        session_id, session = await self.core.accounts.sign_in(data.name, data.password, client)
        return self._signed_in(session_id, session)

    async def get_session(self, request: web.Request) -> web.Response:
        session = await self._session(request)
        if session is None:
            return error(401, "signed_out", "Sign in first.")
        return reply(SessionOut(account=_account(session.account), csrf=session.csrf))

    async def post_session(self, request: web.Request) -> web.Response:
        data = await body(request, SignIn)
        session_id, session = await self.core.accounts.sign_in(
            data.name, data.password, self._client(request), data.code
        )
        return self._signed_in(session_id, session)

    async def post_session_passkey_begin(self, request: web.Request) -> web.Response:
        return reply(PasskeyOptions(options=self.core.passkeys.begin_sign_in(_site(request))))

    async def post_session_passkey(self, request: web.Request) -> web.Response:
        data = await body(request, PasskeySignIn)
        session_id, session = await self.core.passkeys.sign_in(
            data.credential, _site(request), self._client(request)
        )
        return self._signed_in(session_id, session)

    async def delete_session(self, request: web.Request) -> web.Response:
        await self.core.accounts.sign_out(request.cookies[COOKIE], self._actor(request))
        response = web.Response(status=204)
        response.del_cookie(COOKIE, path="/")
        return response

    # Health, settings, accounts, audit.

    async def get_health(self, _request: web.Request) -> web.Response:
        return reply(self.core.health())

    async def get_core_settings(self, _request: web.Request) -> web.Response:
        token_set = False
        if self.core.secrets.unlocked:
            token_set = HA_TOKEN_SECRET in await self.core.secrets.names()
        return reply(
            CoreSettingsOut(
                value=self.core.core_settings,
                json_schema=CoreSettings.model_json_schema(),
                ha_token_set=token_set,
                secrets_unlocked=self.core.secrets.unlocked,
            )
        )

    async def put_core_settings(self, request: web.Request) -> web.Response:
        data = await body(request, CoreSettingsIn)
        actor = self._actor(request)
        if data.ha_token is not None:
            token = data.ha_token.strip()
            if token:
                await self.core.secrets.set(HA_TOKEN_SECRET, token, actor)
            else:
                await self.core.secrets.delete(HA_TOKEN_SECRET, actor)
        await self.core.settings.set(CORE_SETTINGS, data.value, actor)
        await self.core.apply_core_settings(data.value)
        return await self.get_core_settings(request)

    async def get_accounts(self, _request: web.Request) -> web.Response:
        return reply([_account(a) for a in await self.core.accounts.list()])

    async def post_account(self, request: web.Request) -> web.Response:
        data = await body(request, NewAccount)
        account = await self.core.accounts.create(data.name, data.password, self._actor(request))
        return reply(_account(account), status=201)

    async def delete_account(self, request: web.Request) -> web.Response:
        account_id = int(request.match_info["id"])
        if account_id == self._current(request).account.id:
            raise ApiError(409, "own_account", "Another administrator must delete this account.")
        await self.core.accounts.delete(account_id, self._actor(request))
        return web.Response(status=204)

    async def post_password(self, request: web.Request) -> web.Response:
        data = await body(request, PasswordChange)
        session = self._current(request)
        await self.core.accounts.change_password(
            session.account.id, data.current, data.new, session.account.name
        )
        response = web.Response(status=204)
        response.del_cookie(COOKIE, path="/")
        return response

    async def post_authenticator(self, request: web.Request) -> web.Response:
        data = await body(request, PasswordCheck)
        new = await self.core.accounts.new_authenticator(
            self._current(request).account.id, data.password
        )
        return reply(NewAuthenticatorOut(secret=new.secret, uri=new.uri))

    async def put_authenticator(self, request: web.Request) -> web.Response:
        data = await body(request, AuthenticatorCode)
        account = self._current(request).account
        codes = await self.core.accounts.confirm_authenticator(
            account.id, data.code, request.cookies[COOKIE], account.name
        )
        return reply(RecoveryCodesOut(codes=codes))

    async def post_recovery_codes(self, request: web.Request) -> web.Response:
        data = await body(request, PasswordCheck)
        account = self._current(request).account
        codes = await self.core.accounts.new_recovery_codes(account.id, data.password, account.name)
        return reply(RecoveryCodesOut(codes=codes))

    async def post_two_step_off(self, request: web.Request) -> web.Response:
        data = await body(request, PasswordCheck)
        account_id = int(request.match_info["id"])
        await self.core.accounts.two_step_off(
            account_id, self._current(request).account, data.password
        )
        return web.Response(status=204)

    async def get_passkeys(self, request: web.Request) -> web.Response:
        site = _site(request)
        passkeys = await self.core.passkeys.list(self._current(request).account.id)
        return reply(
            PasskeysOut(
                host=site.host if site else None,
                passkeys=[_passkey(p) for p in passkeys],
            )
        )

    async def post_passkey_begin(self, request: web.Request) -> web.Response:
        data = await body(request, PasswordCheck)
        options = await self.core.passkeys.begin_adding(
            self._current(request).account, data.password, _site(request)
        )
        return reply(PasskeyOptions(options=options))

    async def post_passkey(self, request: web.Request) -> web.Response:
        data = await body(request, NewPasskey)
        await self.core.passkeys.add(
            self._current(request).account, data.name, data.credential, _site(request)
        )
        return web.Response(status=204)

    async def post_passkey_remove(self, request: web.Request) -> web.Response:
        data = await body(request, PasswordCheck)
        await self.core.passkeys.remove(
            self._current(request).account, int(request.match_info["id"]), data.password
        )
        return web.Response(status=204)

    async def get_audit(self, request: web.Request) -> web.Response:
        try:
            limit = max(1, min(500, int(request.query.get("limit", "100"))))
        except ValueError as err:
            raise ApiError(400, "invalid", "limit must be a number") from err
        rows = await self.core.audit.recent(limit)
        return reply(
            [
                AuditEntry(at_ms=at, actor=actor, action=action, detail=_detail(detail))
                for at, actor, action, detail in rows
            ]
        )

    async def get_tls(self, _request: web.Request) -> web.Response:
        cert = self.core.certificate
        return reply(
            TlsOut(
                fingerprint=cert.fingerprint if cert else None,
                self_signed=bool(cert and cert.self_signed),
            )
        )

    # Companion services.

    async def get_companions(self, _request: web.Request) -> web.Response:
        core = self.core
        pairings = await core.pairings.all()
        out: list[CompanionOut] = []
        for kind in KINDS:
            info = core.companions.info(kind)
            out.append(
                CompanionOut(
                    kind=kind,
                    paired=any(p.kind == kind and in_use(p) for p in pairings),
                    connected=info is not None,
                    version=info.version if info else None,
                    address=info.address if info else None,
                    connected_ms=info.connected_ms if info else None,
                    state=info.status.state if info else None,
                    reason=info.status.reason if info else "",
                    model=info.status.model if info else "",
                    refusal=core.companions.refusals.get(kind),
                )
            )
        cert = core.certificate
        return reply(
            CompanionsOut(
                companions=out,
                pairings=pairings,
                version=__version__,
                fingerprint=cert.fingerprint if cert else None,
            )
        )

    # Display clients (design 12).

    async def get_displays(self, _request: web.Request) -> web.Response:
        core = self.core
        out: list[DisplayOut] = []
        commands_settings, presence = await core.display_voice()
        kept = await core.display_reminders()
        remembered = await core.display_pairings.remembered()
        for pairing in await core.display_pairings.all():
            connected = core.displays.connected.get(pairing.id)
            display = connected or core.displays.gone.get(pairing.id)
            memory = remembered.get(pairing.id)
            hello = display.hello if display else (memory.hello if memory else None)
            instance = hello.key if hello else ""
            off = commands_settings.disabled_commands.get(instance, ())
            voice = DisplayVoice(
                disabled_commands=list(off),
                speaking_offset_ms=presence.speaking_offset_ms.get(instance, 0),
                tell_who=instance in commands_settings.tell_who,
                captions=instance not in presence.captions_off,
                reminders=instance not in kept.not_shown_on,
                change_reminders=instance not in kept.not_changed_on,
            )
            out.append(
                DisplayOut(
                    pairing=pairing,
                    connected=connected is not None,
                    instance=hello.instance if hello else None,
                    capabilities=list(hello.capabilities) if hello else [],
                    software=hello.software if hello else "",
                    address=connected.address if connected else None,
                    connected_ms=connected.connected_ms if connected else None,
                    refusal=core.displays.refusals.get(pairing.id),
                    commands=(
                        _commands(display.commands.values(), display.unavailable, off)
                        if display
                        else _commands(memory.commands, {}, off)
                        if memory
                        else []
                    ),
                    voice=voice,
                    last_seen_ms=memory.seen_ms if memory else None,
                )
            )
        return reply(
            DisplaysOut(
                displays=out,
                memory=await core.settings.get(DISPLAY_MEMORY, DisplayMemory),
                protocols=list(surface.PROTOCOLS),
            )
        )

    # The world (design 5.5, ADR-025).

    def _world_out(self) -> WorldOut:
        store = self.core.world
        world = store.world
        settings = self.core.world_settings
        hemisphere = settings.resolve(self.core.latitude)
        if world is None or store.problem:
            return WorldOut(
                world=None,
                problem=store.problem,
                today=None,
                coming=[],
                names={},
                weather={},
                settings=settings,
                hemisphere=hemisphere,
            )
        holidays = self.core.holidays
        timezone = self.core.conversation.timezone
        now = Instant.now()
        coming: list[WorldDayOut] = []
        start = now.to_tz(timezone).date()  # pyright: ignore[reportUnknownMemberType]
        for n in range(1, COMING_DAYS + 1):
            day = start.add(days=n)
            real, events, _numbers, off = world.calendar.on(day, holidays.days)
            if real or events or off:
                coming.append(
                    WorldDayOut(date=day.format_iso(), days=real, days_off=off, events=events)
                )
        return WorldOut(
            world=WorldIn(
                info=world.info,
                meta=world.meta,
                lore=world.lore,
                licence=world.licence,
                calendar=world.calendar_file,
                bridges=world.bridges_file,
            ),
            problem=None,
            today=world.state(
                now, timezone, self.core.weather_states.states, holidays.days, hemisphere
            ),
            coming=coming,
            names={**holidays.names, **{e.id: e.name for e in world.calendar_file.entries}},
            weather=dict(sorted(self.core.weather_states.states.items())),
            calendars=sorted(self.core.calendar_states.states),
            suns=sorted(self.core.sun_states.states),
            moons=sorted(e for e, p in self.core.rooms.platforms.items() if p == "moon"),
            holidays_problem=holidays.problem or None,
            settings=settings,
            hemisphere=hemisphere,
        )

    async def get_world(self, _request: web.Request) -> web.Response:
        return reply(self._world_out())

    async def _world_changed(self, actor: str, action: str) -> web.Response:
        await self.core.audit.record(actor, action, {})
        await self.core.world_changed()
        return reply(self._world_out())

    async def put_world(self, request: web.Request) -> web.Response:
        if request.content_type != "application/json":
            raise ApiError(415, "json_required", "Send JSON.")
        try:
            data = WorldIn.model_validate_json(await request.text())
        except ValidationError as err:
            first = err.errors()[0]
            where = ".".join(str(p) for p in first["loc"])
            raise ApiError(422, "invalid_world", f"{where}: {first['msg']}") from err
        try:
            world = read_world(
                world_texts(
                    World(
                        data.info,
                        data.meta,
                        data.lore,
                        data.calendar,
                        data.bridges,
                        data.licence,
                    )
                )
            )
        except WorldError as err:
            raise ApiError(422, "invalid_world", str(err)) from err
        self.core.world.save(world)
        return await self._world_changed(self._actor(request), "world.update")

    async def put_world_settings(self, request: web.Request) -> web.Response:
        """The household's settings for the world, such as the hemisphere for the seasons."""
        if request.content_type != "application/json":
            raise ApiError(415, "json_required", "Send JSON.")
        try:
            data = WorldSettings.model_validate_json(await request.text())
        except ValidationError as err:
            raise ApiError(422, "invalid_settings", str(err.errors()[0]["msg"])) from err
        await self.core.settings.set(WORLD_SETTINGS, data, self._actor(request))
        self.core.world_settings = data
        return reply(self._world_out())

    async def post_world_reset(self, request: web.Request) -> web.Response:
        self.core.world.reset()
        return await self._world_changed(self._actor(request), "world.reset")

    async def get_world_export(self, request: web.Request) -> web.Response:
        world = self.core.world.world
        if world is None or self.core.world.problem:
            raise ApiError(
                409, "world_broken", "The world does not load, so it cannot be exported."
            )
        await self.core.audit.record(self._actor(request), "world.export", {})
        return web.Response(
            body=write_archive(world),
            content_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{world.info.id}.world.zip"'},
        )

    async def post_world_import(self, request: web.Request) -> web.Response:
        if request.content_type != "application/zip":
            raise ApiError(415, "zip_required", "Send the world archive (a zip file).")
        try:
            world = read_archive(await request.read())
        except WorldError as err:
            raise ApiError(422, "invalid_archive", str(err)) from err
        self.core.world.save(world)
        return await self._world_changed(self._actor(request), "world.import")

    async def get_settings_export(self, request: web.Request) -> web.Response:
        """Every settings section as one JSON file, without secrets (ADR-014 point 3)."""
        current = await self.core.current_settings(self.core.settings_sections())
        await self.core.audit.record(self._actor(request), "settings.export", {})
        text = json.dumps(document(current), indent=2, ensure_ascii=False) + "\n"
        return web.Response(
            text=text,
            content_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="seneschal-settings.json"'},
        )

    async def _settings_import(
        self, raw: JsonValue
    ) -> tuple[dict[str, SectionCheck], dict[str, BaseModel], str]:
        sections = self.core.settings_sections()
        try:
            checked = check(raw, sections)
        except SettingsImportError as err:
            raise ApiError(422, "invalid_settings", str(err)) from err
        current = await self.core.current_settings(sections)
        return checked, current, fingerprint(current)

    async def post_settings_check(self, request: web.Request) -> web.Response:
        """The dry run of an import: what each section would change, or what is wrong with it.
        Nothing changes."""
        data = await body(request, SettingsCheckIn)
        checked, current, base = await self._settings_import(data.document)
        out: list[SettingsSectionCheck] = []
        for key, result in checked.items():
            problems = [SettingsProblem(path=p.path, message=p.message) for p in result.problems]
            found = (
                []
                if result.value is None
                else [
                    SettingsChange(path=c.path, before=c.before, after=c.after)  # pyright: ignore[reportArgumentType]
                    for c in changes({key: current[key]}, {key: result.value})
                ]
            )
            status = (
                "unknown"
                if not result.known
                else "invalid"
                if result.value is None
                else "changed"
                if found
                else "unchanged"
            )
            out.append(
                SettingsSectionCheck(section=key, status=status, problems=problems, changes=found)
            )
        return reply(SettingsCheckOut(base=base, sections=out))

    async def post_settings_import(self, request: web.Request) -> web.Response:
        """Apply the sections the administrator chose from a dry run, if the settings have not
        changed since it. The changed sections are stored in one transaction, then each is put
        to use; one that fails to be put to use is reported and takes effect at the next
        start."""
        data = await body(request, SettingsImportIn)
        checked, current, base = await self._settings_import(data.document)
        if data.base != base:
            raise ApiError(
                409,
                "settings_changed",
                "The settings changed after the import was checked; check it again.",
            )
        chosen: dict[str, BaseModel] = {}
        for key in sorted(set(data.sections)):
            result = checked.get(key)
            if result is None:
                raise ApiError(422, "not_in_file", f"The file has no section '{key}'.")
            if result.value is None:
                raise ApiError(
                    422, "section_invalid", f"Section '{key}' has problems; fix or skip it."
                )
            if result.value != current[key]:
                chosen[key] = result.value
        actor = self._actor(request)
        await self.core.settings.set_many(chosen, actor)
        sections = self.core.settings_sections()
        failed: list[SettingsFailure] = []
        for key, value in chosen.items():
            try:
                await sections[key].use(value)
            except Exception as err:
                log.warning("imported settings %s not put to use: %s", key, type(err).__name__)
                failed.append(SettingsFailure(section=key, message=f"{type(err).__name__}: {err}"))
        await self.core.audit.record(
            actor,
            "settings.import",
            {"sections": list(chosen), "failed": [f.section for f in failed]},
        )
        return reply(SettingsImported(sections=list(chosen), failed=failed))

    async def post_restart(self, request: web.Request) -> web.Response:
        """Restart the core, such as to finish a restore or apply the OTLP setting."""
        await self.core.audit.record(self._actor(request), "core.restart", {})
        self.core.request_restart()
        return web.Response(status=202)

    async def post_module_restart(self, request: web.Request) -> web.Response:
        """Restart one broken module with its stored settings, without restarting the core.
        Answers with the health summary, so the panel shows whether it now runs."""
        module_id = request.match_info["id"]
        if module_id not in self.core.modules.modules:
            raise ApiError(404, "not_found", "No such module.")
        if not self.core.modules.restartable(module_id):
            raise ApiError(
                409,
                "not_restartable",
                "This module does not need a restart, or it could not be loaded; "
                "restart Seneschal instead.",
            )
        await self.core.audit.record(self._actor(request), "module.restart", {"module": module_id})
        await self.core.modules.restart(module_id)
        return reply(self.core.health())

    async def get_updates(self, _request: web.Request) -> web.Response:
        return reply(UpdatesOut(state=self.core.updates.state(), value=self.core.update_settings))

    async def post_updates_check(self, request: web.Request) -> web.Response:
        """Ask now whether a newer release is out."""
        await self.core.updates.check()
        return await self.get_updates(request)

    async def put_update_settings(self, request: web.Request) -> web.Response:
        data = await body(request, UpdateSettingsIn)
        if data.value != self.core.update_settings:
            await self.core.settings.set(UPDATE_SETTINGS, data.value, self._actor(request))
            self.core.update_settings = data.value
        return await self.get_updates(request)

    def _module_out(self, loaded: LoadedModule) -> ModuleOut:
        host = self.core.modules
        m = loaded.manifest
        enabled = host.enabled(loaded.id)
        return ModuleOut(
            id=loaded.id,
            version=m.version if m else None,
            kinds=list(m.kinds) if m else [],
            enabled=enabled,
            running=loaded.instance is not None,
            health=loaded.health() if enabled else None,
            restartable=host.restartable(loaded.id),
            isolation=m.isolation if m else None,
            resources=m.resources if m else None,
            locales=list(m.locales) if m else [],
            network=list(m.network) if m else [],
            ha_domains=list(m.ha.domains) if m else [],
            ha_actions=list(m.ha.actions) if m else [],
            ha_commands=list(m.ha.commands) if m else [],
            secrets=list(m.secrets) if m else [],
            tools=[ModuleToolOut(id=t.id, description=t.description) for t in m.tools] if m else [],
            runtime_tools=m.runtime_tools if m else False,
        )

    async def get_modules(self, _request: web.Request) -> web.Response:
        modules = self.core.modules.modules
        return reply([self._module_out(modules[mid]) for mid in sorted(modules)])

    async def put_module_enabled(self, request: web.Request) -> web.Response:
        """Switch a module on or off at once (acceptance criterion 9); answers with the module
        as it now is, so the panel shows whether it started."""
        module_id = request.match_info["id"]
        if module_id not in self.core.modules.modules:
            raise ApiError(404, "not_found", "No such module.")
        data = await body(request, ModuleEnabledIn)
        actor = self._actor(request)
        if data.enabled != self.core.modules.enabled(module_id):
            await self.core.modules.set_enabled(module_id, data.enabled, actor)
            action = "module.enable" if data.enabled else "module.disable"
            await self.core.audit.record(actor, action, {"module": module_id})
        return reply(self._module_out(self.core.modules.modules[module_id]))

    async def get_sentences(self, _request: web.Request) -> web.Response:
        return reply(self._sentences())

    def _sentences(self) -> SentencesOut:
        found, state = self.core.tool_sentences()
        running = self.core.modules.tools()
        groups: dict[str, list[SentenceGroup]] = {}
        for item in found:
            origin, name = "module", item.source.removeprefix("module ")
            if item.source == PANEL_SOURCE:
                origin = "own"
            elif item.source.startswith("custom "):
                origin, name = "file", f"{item.source.removeprefix('custom ')}.json"
            groups.setdefault(item.tool, []).append(
                SentenceGroup(
                    locale=item.locale, origin=origin, source=name, sentences=list(item.sentences)
                )
            )
        tools = [
            ToolSentences(
                tool=tool,
                module=running[tool][0] if tool in running else None,
                description=running[tool][1].description if tool in running else "",
                matched=tool in running and tool not in state.disabled_tools,
                groups=given,
            )
            for tool, given in sorted(groups.items())
        ]
        locales = sorted({item.locale for item in found})
        return SentencesOut(tools=tools, locales=locales, problems=list(state.problems))

    async def put_sentences(self, request: web.Request) -> web.Response:
        data = await body(request, SentencesIn)
        sentences = [s for s in (" ".join(given.split()) for given in data.sentences) if s]
        await self.core.save_sentences(
            request.match_info["tool"],
            request.match_info["locale"],
            sentences,
            self._actor(request),
        )
        return reply(self._sentences())

    async def post_sentence_try(self, request: web.Request) -> web.Response:
        data = await body(request, SentenceTryIn)
        tried = await self.core.try_sentence(data.text, data.locale)
        return reply(
            SentenceTryOut(
                person=tried.person,
                meaning=tried.meaning,
                matches=[
                    SentenceMatchOut(tool=m.tool_id, arguments=dict(m.arguments))
                    for m in tried.matches
                ],
                home_assistant=_home_says(tried),
                ends=tried.ends,
                again=tried.again,
                last_resort=tried.last,
                requests=_each_does(tried),
            )
        )

    async def get_ha_sentences(self, request: web.Request) -> web.Response:
        locale = request.match_info["locale"]
        found = await asyncio.to_thread(ha_sentences.patterns, locale)
        return reply(
            HaSentencesOut(
                release=".".join(ha_sentences.version().split(".")[:2]),
                ha_version=self.core.ha.ha_version,
                topics=[
                    HaTopicOut(
                        topic=topic.id,
                        examples=[HaExampleOut(say=e.say, intent=e.intent) for e in topic.examples],
                    )
                    for topic in ha_sentences.topics(locale)
                ],
                intents=[
                    HaIntentOut(intent=intent, sentences=list(sentences))
                    for intent, sentences in found.items()
                ],
            )
        )

    async def get_phrases(self, _request: web.Request) -> web.Response:
        return reply(
            PhrasesOut(
                phrases=[
                    PhraseIn(says=list(phrase.says), means=phrase.means)
                    for phrase in self.core.phrases.settings.phrases
                ],
                languages=self.core.languages(),
            )
        )

    async def post_phrase_check(self, request: web.Request) -> web.Response:
        data = await body(request, MeaningIn)
        tried = await self.core.check_meaning(_spaced(data.means))
        return reply(
            MeaningOut(
                tool=_tool(tried),
                home_assistant=_home_says(tried),
                ends=tried.ends,
                again=tried.again,
                last_resort=tried.last,
                requests=_each_does(tried),
            )
        )

    async def put_phrases(self, request: web.Request) -> web.Response:
        data = await body(request, PhrasesIn)
        given = [
            {"says": [w for s in p.says if (w := _spaced(s))], "means": _spaced(p.means)}
            for p in data.phrases
        ]
        try:
            settings = PhraseSettings.model_validate({"phrases": given})
        except ValidationError as err:
            first = err.errors()[0]
            why = first["msg"].removeprefix("Value error, ")
            row = next((n for n in first["loc"] if isinstance(n, int)), None)
            where = "" if row is None else f"Phrase {row + 1}: "
            raise ApiError(422, "invalid_phrase", f"{where}{why}") from err
        await self.core.save_phrases(settings, self._actor(request))
        return await self.get_phrases(request)

    def _settings_module(self, request: web.Request) -> tuple[LoadedModule, type[BaseModel]]:
        loaded = self.core.modules.modules.get(request.match_info["id"])
        if loaded is None:
            raise ApiError(404, "not_found", "No such module.")
        if loaded.cls is None:
            raise ApiError(409, "not_loaded", "This module could not be loaded.")
        return loaded, loaded.cls.settings_model

    async def _module_settings_out(
        self, loaded: LoadedModule, model: type[BaseModel]
    ) -> ModuleSettingsOut:
        value = await self.core.settings.get(settings_key(loaded.id), model)
        return ModuleSettingsOut(
            value=value.model_dump(mode="json"),
            json_schema=model.model_json_schema(),
            module=self._module_out(loaded),
        )

    async def get_module_settings(self, request: web.Request) -> web.Response:
        loaded, model = self._settings_module(request)
        return reply(await self._module_settings_out(loaded, model))

    async def get_setting_choices(self, request: web.Request) -> web.Response:
        module = self.core.modules.instance(request.match_info["id"])
        if not isinstance(module, SettingChoices):
            raise ApiError(409, "no_choices", "The module is off, or does not say.")
        try:
            found = await module.setting_choices(request.match_info["field"])
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            raise ApiError(502, "ha_unavailable", f"Home Assistant did not answer: {err}") from err
        return reply([SettingChoiceOut(value=c.value, name=c.name) for c in found])

    async def put_module_settings(self, request: web.Request) -> web.Response:
        """Store a module's settings and restart it with them. Settings that do not validate
        change nothing, and each problem is named with its field."""
        loaded, model = self._settings_module(request)
        data = await body(request, ModuleSettingsIn)
        try:
            value = model.model_validate(data.value)
        except ValidationError as err:
            problems = [
                {
                    "path": ".".join(str(p) for p in e["loc"]),
                    "message": e["msg"].removeprefix("Value error, "),
                }
                for e in err.errors()
            ]
            return error(
                422, "invalid_settings", "These settings have problems.", problems=problems
            )
        current = await self.core.settings.get(settings_key(loaded.id), model)
        if value != current:
            await self.core.modules.configure(loaded.id, value, self._actor(request))
        return reply(await self._module_settings_out(loaded, model))

    def _speech_kind(self, module_id: str, servers: tuple[str, ...]) -> SpeechKindOut:
        host = self.core.modules
        loaded = host.modules.get(module_id)
        instance = host.instance(module_id)
        answered: Mapping[str, bool] = (
            instance.server_states() if isinstance(instance, ServerStates) else {}
        )
        return SpeechKindOut(
            module=module_id,
            installed=loaded is not None,
            enabled=host.enabled(module_id),
            health=loaded.health() if loaded is not None and host.enabled(module_id) else None,
            servers=[SpeechServerOut(uri=u, answered=answered.get(u, True)) for u in servers],
        )

    async def get_speech(self, _request: web.Request) -> web.Response:
        stt = await self.core.settings.get(settings_key(STT_MODULE), WyomingSttSettings)
        tts = await self.core.settings.get(settings_key(TTS_MODULE), WyomingTtsSettings)
        return reply(
            SpeechOut(
                stt=self._speech_kind(STT_MODULE, stt.servers),
                tts=self._speech_kind(TTS_MODULE, tts.servers),
                speaker_id=self.core.health().components.get("speaker_id"),
            )
        )

    async def post_speech_describe(self, request: web.Request) -> web.Response:
        """Ask a Wyoming server what it offers, before or after it is added."""
        data = await body(request, DescribeIn)
        try:
            info = await speech.describe(data.uri.strip())
        except ValueError as err:
            raise ApiError(422, "invalid_uri", "Give the server as tcp://host:port.") from err
        return reply(info)

    async def post_speech_test(self, request: web.Request) -> web.Response:
        """Have a speech-to-text server transcribe a spoken sample, before or after it is added.
        It may load its model first, so this can take a minute."""
        data = await body(request, DescribeIn)
        try:
            found = await self.core.test_speech_to_text(data.uri.strip())
        except ValueError as err:
            raise ApiError(422, "invalid_uri", "Give the server as tcp://host:port.") from err
        return reply(found)

    async def post_speech_discover(self, _request: web.Request) -> web.Response:
        """Find speech servers on the LAN for the administrator to add: announced ones, and
        the compose file's and Home Assistant's usual addresses. Takes a few seconds."""
        ha_host = urlparse(self.core.core_settings.ha_url).hostname
        stt = await self.core.settings.get(settings_key(STT_MODULE), WyomingSttSettings)
        tts = await self.core.settings.get(settings_key(TTS_MODULE), WyomingTtsSettings)
        return reply(await speech.discover(ha_host, (*stt.servers, *tts.servers)))

    async def post_speech_profile(self, request: web.Request) -> web.Response:
        """The servers a setup profile would use, found and asked what they offer; nothing is
        changed until the panel saves them. Takes a few seconds."""
        data = await body(request, ProfileIn)
        ha_host = urlparse(self.core.core_settings.ha_url).hostname
        try:
            plan = await speech.plan_profile(
                data.profile, data.host, keep_local=data.keep_local, ha_host=ha_host
            )
        except ValueError as err:
            raise ApiError(
                422, "invalid_host", "Give the other computer's name or address."
            ) from err
        return reply(plan)

    async def post_backup(self, request: web.Request) -> web.Response:
        """A backup archive, its secrets under the passphrase (ADR-017 point 7)."""
        data = await body(request, BackupIn)
        try:
            archive = await self.core.make_backup(data.passphrase, voice=data.include_voice)
        except BackupError as err:
            raise ApiError(422, "invalid_backup", str(err)) from err
        except SecretsLocked as err:
            raise ApiError(
                409, "secrets_locked", "Secrets are locked, so no backup can be made."
            ) from err
        await self.core.audit.record(
            self._actor(request), "backup.create", {"voice": data.include_voice}
        )
        day = Instant.now().format_iso()[:10]
        return web.Response(
            body=archive,
            content_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="seneschal-backup-{day}.zip"'},
        )

    def _backup_status(self) -> BackupStatus:
        def info(m: BackupManifest | None) -> BackupInfo | None:
            return (
                None
                if m is None
                else BackupInfo(created_ms=m.created_ms, core_version=m.core_version, voice=m.voice)
            )

        data_dir = self.core.config.data_dir
        return BackupStatus(
            pending=info(pending_restore(data_dir)), undo=info(undo_available(data_dir))
        )

    async def get_restore(self, _request: web.Request) -> web.Response:
        return reply(self._backup_status())

    async def post_restore(self, request: web.Request) -> web.Response:
        """Validate a backup and stage it for the next start. Multipart: `passphrase`, then
        `archive`."""
        if request.content_type != "multipart/form-data":
            raise ApiError(415, "multipart_required", "Send the passphrase and the archive.")
        reader = await request.multipart()
        passphrase: str | None = None
        archive = bytearray()
        while (part := await reader.next()) is not None:
            if not isinstance(part, BodyPartReader):
                raise ApiError(422, "invalid", "Unexpected nested parts.")
            if part.name == "passphrase":
                passphrase = (await part.read(decode=True)).decode("utf-8", "replace")
            elif part.name == "archive":
                while chunk := await part.read_chunk():
                    archive.extend(chunk)
                    if len(archive) > BACKUP_UPLOAD_MAX:
                        raise ApiError(413, "too_large", "The backup is too large.")
        if passphrase is None or not archive:
            raise ApiError(422, "invalid", "Send the passphrase and the archive.")
        try:
            manifest = await self.core.stage_restore(bytes(archive), passphrase)
        except BackupError as err:
            raise ApiError(422, "invalid_backup", str(err)) from err
        await self.core.audit.record(
            self._actor(request), "backup.restore_staged", {"created_ms": manifest.created_ms}
        )
        return reply(self._backup_status())

    async def delete_restore(self, request: web.Request) -> web.Response:
        cancel_restore(self.core.config.data_dir)
        await self.core.audit.record(self._actor(request), "backup.restore_cancelled", {})
        return reply(self._backup_status())

    async def post_restore_undo(self, request: web.Request) -> web.Response:
        if not stage_undo(self.core.config.data_dir):
            raise ApiError(409, "nothing_to_undo", "No restore can be undone.")
        await self.core.audit.record(self._actor(request), "backup.undo_staged", {})
        return reply(self._backup_status())

    async def put_display_voice(self, request: web.Request) -> web.Response:
        """Which of a display's commands voice may use, its speaking offset, and what it is told:
        who asked, what was heard and said, and alarms and reminders. The display must be connected,
        or remembered, so that its instance name is known."""
        data = await body(request, DisplayVoice)
        pairing_id = int(request.match_info["id"])
        displays = self.core.displays
        display = displays.connected.get(pairing_id) or displays.gone.get(pairing_id)
        memory = (await self.core.display_pairings.remembered()).get(pairing_id)
        hello = display.hello if display else (memory.hello if memory else None)
        if hello is None:
            if pairing_id not in {p.id for p in await self.core.display_pairings.all()}:
                raise ApiError(404, "not_found", "No such display client.")
            raise ApiError(409, "not_connected", "Connect the display client first.")
        for module in (DISPLAY_MODULE, PRESENCE_MODULE):
            if module not in self.core.modules.modules:
                raise ApiError(503, "module_missing", f"The module {module} is not installed.")
        instance = hello.key
        actor = self._actor(request)
        await self.core.set_display_voice(
            instance,
            data.disabled_commands,
            data.speaking_offset_ms,
            actor,
            tell_who=data.tell_who,
            captions=data.captions,
            reminders=data.reminders,
            change_reminders=data.change_reminders,
        )
        await self.core.audit.record(
            actor,
            "display.voice",
            {"pairing": pairing_id, "instance": instance, **data.model_dump()},
        )
        return web.Response(status=204)

    async def delete_display_remembered(self, request: web.Request) -> web.Response:
        """Forget an offline display client, and its voice settings."""
        pairing_id = int(request.match_info["id"])
        if pairing_id in self.core.displays.connected:
            raise ApiError(409, "connected", "The display client is connected.")
        if await self.core.forget_display(pairing_id, self._actor(request)) is None:
            raise ApiError(404, "not_found", "Seneschal remembers no such display client.")
        return web.Response(status=204)

    async def put_display_memory(self, request: web.Request) -> web.Response:
        """How long a display client that has not connected is remembered."""
        data = await body(request, DisplayMemory)
        actor = self._actor(request)
        await self.core.settings.set(DISPLAY_MEMORY, data, actor)
        await self.core.audit.record(actor, "display.memory", data.model_dump())
        await self.core.forget_old_displays()
        return web.Response(status=204)

    def _known_place(self, place: DisplayPlace) -> None:
        """Refuse a satellite or an area Home Assistant does not have."""
        rooms = self.core.rooms
        device, area = place.satellite_device_id, place.area_id
        if device is not None and device not in rooms.satellites:
            raise ApiError(422, "unknown_satellite", "Home Assistant has no such satellite.")
        if area is not None and area not in rooms.areas:
            raise ApiError(422, "unknown_area", "Home Assistant has no such area.")

    async def post_display(self, request: web.Request) -> web.Response:
        data = await body(request, NewDisplay)
        self._known_place(data)
        cert = self.core.certificate
        if cert is None:
            raise ApiError(503, "no_certificate", "Seneschal has no certificate to connect to.")
        pairing, token = await self.core.display_pairings.issue(data.name, data)
        await self.core.audit.record(
            self._actor(request),
            "display.pair",
            {"pairing": pairing.id, **data.model_dump(exclude={"address"})},
        )
        connection = surface.Pairing(
            url=f"wss://{data.address or request.host}", token=token, fingerprint=cert.fingerprint
        )
        return reply(DisplayCreated(pairing=pairing, code=connection.code()), status=201)

    async def put_display_place(self, request: web.Request) -> web.Response:
        """Where a display is: the satellite beside it, or the area it is in."""
        data = await body(request, DisplayPlace)
        self._known_place(data)
        await self.core.place_display(int(request.match_info["id"]), data, self._actor(request))
        return web.Response(status=204)

    async def put_display_name(self, request: web.Request) -> web.Response:
        """What people call a display."""
        data = await body(request, DisplayName)
        pairing_id = int(request.match_info["id"])
        await self.core.rename_display(pairing_id, data.name, self._actor(request))
        return web.Response(status=204)

    async def delete_display(self, request: web.Request) -> web.Response:
        # With its voice settings, so that another display of that name does not inherit them.
        await self.core.forget_display(int(request.match_info["id"]), self._actor(request))
        pairing = await self.core.display_pairings.revoke(int(request.match_info["id"]))
        await self.core.displays.disconnect(pairing.id)
        self.core.displays.refusals.pop(pairing.id, None)
        await self.core.audit.record(
            self._actor(request), "display.unpair", {"pairing": pairing.id, "name": pairing.name}
        )
        return web.Response(status=204)

    async def get_monitoring_settings(self, _request: web.Request) -> web.Response:
        core = self.core
        stored = core.secrets.unlocked and HEADERS_SECRET in await core.secrets.names()
        return reply(
            MonitoringOut(
                value=core.monitoring_settings,
                otlp_headers_set=stored,
                secrets_unlocked=core.secrets.unlocked,
            )
        )

    async def put_monitoring_settings(self, request: web.Request) -> web.Response:
        data = await body(request, MonitoringIn)
        actor = self._actor(request)
        if data.otlp_headers is not None:
            try:
                headers = parse_headers(data.otlp_headers)
            except HeadersError as err:
                raise ApiError(422, "invalid_headers", str(err)) from err
            try:
                if headers:
                    await self.core.secrets.set(HEADERS_SECRET, data.otlp_headers.strip(), actor)
                else:
                    await self.core.secrets.delete(HEADERS_SECRET, actor)
            except SecretsLocked as err:
                raise ApiError(
                    409, "secrets_locked", "Secrets are locked, so headers cannot be stored."
                ) from err
        await self.core.settings.set(MONITORING_SETTINGS, data.value, actor)
        await self.core.settings_sections()[MONITORING_SETTINGS].use(data.value)
        return await self.get_monitoring_settings(request)

    async def get_feedback(self, request: web.Request) -> web.Response:
        """What people said was wrong, newest first; the audit log records who read it."""
        try:
            kept = await self.core.feedback.all()
        except SecretsLocked as err:
            raise ApiError(
                409, "secrets_locked", "Secrets are locked, so feedback cannot be read."
            ) from err
        if kept:
            await self.core.audit.record(self._actor(request), "feedback.read", {})
        names = await self.core.identity.names()
        areas = self.core.rooms.areas
        characters = self.core.known
        return reply(
            [
                FeedbackReport(
                    id=k.id,
                    at_ms=k.at_ms,
                    done=k.done,
                    character_id=r.character_id,
                    character=c.name if (c := characters.get(r.character_id)) else None,
                    heard=r.heard,
                    expected=r.expected,
                    reply=r.reply,
                    outcome=r.outcome,
                    tool=r.tool,
                    room=a.name if (a := areas.get(r.area_id or "")) else None,
                    person=names.get(r.person_id or ""),
                    trace_id=r.trace_id,
                )
                for k in kept
                for r in (k.report,)
            ]
        )

    async def get_feedback_count(self, _request: web.Request) -> web.Response:
        return reply(FeedbackCount(new=await self.core.feedback.new()))

    async def get_notifiers(self, _request: web.Request) -> web.Response:
        found = self.core.rooms.notifiers.items()
        return reply(
            [
                NotifierOut(entity_id=e, name=name)
                for e, name in sorted(found, key=lambda n: (n[1].casefold(), n[0]))
            ]
        )

    def _alerter(self) -> Alerter:
        module = self.core.modules.instance(CALLS_MODULE)
        if not isinstance(module, Alerter):
            raise ApiError(409, "calls_off", "The calls skill is off or did not start.")
        return module

    async def get_alert_devices(self, _request: web.Request) -> web.Response:
        """What can be told of an emergency: phones, critically, and Home Assistant's other
        notify entities."""
        try:
            found = list(await self._alerter().alert_devices())
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            raise ApiError(502, "ha_unavailable", f"Home Assistant did not answer: {err}") from err
        rooms = self.core.rooms
        found += [
            AlertDevice(id=e, name=name, critical=False)
            for e, name in rooms.notifiers.items()
            if rooms.platforms.get(e) != "mobile_app"
        ]
        return reply(
            [
                AlertDeviceOut(id=d.id, name=d.name, critical=d.critical)
                for d in sorted(found, key=lambda d: (d.name.casefold(), d.id))
            ]
        )

    async def post_alert_test(self, request: web.Request) -> web.Response:
        data = await body(request, AlertTestIn)
        try:
            await self._alerter().test_alert(data.device)
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            raise ApiError(502, "not_sent", f"The test could not be sent: {err}") from err
        await self.core.audit.record(self._actor(request), "calls.test", {"device": data.device})
        return web.Response(status=204)

    async def get_music_players(self, _request: web.Request) -> web.Response:
        module = self.core.modules.instance(MUSIC_MODULE)
        if not isinstance(module, MusicPlayers):
            raise ApiError(409, "music_off", "The music skill is off or did not start.")
        try:
            found = await module.players()
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            raise ApiError(502, "ha_unavailable", f"Home Assistant did not answer: {err}") from err
        return reply([MusicPlayerOut(id=p.id, name=p.name, area_id=p.area_id) for p in found])

    async def _report(self, request: web.Request) -> int:
        report_id = int(request.match_info["id"])
        if not await self.core.feedback.exists(report_id):
            raise ApiError(404, "not_found", "No such feedback; it may have passed its time.")
        return report_id

    async def put_feedback(self, request: web.Request) -> web.Response:
        report_id = await self._report(request)
        data = await body(request, FeedbackIn)
        await self.core.feedback.mark(report_id, done=data.done)
        return reply(FeedbackCount(new=await self.core.feedback.new()))

    async def delete_feedback(self, request: web.Request) -> web.Response:
        report_id = await self._report(request)
        await self.core.feedback.delete(report_id)
        await self.core.audit.record(self._actor(request), "feedback.delete", {})
        return reply(FeedbackCount(new=await self.core.feedback.new()))

    async def get_traces(self, _request: web.Request) -> web.Response:
        """The latest requests' traces (ADR-022 point 1), newest first."""
        await self.core.tracing.flush()
        captured = await self.core.captures.traces()
        return reply(
            [
                t.model_copy(update={"captured": t.trace_id in captured})
                for t in await self.core.tracing.recent()
            ]
        )

    async def get_trace(self, request: web.Request) -> web.Response:
        await self.core.tracing.flush()
        spans = await self.core.tracing.spans(request.match_info["id"])
        if not spans:
            raise ApiError(404, "not_found", "No such trace; it may have passed its retention.")
        return reply(spans)

    async def get_capture(self, request: web.Request) -> web.Response:
        """What debug capture kept of a request (design 13); the audit log records who read it."""
        trace_id = request.match_info["id"]
        captured = await self.core.captures.get(trace_id)
        if captured is None:
            raise ApiError(404, "not_found", "Nothing is kept of this request.")
        await self.core.audit.record(self._actor(request), "capture.read", {"trace": trace_id})
        return reply(captured)

    async def get_capture_audio(self, request: web.Request) -> web.Response:
        """A captured request's audio; the audit log records who fetched it."""
        trace_id = request.match_info["id"]
        audio = await self.core.captures.audio(trace_id)
        if audio is None:
            raise ApiError(404, "not_found", "No audio is kept of this request.")
        await self.core.audit.record(self._actor(request), "capture.play", {"trace": trace_id})
        return web.Response(body=audio, content_type="audio/wav")

    async def delete_captures(self, request: web.Request) -> web.Response:
        await self.core.captures.clear()
        await self.core.audit.record(self._actor(request), "capture.clear", {})
        return web.Response(status=204)

    async def get_capture_settings(self, _request: web.Request) -> web.Response:
        return reply(self.core.captures.settings)

    async def put_capture_settings(self, request: web.Request) -> web.Response:
        """Turn debug capture on or off, from the next request on."""
        data = await body(request, CaptureSettings)
        if data.enabled and not self.core.secrets.unlocked:
            raise ApiError(409, "secrets_locked", "Secrets are locked, so nothing can be captured.")
        await self.core.settings.set(CAPTURE_SETTINGS, data, self._actor(request))
        self.core.captures.settings = data
        return reply(data)

    async def get_monitoring_tokens(self, _request: web.Request) -> web.Response:
        return reply(await self.core.monitoring_tokens.all())

    async def post_monitoring_token(self, request: web.Request) -> web.Response:
        data = await body(request, NewMonitoringToken)
        issued, token = await self.core.monitoring_tokens.issue(data.name)
        await self.core.audit.record(
            self._actor(request), "monitoring.issue", {"token": issued.id, "name": data.name}
        )
        return reply(MonitoringTokenCreated(monitoring_token=issued, token=token), status=201)

    async def delete_monitoring_token(self, request: web.Request) -> web.Response:
        revoked = await self.core.monitoring_tokens.revoke(int(request.match_info["id"]))
        if revoked is None:
            raise ApiError(404, "not_found", "No such monitoring token.")
        await self.core.audit.record(
            self._actor(request), "monitoring.revoke", {"token": revoked.id, "name": revoked.name}
        )
        return web.Response(status=204)

    async def post_pairing(self, request: web.Request) -> web.Response:
        data = await body(request, NewPairing)
        pairing_id, token = await self.core.pairings.issue(data.kind, data.name)
        await self.core.refresh_pairings()
        await self.core.audit.record(
            self._actor(request),
            "companion.pair",
            {"kind": data.kind, "pairing": pairing_id, "name": data.name},
        )
        pairing = next(p for p in await self.core.pairings.all() if p.id == pairing_id)
        cert = self.core.certificate
        return reply(
            PairingCreated(
                pairing=pairing, token=token, fingerprint=cert.fingerprint if cert else None
            ),
            status=201,
        )

    async def delete_pairing(self, request: web.Request) -> web.Response:
        pairing = await self.core.pairings.revoke(int(request.match_info["id"]))
        await self.core.companions.disconnect(pairing.id)
        await self.core.refresh_pairings()
        await self.core.audit.record(
            self._actor(request),
            "companion.unpair",
            {"kind": pairing.kind, "pairing": pairing.id, "name": pairing.name},
        )
        return web.Response(status=204)

    # People (design 7.3). Voice data never leaves through these routes: only names, counts
    # and scores.

    async def get_people(self, _request: web.Request) -> web.Response:
        identity = self.core.identity
        model = identity.current_model()
        return reply(
            PeopleOut(
                people=[
                    _person_out(p, model, identity.enrolment_state(p.id))
                    for p in await self.core.people.all()
                ],
                model=model,
                settings=self.core.identity_settings,
                min_samples=MIN_SAMPLES,
                max_samples=MAX_SAMPLES,
                satellite_samples=SATELLITE_SAMPLES,
                prompts=list(PROMPTS),
                secrets_unlocked=self.core.secrets.unlocked,
            )
        )

    async def post_person(self, request: web.Request) -> web.Response:
        data = await body(request, PersonDraft)
        person = await self.core.people.add(data.name, child=data.child)
        await self.core.audit.record(self._actor(request), "person.add", {"person": person.id})
        return reply(person, status=201)

    async def put_person(self, request: web.Request) -> web.Response:
        data = await body(request, PersonDraft)
        person = await self.core.people.rename(
            request.match_info["id"], data.name, child=data.child
        )
        await self.core.audit.record(self._actor(request), "person.rename", {"person": person.id})
        return reply(person)

    async def delete_person(self, request: web.Request) -> web.Response:
        person = await self.core.people.delete(request.match_info["id"])
        self.core.identity.forget(person.id)
        await self.core.audit.record(self._actor(request), "person.delete", {"person": person.id})
        return web.Response(status=204)

    async def delete_profile(self, request: web.Request) -> web.Response:
        person = await self.core.people.forget_profile(request.match_info["id"])
        self.core.identity.forget(person.id)
        await self.core.audit.record(
            self._actor(request), "person.forget_voice", {"person": person.id}
        )
        return reply(person)

    async def post_sample(self, request: web.Request) -> web.Response:
        """One enrolment recording, as 16-bit little-endian PCM with its rate in the query."""
        if request.content_type != "application/octet-stream":
            raise ApiError(415, "pcm_required", "Send the recording as raw 16-bit PCM.")
        try:
            rate = int(request.query.get("rate", ""))
            channels = int(request.query.get("channels", "1"))
        except ValueError as err:
            raise ApiError(422, "invalid", "Give the recording's rate and channels.") from err
        if not (8000 <= rate <= 48000 and channels in {1, 2}):
            raise ApiError(422, "invalid", "The rate or channels are not supported.")
        pcm = await request.read()
        result = await self.core.identity.enrol_sample(
            request.match_info["id"], pcm, rate, channels
        )
        return reply(
            SampleOut(accepted=result.accepted, speech_ms=result.speech_ms, samples=result.samples)
        )

    async def post_enrolment_start(self, request: web.Request) -> web.Response:
        data = await body(request, EnrolmentStart)
        person = await self.core.people.get(request.match_info["id"])
        confirmed = False
        if person.child:
            if not data.password:
                raise ApiError(
                    403,
                    "confirmation_needed",
                    "Enrolling a child needs your password, to confirm it.",
                )
            await self.core.accounts.confirm(self._current(request).account.id, data.password)
            confirmed = True
        state = await self.core.identity.start_enrolment(
            person.id, satellite=data.satellite, confirmed=confirmed
        )
        detail: dict[str, object] = {"person": person.id, "satellite": data.satellite is not None}
        if confirmed:
            detail["child_confirmed"] = True
        await self.core.audit.record(self._actor(request), "person.enrol_start", detail)
        return reply(_person_out(person, self.core.identity.current_model(), state))

    async def get_person_export(self, request: web.Request) -> web.Response:
        """Everything kept about a person, their voice profile included (design 13)."""
        person_id = request.match_info["id"]
        exported = await self.core.people.export(person_id)
        await self.core.audit.record(self._actor(request), "person.export", {"person": person_id})
        return web.Response(
            text=json.dumps(exported, indent=2),
            content_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="person-{person_id}.json"'},
        )

    async def post_enrolment(self, request: web.Request) -> web.Response:
        person_id = request.match_info["id"]
        await self.core.identity.finish_enrolment(person_id)
        await self.core.audit.record(self._actor(request), "person.enrol", {"person": person_id})
        return reply(await self.core.people.get(person_id))

    async def delete_enrolment(self, request: web.Request) -> web.Response:
        person = await self.core.people.get(request.match_info["id"])
        self.core.identity.cancel_enrolment(person.id)
        return web.Response(status=204)

    async def get_scores(self, request: web.Request) -> web.Response:
        return reply(await self.core.people.scores(request.match_info["id"]))

    async def put_person_need(self, request: web.Request) -> web.Response:
        """Change what a tool needs of a person. Neither a voice nor a name authorises
        anything (ADR-006): this only makes a person harder to impersonate by accident."""
        tool_id = request.match_info["tool"]
        data = await body(request, PersonNeedIn)
        if tool_id not in self.core.modules.tools():
            raise ApiError(404, "not_found", "No running skill offers that tool.")
        async with self._changing:
            tools = dict(self.core.person_needs.tools)
            if data.person is None:
                tools.pop(tool_id, None)
            else:
                tools[tool_id] = data.person
            needs = PersonNeeds(tools=tools)
            await self.core.settings.set(PERSON_NEEDS, needs, self._actor(request))
            self.core.person_needs = needs
        return web.Response(status=204)

    async def put_identity_settings(self, request: web.Request) -> web.Response:
        data = await body(request, IdentitySettings)
        await self.core.settings.set(IDENTITY_SETTINGS, data, self._actor(request))
        self.core.identity_settings = data
        return reply(data)

    async def get_quiet_times(self, _request: web.Request) -> web.Response:
        return reply(self.core.quiet)

    async def put_quiet_times(self, request: web.Request) -> web.Response:
        """When rooms are not spoken in unasked (design 8)."""
        data = await body(request, QuietTimes)
        await self.core.settings.set(QUIET_SETTINGS, data, self._actor(request))
        self.core.quiet = data
        return reply(data)

    async def get_retention_settings(self, _request: web.Request) -> web.Response:
        return reply(self.core.retention)

    async def put_retention_settings(self, request: web.Request) -> web.Response:
        """How long the database keeps what it stores (design 13); used from the next hourly
        housekeeping on."""
        data = await body(request, RetentionSettings)
        await self.core.settings.set(RETENTION_SETTINGS, data, self._actor(request))
        self.core.apply_retention(data)
        return reply(data)

    # Characters.

    def _character_out(self, c: Character) -> CharacterOut:
        core = self.core
        return CharacterOut(
            character=c,
            running=core.endpoint(c.id) is not None,
            problem=core.endpoint_problems.get(c.id),
            ha_problems=list(core.pipelines.problems(c.id)),
            renamed=bool(core.ha_setup.former(c.id)),
            portrait=(core.characters.root / c.id / PORTRAIT_FILE).is_file(),
        )

    async def get_characters(self, _request: web.Request) -> web.Response:
        known = sorted(self.core.known.values(), key=lambda c: (c.name.casefold(), c.id))
        return reply([self._character_out(c) for c in known])

    async def post_character(self, request: web.Request) -> web.Response:
        data = await body(request, CharacterDraft)
        character = await self.core.add_character(data, self._actor(request))
        return reply(self._character_out(character), status=201)

    async def put_character(self, request: web.Request) -> web.Response:
        data = await body(request, CharacterDraft)
        character = await self.core.update_character(
            request.match_info["id"], data, self._actor(request)
        )
        return reply(self._character_out(character))

    async def delete_character(self, request: web.Request) -> web.Response:
        await self.core.delete_character(request.match_info["id"], self._actor(request))
        return web.Response(status=204)

    async def get_voices(self, _request: web.Request) -> web.Response:
        voices = await self.core.voice_options()
        return reply(VoicesOut(voices=voices or [], listed=voices is not None))

    async def post_preview(self, request: web.Request) -> web.Response:
        data = await body(request, PreviewIn)
        audio = await self.core.preview(data.text, data.voice, data.language)
        return web.Response(body=audio, content_type="audio/wav")

    async def post_voice_check(self, request: web.Request) -> web.Response:
        checks = await self.core.check_voice(request.match_info["id"])
        return reply(VoiceChecksOut(checks=checks))

    # Response packs.

    async def get_packs(self, request: web.Request) -> web.Response:
        core = self.core
        packs = core.packs(request.match_info["id"])
        try:
            out = [
                PackOut(locale=locale, text=text, problems=core.pack_problems(text))
                for locale, text in packs.items()
            ]
        except CharacterError:  # no responder to check them: list them as they are
            out = [PackOut(locale=locale, text=text, problems=[]) for locale, text in packs.items()]
        shipped = sorted(core.characters.shipped_packs())
        return reply(PacksOut(packs=out, outcomes=core.outcome_catalogue(), shipped=shipped))

    async def put_pack(self, request: web.Request) -> web.Response:
        data = await body(request, PackIn)
        cid, locale = request.match_info["id"], request.match_info["locale"]
        await self.core.save_pack(cid, locale, data.text, self._actor(request))
        text = self.core.packs(cid)[locale]
        return reply(PackOut(locale=locale, text=text, problems=[]))

    async def delete_pack(self, request: web.Request) -> web.Response:
        await self.core.delete_pack(
            request.match_info["id"], request.match_info["locale"], self._actor(request)
        )
        return web.Response(status=204)

    async def post_pack_preview(self, request: web.Request) -> web.Response:
        data = await body(request, PackPreviewIn)
        facts, lines, references = self.core.preview_pack(
            request.match_info["id"],
            request.match_info["locale"],
            data.key,
            data.text,
            optional=data.optional,
            facts=data.facts,
        )
        out = [
            LinePreviewOut(
                **line.model_dump(), spoken=markup.plain(line.text) if line.text else None
            )
            for line in lines
        ]
        timezone = self.core.conversation.timezone
        return reply(
            PackPreviewOut(facts=facts, lines=out, timezone=timezone, references=references)
        )

    async def post_pack_sample(self, request: web.Request) -> web.Response:
        data = await body(request, PackSampleIn)
        outcome = await self.core.sample_outcome(
            request.match_info["id"], request.match_info["locale"], data.tool, data.arguments
        )
        return reply(
            PackSampleOut(key=outcome.key, severity=outcome.severity, facts=dict(outcome.facts))
        )

    async def get_export(self, request: web.Request) -> web.Response:
        cid = request.match_info["id"]
        data = await self.core.export_character(cid, self._actor(request))
        return web.Response(
            body=data,
            content_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{cid}.seneschal.zip"'},
        )

    async def _archive(self, request: web.Request) -> bytes:
        if request.content_type != "application/zip":
            raise ApiError(415, "zip_required", "Send the character archive (a zip file).")
        data = bytearray()  # its pictures make it larger than other requests may be
        async for chunk in request.content.iter_chunked(2**16):
            data.extend(chunk)
            if len(data) > ARCHIVE_MAX_TOTAL:
                raise ApiError(413, "too_large", "The archive is too large.")
        return bytes(data)

    async def post_import_inspect(self, request: web.Request) -> web.Response:
        return reply(await self.core.inspect_archive(await self._archive(request)))

    async def post_import(self, request: web.Request) -> web.Response:
        mode = request.query.get("mode", "")
        if mode not in {"new", "replace"}:
            raise ApiError(422, "invalid", "Say whether to add a new character or replace one.")
        data = await self._archive(request)
        character = await self.core.import_character(
            data, "new" if mode == "new" else "replace", self._actor(request)
        )
        return reply(self._character_out(character), status=201 if mode == "new" else 200)

    async def get_skills(self, _request: web.Request) -> web.Response:
        found: list[SkillOut] = []
        for module_id, loaded in sorted(self.core.modules.modules.items()):
            manifest = loaded.manifest
            if manifest is None or "skill" not in manifest.kinds:
                continue
            needs = self.core.person_needs.tools
            tools = [
                ToolOut(
                    id=t.id,
                    description=t.description,
                    read_only=t.read_only,
                    person=needs.get(t.id, t.person),
                    person_default=t.person,
                    always=t.anyones,
                )
                for t in manifest.tools
            ]
            found.append(SkillOut(id=module_id, running=loaded.instance is not None, tools=tools))
        return reply(found)

    # Portraits, with those of states and moods (ADR-031), and the shipped cast.

    def _add_cast(self, r: web.UrlDispatcher) -> None:
        portraits = f"{PREFIX}/characters/{{id:{_ID}}}/portraits"
        r.add_get(portraits, self.get_portraits)
        named = f"{portraits}/{{name:{PORTRAIT_NAME.pattern}}}"
        for path in (f"{PREFIX}/characters/{{id:{_ID}}}/portrait", named):
            r.add_get(path, self.get_portrait)
            r.add_put(path, self.put_portrait)
            r.add_delete(path, self.delete_portrait)
        r.add_get(f"{PREFIX}/shipped-characters", self.get_shipped_characters)
        r.add_post(f"{PREFIX}/shipped-characters/{{id:{_ID}}}", self.post_shipped_character)
        r.add_get(f"{PREFIX}/shipped-characters/{{id:{_ID}}}/portrait", self.get_shipped_portrait)

    @staticmethod
    def _image(data: bytes | None) -> web.Response:
        if data is None:
            raise ApiError(404, "not_found", "There is no such picture.")
        return web.Response(
            body=data, content_type="image/webp", headers={"Cache-Control": "no-cache"}
        )

    async def get_portraits(self, request: web.Request) -> web.Response:
        cid = request.match_info["id"]
        lines = self.core.cues(cid)
        have = self.core.characters.portrait_names(cid)
        found = {n for n in lines if PORTRAIT_NAME.fullmatch(n)}.union(have)
        moods = sorted(found.difference(surface.STATES), key=lambda n: (-lines[n], n))
        pictures = [
            PictureOut(name=n, state=n in surface.STATES, lines=lines[n], present=n in have)
            for n in (*surface.STATES, *moods)
        ]
        return reply(PicturesOut(pictures=pictures, most=PORTRAITS_MAX))

    async def get_portrait(self, request: web.Request) -> web.Response:
        cid, name = request.match_info["id"], request.match_info.get("name")
        self.core.character(cid)  # 404 for no such character
        return self._image(await asyncio.to_thread(self.core.characters.portrait, cid, name))

    async def put_portrait(self, request: web.Request) -> web.Response:
        cid, name = request.match_info["id"], request.match_info.get("name")
        if request.content_type != "image/webp":
            raise ApiError(415, "webp_required", "Send the picture as a WebP image.")
        data = await request.read()
        if problem := portrait_problem(data, name):
            raise ApiError(422, "invalid_portrait", problem)
        await self.core.set_portrait(cid, data, self._actor(request), name)
        return web.Response(status=204)

    async def delete_portrait(self, request: web.Request) -> web.Response:
        cid, name = request.match_info["id"], request.match_info.get("name")
        await self.core.set_portrait(cid, None, self._actor(request), name)
        return web.Response(status=204)

    async def get_shipped_characters(self, _request: web.Request) -> web.Response:
        return reply(
            [
                ShippedCharacterOut(
                    character=s.character,
                    packs=sorted(s.packs),
                    portrait=s.portrait is not None,
                )
                for s in self.core.shipped_missing()
            ]
        )

    async def post_shipped_character(self, request: web.Request) -> web.Response:
        character = await self.core.add_shipped(request.match_info["id"], self._actor(request))
        return reply(self._character_out(character), status=201)

    async def get_shipped_portrait(self, request: web.Request) -> web.Response:
        shipped = shipped_cast().get(request.match_info["id"])
        return self._image(shipped.portrait if shipped else None)

    async def get_shipped_pack(self, request: web.Request) -> web.Response:
        locale = request.match_info["locale"]
        text = self.core.characters.shipped_packs().get(locale)
        if text is None:
            raise ApiError(404, "not_found", "Seneschal ships no pack in that language.")
        return reply(PackOut(locale=locale, text=text, problems=[]))

    # Set up in Home Assistant.

    async def get_ha_setup(self, _request: web.Request) -> web.Response:
        core = self.core
        characters: list[CharacterSetup] = []
        for endpoint in core.endpoints:
            c = endpoint.character
            names = program_names(c)
            characters.append(
                CharacterSetup(
                    id=c.id,
                    name=c.name,
                    language=c.language,
                    port=c.port,
                    voice=c.id,
                    stt_name=names.stt,
                    tts_name=names.tts,
                    agent_name=names.agent,
                    pipeline_name=pipeline_name(c),
                    problems=list(core.pipelines.problems(c.id)),
                )
            )
        addresses = core.core_settings.announce_addresses
        deleted = [
            DeletedOut(id=cid, name=d.name, pipeline=d.pipeline_id is not None)
            for cid, d in sorted(core.ha_setup.state.deleted.items())
        ]
        return reply(
            HaSetupInfo(
                characters=characters,
                deleted=deleted,
                ha_url=core.core_settings.ha_url,
                announce_address=addresses[0] if addresses else None,
                calendar=await self._wants_calendar(),
            )
        )

    async def _wants_calendar(self) -> bool:
        """Whether alarms and reminders are there, and have no calendar."""
        if REMINDERS_MODULE not in self.core.modules.modules:
            return False
        key = settings_key(REMINDERS_MODULE)
        return (await self.core.settings.get(key, RemindersSettings)).calendar is None

    async def post_ha_setup_start(self, request: web.Request) -> web.Response:
        data = await body(request, HaSetupStart)
        origin = f"{request.scheme}://{request.host}"
        url = self.core.ha_setup.start(
            self._current(request).account.id,
            origin,
            data.ha_url,
            data.wyoming_host,
            remove=tuple(data.remove),
            calendar=data.calendar,
        )
        return reply(HaSetupRedirect(authorize_url=url))

    async def post_ha_setup_finish(self, request: web.Request) -> web.Response:
        data = await body(request, HaSetupFinish)
        actor = self._actor(request)
        report: SetupReport = await self.core.ha_setup.finish(
            self._current(request).account.id,
            data.state,
            data.code,
            [e.character for e in self.core.endpoints],
            actor,
        )
        made = report.calendar
        if made is not None and made.entity_id is not None and await self._wants_calendar():
            async with self._changing:
                key = settings_key(REMINDERS_MODULE)
                current = await self.core.settings.get(key, RemindersSettings)
                chosen = current.model_copy(update={"calendar": made.entity_id})
                await self.core.modules.configure(REMINDERS_MODULE, chosen, actor)
        await self.core.audit.record(
            actor,
            "ha_setup.run",
            {
                "revoked": report.revoked,
                **({"calendar": made.calendar} if made is not None else {}),
                "characters": {
                    r.character_id: f"entry {r.entry}, pipeline {r.pipeline}"
                    for r in report.characters
                },
                "removed": {
                    r.character_id: f"entry {r.entry}, pipeline {r.pipeline}"
                    for r in report.removed
                },
            },
        )
        await self.core.pipelines.check()
        return reply(report)

    # Devices.

    async def get_satellites(self, _request: web.Request) -> web.Response:
        satellites = self.core.satellites
        timers = await self.core.settings.get(settings_key(TIMERS_MODULE), TimersSettings)
        module = self.core.modules.instance(TIMERS_MODULE)
        ringing: Mapping[str, Rings] = {}
        if isinstance(module, RingChecker):
            try:
                ringing = await module.ringing()
            except (HomeAssistantError, HomeAssistantUnavailable) as err:
                log.info("cannot tell which satellites can ring: %s", err)
        return reply(
            DevicesOut(
                satellites=await satellites.list(),
                areas=satellites.areas(),
                timer_satellites=timers.room_timer_satellite,
                ringing=dict(ringing),
            )
        )

    async def put_timer_satellite(self, request: web.Request) -> web.Response:
        """Choose which of a room's satellites holds the timers started there by name."""
        data = await body(request, TimerSatellite)
        area = request.match_info["area"]
        rooms = self.core.rooms
        if area not in rooms.areas:
            raise ApiError(404, "not_found", "Home Assistant has no such area.")
        if data.device_id is not None:
            satellite = rooms.satellites.get(data.device_id)
            if satellite is None:
                raise ApiError(422, "unknown_satellite", "No such satellite.")
            room = rooms.room_for(data.device_id, satellite.entity_id)
            if room is None or room.id != area:
                raise ApiError(422, "not_in_room", "That satellite is not in that room.")
        if TIMERS_MODULE not in self.core.modules.modules:
            raise ApiError(503, "module_missing", "The timers module is not installed.")
        async with self._changing:
            current = await self.core.settings.get(settings_key(TIMERS_MODULE), TimersSettings)
            chosen = dict(current.room_timer_satellite)
            if data.device_id is None:
                chosen.pop(area, None)
            else:
                chosen[area] = data.device_id
            updated = current.model_copy(update={"room_timer_satellite": chosen})
            await self.core.modules.configure(TIMERS_MODULE, updated, self._actor(request))
        return web.Response(status=204)

    async def put_assignment(self, request: web.Request) -> web.Response:
        data = await body(request, Assignment)
        device = request.match_info["device"]
        result: AssignmentResult = await self.core.satellites.assign(device, data)
        await self.core.audit.record(
            self._actor(request),
            "satellite.assign",
            {"device": device, **data.model_dump(exclude_none=True), "settled": result.settled},
        )
        return reply(result)

    async def put_more(self, request: web.Request) -> web.Response:
        """Choose whether a satellite listens for more after a reply."""
        data = await body(request, ListenForMore)
        device = request.match_info["device"]
        if device not in self.core.rooms.satellites:
            raise ApiError(404, "not_found", "No such satellite.")
        async with self._changing:
            chosen = dict(self.core.listening.settings.satellites)
            chosen.pop(device, None)
            if data.more != "auto":
                chosen[device] = data.more
            settings = ListeningSettings(satellites=chosen)
            await self.core.settings.set(LISTENING_SETTINGS, settings, self._actor(request))
            self.core.listening.settings = settings
        return reply(await self.core.satellites.get(device))

    async def put_room(self, request: web.Request) -> web.Response:
        data = await body(request, RoomOverride)
        device = request.match_info["device"]
        rooms = self.core.rooms
        if device not in rooms.satellites:
            raise ApiError(404, "not_found", "No such satellite.")
        if data.area_id is not None and data.area_id not in rooms.areas:
            raise ApiError(422, "unknown_area", "Home Assistant has no such area.")
        async with self._changing:
            overrides = dict(rooms.overrides)
            if data.area_id is None:
                overrides.pop(device, None)
            else:
                overrides[device] = data.area_id
            settings = RoomSettings(overrides=overrides)
            await self.core.settings.set(ROOM_SETTINGS, settings, self._actor(request))
            rooms.set_overrides(settings)
        return reply(await self.core.satellites.get(device))

    async def not_found(self, _request: web.Request) -> web.Response:
        return error(404, "not_found", "No such Admin API path.")

    # The panel.

    async def panel(self, request: web.Request) -> web.StreamResponse:
        root = self.panel_dir
        if root is None or not (root / "index.html").exists():
            return web.Response(
                text="The admin panel is not built. Run `pnpm build` in admin/.\n",
                status=503,
                content_type="text/plain",
            )
        tail = request.match_info.get("tail", "")
        candidate = (root / tail).resolve()
        if tail and candidate.is_file() and candidate.is_relative_to(root.resolve()):
            response = web.FileResponse(candidate)
            if tail.startswith("assets/"):  # file names carry a content hash
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            return response
        if tail.startswith("assets/"):  # from the panel of another version: see its router
            raise web.HTTPNotFound
        response = web.FileResponse(root / "index.html")  # the app routes everything else
        response.headers["Cache-Control"] = "no-cache"
        return response


class FeedbackReport(Model):
    """What someone reported of a reply (core.skill.feedback)."""

    id: int
    at_ms: int
    done: bool
    character_id: str
    #: The character's name; None once it is deleted.
    character: str | None
    heard: str
    expected: str
    reply: str
    outcome: str
    tool: str | None
    room: str | None
    person: str | None
    trace_id: str | None


class FeedbackCount(Model):
    """How many reports are not marked done, for the menu."""

    new: int


class FeedbackIn(Model):
    done: bool


class NotifierOut(Model):
    """Something in Home Assistant that can be sent a notification, such as a phone."""

    entity_id: str
    name: str


class AlertDeviceOut(Model):
    """Something in Home Assistant that can be told of an emergency (core.skill.calls)."""

    id: str
    name: str
    #: Whether it can sound even while it is silenced.
    critical: bool


class MusicPlayerOut(Model):
    """A Music Assistant player in Home Assistant (core.skill.music_assistant)."""

    id: str
    name: str
    #: The room it is in, by area ID.
    area_id: str | None


class AlertTestIn(Model):
    device: str = Field(pattern=r"^notify\.[a-z0-9_]+$", max_length=255)


class ErrorBody(Model):
    code: str
    message: str
    #: For settings that do not validate: each problem, by its field's dotted path.
    problems: list[SettingsProblem] | None = None


class ErrorOut(Model):
    error: ErrorBody


def _commands(
    commands: Iterable[surface.Command],
    unavailable: Mapping[str, Mapping[str, str]],
    off: tuple[str, ...],
) -> list[DisplayCommandOut]:
    """A display client's commands for the panel, with what to say for them in English (the panel's
    language) or else in the first language the client gives."""
    out: list[DisplayCommandOut] = []
    for command in sorted(commands, key=lambda c: c.id):
        if (action := surface.ACTIONS.get(command.id)) is not None:
            sentences = action.examples
        else:
            sentences = command.sentences.get("en") or next(iter(command.sentences.values()), ())
        reasons = unavailable.get(command.id)
        out.append(
            DisplayCommandOut(
                id=command.id,
                description=command.description,
                sentences=list(sentences),
                voice=command.id not in off,
                person=command.person,
                unavailable=(
                    None
                    if reasons is None
                    else reasons.get("en") or next(iter(reasons.values()), "")
                ),
            )
        )
    return out


def _person_out(person: Person, model: str | None, state: EnrolmentState | None) -> PersonOut:
    return PersonOut(
        person=person,
        needs_enrolment=None not in (person.model, model) and person.model != model,
        pending_samples=0 if state is None else state.samples,
        enrolling_satellite=None if state is None else state.satellite,
        prompt=None if state is None else state.prompt,
    )


def json_schemas() -> dict[str, Any]:
    """Every Admin API model's JSON Schema, for the panel's generated types (ADR-018 5)."""
    from seneschal.core.app import HealthSummary  # noqa: PLC0415 - app imports this module

    models: list[type[BaseModel]] = [
        SetupState,
        ShippedCharacterOut,
        SetupRequest,
        SignIn,
        SessionOut,
        NewAccount,
        PasswordChange,
        PasswordCheck,
        NewAuthenticatorOut,
        AuthenticatorCode,
        RecoveryCodesOut,
        PasskeysOut,
        PasskeyOptions,
        NewPasskey,
        PasskeySignIn,
        CoreSettingsOut,
        CoreSettingsIn,
        QuietTimes,
        RetentionSettings,
        UpdatesOut,
        UpdateSettingsIn,
        AuditEntry,
        TlsOut,
        CharacterOut,
        CharacterDraft,
        VoicesOut,
        VoiceChecksOut,
        PreviewIn,
        speech.TranscriptionTest,
        SentencesOut,
        SentencesIn,
        SentenceTryIn,
        SentenceTryOut,
        PhrasesOut,
        PhrasesIn,
        MeaningIn,
        MeaningOut,
        HaSentencesOut,
        PacksOut,
        PackIn,
        PackPreviewIn,
        PackPreviewOut,
        PackSampleIn,
        PackSampleOut,
        SkillOut,
        ModuleOut,
        ModuleEnabledIn,
        ModuleSettingsOut,
        ModuleSettingsIn,
        SpeechOut,
        DescribeIn,
        ProfileIn,
        speech.ServerInfo,
        speech.FoundServer,
        speech.ProfilePlan,
        ArchiveSummary,
        PicturesOut,
        HaSetupInfo,
        HaSetupStart,
        HaSetupRedirect,
        HaSetupFinish,
        SetupReport,
        DevicesOut,
        Assignment,
        AssignmentResult,
        ListenForMore,
        RoomOverride,
        TimerSatellite,
        CompanionsOut,
        NewPairing,
        PairingCreated,
        DisplaysOut,
        NewDisplay,
        DisplayName,
        DisplayPlace,
        DisplayCreated,
        DisplayVoice,
        WorldIn,
        WorldOut,
        SettingsCheckIn,
        SettingsCheckOut,
        SettingsImportIn,
        SettingsImported,
        BackupIn,
        BackupStatus,
        MonitoringToken,
        NewMonitoringToken,
        MonitoringTokenCreated,
        TraceSummary,
        SpanOut,
        Captured,
        CaptureSettings,
        FeedbackCount,
        FeedbackIn,
        FeedbackReport,
        NotifierOut,
        AlertDeviceOut,
        MusicPlayerOut,
        SettingChoiceOut,
        AlertTestIn,
        MonitoringSettings,
        MonitoringOut,
        MonitoringIn,
        PeopleOut,
        PersonDraft,
        EnrolmentStart,
        PersonNeedIn,
        SampleOut,
        Score,
        ErrorOut,
        HealthSummary,
    ]
    _, schema = models_json_schema(
        [(m, "serialization") for m in models], title="Seneschal Admin API"
    )
    return schema


def _detail(text: str) -> dict[str, Any]:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}
