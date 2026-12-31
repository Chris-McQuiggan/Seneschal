"""The core: wires storage, Home Assistant, modules and character endpoints together."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import logging
import signal
import socket
import tempfile
import wave
from collections import Counter
from collections.abc import (
    AsyncIterator,
    Callable,
    Collection,
    Coroutine,
    Iterable,
    Mapping,
    Sequence,
)
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path
from typing import Literal, cast
from urllib.parse import urlparse

import seneschal_surface as surface
from aiohttp import web
from pydantic import BaseModel, ConfigDict, ValidationError
from whenever import Date, Instant

from seneschal import __version__
from seneschal.api import (
    AudioFormat,
    ClaimRecognizer,
    Fact,
    Health,
    HomeAssistantError,
    HomeAssistantUnavailable,
    IntentMatch,
    IntentRecognizer,
    KnownPerson,
    LinePreview,
    NoSettings,
    Outcome,
    PackEditor,
    ReadyVoice,
    Reference,
    Rehearsing,
    RequestContext,
    Responder,
    SatellitePlace,
    SatelliteState,
    SentenceEditor,
    SentenceState,
    ServerStates,
    SharedPacks,
    Skill,
    SlotLists,
    SpeechChunk,
    SpeechUnavailable,
    SttProvider,
    SttTester,
    SubstituteSpeaker,
    TtsProvider,
    Voice,
    VoiceCatalogue,
    VoiceCheck,
    VoiceChecker,
    VoiceKeeper,
    VoiceOption,
    WorldState,
)
from seneschal.core import backup, export, several, speech, tls
from seneschal.core.accounts import Accounts
from seneschal.core.announcing import SatelliteAnnouncements
from seneschal.core.answering import Answering, Pictures
from seneschal.core.capture import CAPTURE_SETTINGS, CAPTURE_TABLE, Captures, CaptureSettings
from seneschal.core.characters import (
    PORTRAITS_MAX,
    Archive,
    ArchiveSummary,
    Character,
    CharacterDraft,
    CharacterError,
    CharacterStore,
    Shipped,
    copy_name,
    free_port,
    new_id,
    read_archive,
    shipped_cast,
    write_archive,
)
from seneschal.core.companions import KINDS, Pairings, in_use
from seneschal.core.config import CORE_SETTINGS, HA_TOKEN_SECRET, CoreConfig, CoreSettings
from seneschal.core.conversation import (
    DELEGATE_MODULE,
    INTENT_MODULE,
    RESPONDER_MODULE,
    Conversation,
    Line,
    left_to_last,
    not_followed,
    says_why,
)
from seneschal.core.displays import (
    DISPLAY_MEMORY,
    DISPLAY_MODULE,
    PRESENCE_MODULE,
    REMINDERS_MODULE,
    DisplayMemory,
    DisplayPairing,
    DisplayPairings,
    DisplayPlace,
    Remembered,
)
from seneschal.core.ending import asks_again, called, ends, without_name
from seneschal.core.entity_states import (
    CALENDARS,
    NO_VALUE,
    SATELLITES,
    SUN,
    WEATHER,
    DomainStates,
    EntityStates,
)
from seneschal.core.fallback import FallbackLines
from seneschal.core.feedback import FEEDBACK_TABLE, Feedback
from seneschal.core.ha_sentences import Asked, understand
from seneschal.core.ha_setup import HaSetup
from seneschal.core.holidays import HolidayCalendar
from seneschal.core.identity import Identity
from seneschal.core.ledger import TranscriptReach
from seneschal.core.listening import (
    LISTENING_SETTINGS,
    Beside,
    Listening,
    ListeningSettings,
)
from seneschal.core.metrics import (
    CONTENT_TYPE,
    MONITORING_SETTINGS,
    Metrics,
    MetricsProcessor,
    MonitoringSettings,
)
from seneschal.core.modules import (
    MODULES_SETTINGS,
    ModuleHost,
    ModulesSettings,
    settings_key,
)
from seneschal.core.monitoring import MonitoringTokens
from seneschal.core.packs import (
    LOCALE_PATTERN,
    SAMPLE_ROOM,
    CatalogueEntry,
    catalogue,
    cues,
    sample_facts,
)
from seneschal.core.passkeys import Passkeys
from seneschal.core.people import (
    IDENTITY_SETTINGS,
    PERSON_NEEDS,
    IdentitySettings,
    People,
    PersonNeeds,
)
from seneschal.core.phrases import PHRASE_SETTINGS, Phrases, PhraseSettings, fill, placeholders
from seneschal.core.pipelines import UNUSED, PipelineCheck
from seneschal.core.quiet import QUIET_SETTINGS, QuietTimes
from seneschal.core.rooms import (
    ROOM_SETTINGS,
    Area,
    Floor,
    RoomPlaces,
    Rooms,
    RoomSettings,
    spoken_names,
)
from seneschal.core.satellites import Satellites
from seneschal.core.schema import MIGRATIONS
from seneschal.core.sentences import SentencesError, SentenceStore, SourceSentences, by_tool
from seneschal.core.settings import (
    RETENTION_SETTINGS,
    AuditLog,
    RetentionSettings,
    SettingsStore,
)
from seneschal.core.settings_export import Section
from seneschal.core.storage import Database
from seneschal.core.tracing import Tracing
from seneschal.core.unasked import Unasked
from seneschal.core.updates import UPDATE_SETTINGS, UpdateCheck, UpdateSettings
from seneschal.core.vault import KeyUnavailable, Secrets, SecretsLocked, read_wrapping_key
from seneschal.core.world import WORLD_SETTINGS, Sun, WorldSettings, WorldStore, read_sun
from seneschal.modules.skill_display import DisplaySettings
from seneschal.modules.skill_reminders import RemindersSettings
from seneschal.modules.skill_timers import TimersSettings
from seneschal.modules.stt_wyoming import WyomingSttSettings
from seneschal.modules.surface_display import PresenceSettings
from seneschal.modules.tts_wyoming import WyomingTtsSettings
from seneschal.transports.admin_api import AdminApi
from seneschal.transports.announce import Announcer
from seneschal.transports.character_endpoint import CharacterEndpoint, Network, parse_networks
from seneschal.transports.companion import Companions
from seneschal.transports.home_assistant import HomeAssistantClient, HomeAssistantConfig
from seneschal.transports.surface import Display, Displays, NotAllowed

log = logging.getLogger(__name__)

PANEL_DIR = Path(__file__).resolve().parent.parent / "panel"
STT_MODULE = "core.stt.wyoming"
TTS_MODULE = "core.tts.wyoming"
# A preview or a voice check may be the first use of a voice, which a server such as Piper
# downloads or loads before it speaks; no one is waiting in a conversation, so it may take far
# longer than a reply.
PREVIEW_FIRST_AUDIO_S = 60.0


class HealthSummary(BaseModel):
    """The health summary (design 14.2); no personal data (ADR-022)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Literal["ok", "degraded", "down"]
    version: str
    components: dict[str, Health]
    notices: tuple[str, ...]
    #: Modules that failed to start, so the panel offers to restart them.
    restartable: tuple[str, ...] = ()


def worst(states: list[Health]) -> Literal["ok", "degraded", "down"]:
    order = {"ok": 0, "degraded": 1, "down": 2}
    level = max((order[h.state] for h in states), default=0)
    return ("ok", "degraded", "down")[level]


#: How often finished spans are written to the trace store.
TRACE_FLUSH_S = 2.0
#: How long the pack editor waits for a read-only tool's real facts.
SAMPLE_TIMEOUT_S = 10.0


@dataclass(frozen=True)
class TriedSentence:
    """What a request would do, for the panel."""

    #: Who it says is speaking.
    person: str | None
    #: What it is treated as, when it is one of the administrator's phrases.
    meaning: str | None
    #: The tools it matches, best first.
    matches: tuple[IntentMatch, ...]
    #: What comes of each thing that it wants of Home Assistant, when no tool matches.
    home: tuple[Asked, ...]
    #: Home Assistant was asked what it makes of it, and did not say.
    silent: bool
    #: It ends the conversation, always or only while the character is listening for more.
    ends: Literal["always", "listening"] | None = None
    #: The tool that answers if Home Assistant does not understand it.
    last: str | None = None
    #: It asks for the last reply again; what it matches is tried only when there is none.
    again: bool = False
    #: The requests in it, when it is several, and what each would do.
    requests: tuple[tuple[str, TriedSentence], ...] = ()


def _tried(
    home: tuple[Asked, ...] | None,
    last: str | None,
    *,
    person: str | None = None,
    meaning: str | None = None,
    matches: tuple[IntentMatch, ...] = (),
    ends: Literal["always", "listening"] | None = None,
) -> TriedSentence:
    """A request that may go to Home Assistant, and then to the `last` tool: which is sure to
    answer one that Home Assistant is not asked for, or never gets it."""
    instead = [asked.instead for asked in home or () if asked.instead is not None]
    if last is not None and instead:
        if all(left_to_last(outcome) for outcome in instead):
            home = ()
        else:
            last = None
    return TriedSentence(person, meaning, matches, home or (), home is None, ends, last)


class Core:
    """The Seneschal core service."""

    #: The core's own settings, once read.
    core_settings: CoreSettings = CoreSettings()
    #: The household's settings for the world, once read.
    world_settings: WorldSettings = WorldSettings()
    #: Home Assistant's home latitude, once read, for the hemisphere.
    latitude: float | None = None
    #: How long the database keeps what it stores, once read (design 13).
    retention: RetentionSettings = RetentionSettings()
    #: How OTLP export is going; None while it is not set up, so health shows nothing for it.
    export_status: export.ExportStatus | None = None
    #: The monitoring the administrator turned on, once read (ADR-022).
    monitoring_settings: MonitoringSettings = MonitoringSettings()
    #: Whether, and where, to check for a newer release, once read.
    update_settings: UpdateSettings = UpdateSettings()
    #: Home Assistant's host as last looked up, and its addresses.
    _ha_found: tuple[str, tuple[str, ...]] = ("", ())
    #: The administrator's phrases, replaced as a whole when they change.
    phrases = Phrases()

    def __init__(self, config: CoreConfig) -> None:  # noqa: PLR0915 - one line for each part
        self.config = config
        self.db = Database(
            config.data_dir / "seneschal.db",
            MIGRATIONS,
            not_in_snapshots=(CAPTURE_TABLE, FEEDBACK_TABLE),
        )
        self.settings = SettingsStore(self.db)
        self.secrets = Secrets(self.db)
        self.audit = AuditLog(self.db)
        self.accounts = Accounts(self.db, config.data_dir, self.secrets)
        self.passkeys = Passkeys(self.db, self.accounts)
        self.pairings = Pairings(self.db)
        self.tracing = Tracing(self.db)
        self.companions = Companions(
            self.pairings,
            self.audit.record,
            self.refresh_pairings,
            on_spans=self.tracing.ingest,
            on_connect=self._companion_connected,
        )
        self.display_pairings = DisplayPairings(self.db)
        self.monitoring_tokens = MonitoringTokens(self.db)
        self.metrics = Metrics(self._component_states, servers=self._server_states)
        self.tracing.add_processor(MetricsProcessor(lambda: self.metrics))
        self.updates = UpdateCheck(lambda: self.update_settings)
        self.displays = Displays(
            self.display_pairings,
            self.audit.record,
            portraits=self.characters_portrait,
            places=self._display_place,
            people=self._display_people,
        )
        #: The kinds of companion service set up (`in_use`); the others are not.
        self.paired_kinds: set[str] = set()
        self.people = People(self.db, self.secrets)
        self.people.on_names_changed = self._names_changed
        #: What the people Seneschal knows are called, for the sentences that name one.
        self.names: tuple[str, ...] = ()
        self.identity_settings = IdentitySettings()
        self.person_needs = PersonNeeds()
        self.identity = Identity(
            self.people,
            self.companions,
            lambda: self.identity_settings,
            self._spawn,
            tracer=self.tracing.tracer,
        )
        self.reach = TranscriptReach(
            self.identity.ledger, lambda: self.ha.connected and self.pipelines.readable
        )
        self.captures = Captures(
            self.db, self.secrets, self._spawn, self.identity.satellite_enrolling
        )
        self.feedback = Feedback(self.db, self.secrets)
        self.ha = HomeAssistantClient(None)
        self.rooms = Rooms(self.ha)
        self.rooms.on_areas_changed = self._load_sentences
        self.rooms.on_places_read = self._places_read
        self.satellite_states = DomainStates(self.ha, SATELLITES)
        self.listening = Listening(
            satellites=lambda: self.rooms.satellites,
            displays=self.displays.clients,
            playing=lambda device: self.beside.playing(device),  # noqa: PLW0108 - assigned below
        )
        self.beside = Beside(self.ha, self.rooms, self.listening.ends_itself)
        self.satellite_states.followers.follow(self._satellite_changed)
        #: The weather, and the sun and moon entities, the world's bridges read; and the
        #: calendars and sun entities, for the panel to offer (the Sun integration's entity is
        #: not in the entity registry list Seneschal reads).
        self.weather_states, self.sky_states, self.calendar_states, self.sun_states = (
            DomainStates(
                self.ha,
                WEATHER,
                lambda: bool(self.world.world and self.world.world.weather_entities()),
            ),
            EntityStates(self.ha, self._sky_entities),
            DomainStates(self.ha, CALENDARS),
            DomainStates(self.ha, SUN),
        )
        self.holidays = HolidayCalendar(
            self.ha,
            lambda: self.world.world.calendar_file.holidays if self.world.world else None,
            self._today,
        )
        self.activity = Answering()
        self.ha_setup = HaSetup(self.settings, lambda: self.core_settings.ha_url)
        self.pipelines = PipelineCheck(
            self.ha,
            lambda: [e.character for e in self.endpoints],
            former=self.ha_setup.former,
        )
        self.satellites = Satellites(self.ha, self.rooms, self.pipelines, self.listening)
        self.quiet = QuietTimes()
        places = RoomPlaces(
            self.rooms, self.satellite_states, self._quiet_until, timers_on=self._timers_on
        )
        self.modules = ModuleHost(
            self.settings,
            self.ha,
            places,
            self.displays,
            self.activity,
            feedback=self.feedback,
            announcements=SatelliteAnnouncements(
                self.ha,
                places,
                self.satellites,
                self.activity,
                words=self._words_at,
                saying=self._saying_at,
                heard=lambda c, text: self.identity.ledger.take(c, text, 0),
                said=self._said_at,
            ),
            requests=Unasked(self),
            delegate=self._delegated,
            refusal=self._refused,
            people=self._known_people,
        )
        self.displays.on_change.append(self._displays_changed)
        self.modules.restarted.append(self._module_restarted)
        self.characters = CharacterStore(config.data_dir / "characters")
        self.world = WorldStore(config.data_dir / "world")
        self.conversation = Conversation(
            self.modules,
            self.rooms.room_for,
            lambda: self.known.values(),  # noqa: PLW0108 - `known` is assigned below
            speakers=self.identity,
            needs=lambda: self.person_needs.tools,
            areas=lambda: spoken_names(self.rooms.areas.values()),
            floors=lambda: spoken_names(self.rooms.floors.values()),
            world=self._world_state,
            tracer=self.tracing.tracer,
            pictures=self.pictures,
            capture=self.captures.note,
            remember=self.feedback.remember,
            meaning=lambda text: self.phrases.meaning(text),  # noqa: PLW0108 - replaced on a change
            listening=self.listening,
            wake_words=self.beside.wake_words,
        )
        self.conversation.activity = self.activity
        self.fallback = FallbackLines(
            config.data_dir / "characters",
            speech=self._speech,
            line=lambda c: self.conversation.line(c, Outcome(key="core.voice.unavailable")),
            packs=self.characters.packs,
        )
        self.endpoints: list[CharacterEndpoint] = []
        self.known: dict[str, Character] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._http: web.AppRunner | None = None
        self.endpoint_problems: dict[str, str] = {}
        self.announcer: Announcer | None = None
        self.certificate: tls.Certificate | None = None
        self.notices: list[str] = []
        #: The recognizer that last compiled sentences, and the sentences and tools it compiled.
        self._compiled: tuple[object, str] = (None, "")
        #: Set when the administrator asks for a restart, such as to finish a restore.
        self.restart = asyncio.Event()

    async def start(self) -> None:
        self.config.data_dir.mkdir(parents=True, exist_ok=True)
        self._restore_pending()
        await self.db.open()
        await self.secrets.unlock(self.config.key_file)
        await self._seed()
        await self._read_settings()
        if self.core_settings.announce:
            self.announcer = Announcer(list(self.core_settings.announce_addresses) or None)
        await self._start_export(self.monitoring_settings.otlp_endpoint)
        self.world.load()
        self.rooms.attach()
        self.satellite_states.attach()
        self.beside.attach()
        self.weather_states.attach()
        self.sky_states.attach()
        self.calendar_states.attach()
        self.sun_states.attach()
        self.holidays.attach()
        self.pipelines.attach()
        self.ha.on_connect(self._learn_home)
        self.ha.on_connect(self._refresh_allowed)
        await self.ha.start()
        await self.ha.configure(await self._ha_config())
        code_file = await self.accounts.prepare_setup()
        if code_file is not None:
            log.warning(
                "no admin account yet: the setup code for the first one is in %s "
                "(in a container: docker exec <container> cat %s)",
                code_file,
                code_file,
            )
        self.modules.discover()
        await self.modules.start_all()
        await self._names_changed()
        allowed = self._allowed()
        await self.ha_setup.load()
        self._load_shared_packs()
        for character in self.characters.load():
            self.known[character.id] = character
            self._load_packs(character)
            await self._start_endpoint(character, allowed)
        self._keep_voices_ready()
        self._spawn(self.fallback.keep_current(lambda: [e.character for e in self.endpoints]))
        self._spawn(self._check_pipelines())
        await self._start_http()
        await self._pair_locally()
        await self.refresh_pairings()
        log.info("Seneschal %s started with %d characters", __version__, len(self.endpoints))

    async def _read_settings(self) -> None:
        self.core_settings = await self.settings.get(CORE_SETTINGS, CoreSettings)
        self.rooms.set_overrides(await self.settings.get(ROOM_SETTINGS, RoomSettings))
        self.listening.settings = await self.settings.get(LISTENING_SETTINGS, ListeningSettings)
        self.quiet = await self.settings.get(QUIET_SETTINGS, QuietTimes)
        self.identity_settings = await self.settings.get(IDENTITY_SETTINGS, IdentitySettings)
        self.person_needs = await self.settings.get(PERSON_NEEDS, PersonNeeds)
        self.world_settings = await self.settings.get(WORLD_SETTINGS, WorldSettings)
        self.phrases = Phrases(await self.settings.get(PHRASE_SETTINGS, PhraseSettings))
        self.apply_retention(await self.settings.get(RETENTION_SETTINGS, RetentionSettings))
        self.captures.settings = await self.settings.get(CAPTURE_SETTINGS, CaptureSettings)
        self.monitoring_settings = await self.settings.get(MONITORING_SETTINGS, MonitoringSettings)
        self.update_settings = await self.settings.get(UPDATE_SETTINGS, UpdateSettings)

    async def stop(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        if self.announcer is not None:
            await self.announcer.close()
        for endpoint in self.endpoints:
            await endpoint.stop()
        await self.companions.close()
        await self.displays.close()
        if self._http is not None:
            await self._http.cleanup()
        await self.modules.stop_all()
        await self.rooms.close()
        await self.pipelines.close()
        await self.ha.stop()
        self.tracing.shutdown()
        self.metrics.shutdown()
        try:
            await self.tracing.flush()
        except Exception:
            log.exception("request traces could not be written")
        await self.db.close()

    def _words_at(
        self, character: Character | None, outcome: Outcome, place: SatellitePlace
    ) -> Line:
        return self.conversation.line_at(character, outcome, place)

    def _saying_at(self, device_id: str, character: Character, line: Line) -> None:
        self.conversation.announcing(device_id, character, line)

    def _quiet_until(self, area_id: str | None, at: Instant) -> Instant | None:
        return self.quiet.until(area_id, at, self.conversation.timezone)

    def _timers_on(self) -> Iterable[str]:
        """The satellites that the administrator chose to hold their rooms' timers."""
        module = self.modules.instance("core.skill.timers")
        settings = module.settings if module is not None else None
        chosen = settings.room_timer_satellite if isinstance(settings, TimersSettings) else {}
        return chosen.values()

    def _said_at(self, device_id: str, outcome: Outcome, text: str) -> None:
        self.conversation.announced(device_id, outcome, text)

    def _spawn(self, work: Coroutine[object, object, None]) -> None:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _learn_home(self) -> None:
        """Instants are said in Home Assistant's time zone (design 6.1); its home's latitude
        gives the hemisphere for the seasons. Read on every connection, since either may be
        changed there."""
        try:
            config = await self.ha.command("get_config")
        except Exception as err:
            log.warning("could not read Home Assistant's time zone: %s", err)
            return
        fields = cast("dict[str, object]", config) if isinstance(config, dict) else {}
        zone = fields.get("time_zone")
        if isinstance(zone, str) and zone:
            self.conversation.timezone = zone
        latitude = fields.get("latitude")
        if isinstance(latitude, int | float) and not isinstance(latitude, bool):
            self.latitude = float(latitude)

    async def _check_pipelines(self) -> None:
        if await self.ha.wait_connected(within_s=30):
            await self.pipelines.check()

    def _module_restarted(self, module_id: str) -> None:
        """Give a module that was restarted, or switched on, what the core gave the old one; it
        may also offer other tools or sentences, or lines for every character, as may one
        switched off."""
        self._load_sentences()
        self._load_shared_packs()
        if module_id == RESPONDER_MODULE:
            for character in self.known.values():
                self._load_packs(character)
        elif module_id == TTS_MODULE:
            self._keep_voices_ready()

    async def _names_changed(self) -> None:
        self.names = tuple(p.name for p in await self.people.all())
        self._load_sentences()

    def _load_sentences(self) -> None:
        recognizer = self.modules.instance(INTENT_MODULE)
        if not isinstance(recognizer, IntentRecognizer):
            return
        sources = {**self.modules.sentences(), **self.sentences.sources()}
        sources["core"] = self._core_lists({loc for s in sources.values() for loc in s})
        tools = {tool: spec for tool, (_mid, spec) in self.modules.tools().items()}
        # Compiling is the costly part: skip it when nothing it reads has changed, such as when
        # a display client declares the same commands again.
        compiled = json.dumps(
            [sources, {t: spec.model_dump(mode="json") for t, spec in tools.items()}],
            sort_keys=True,
        )
        last_by, last = self._compiled
        if recognizer is not last_by or compiled != last:
            recognizer.load_sentences(sources, tools)
            self._compiled = (recognizer, compiled)
        self._load_lists()

    async def world_changed(self) -> None:
        """Follow the weather if a changed world now wants it (on every connection, too), and
        the sun and moon entities it now names, and read the holidays if it names another
        calendar."""
        if not self.weather_states.following:
            self._spawn(self.weather_states.follow())
        if self.ha.connected:
            await self.sky_states.follow()
            await self.holidays.refresh_if_stale()

    def _today(self) -> Date:
        return Instant.now().to_tz(self.conversation.timezone).date()  # pyright: ignore[reportUnknownMemberType]

    def _world_state(self, timezone: str) -> WorldState | None:
        world = self.world.world
        if world is None:
            return None
        return world.state(
            Instant.now(),
            timezone,
            {**self.weather_states.states, **self.sky_states.states},
            self.holidays.days,
            hemisphere=self.world_settings.resolve(self.latitude),
            suns=self._suns(),
        )

    def _sky_entities(self) -> list[str]:
        """The sun and moon entities the world reads: its sun and moon bridges', and the sun
        entity for sunrise and sunset."""
        world = self.world.world
        if world is None:
            return []
        return sorted({world.sun_entity(), *world.entities("sun"), *world.entities("moon")})

    def _suns(self) -> dict[str, Sun]:
        sky = self.sky_states
        found = {e: read_sun(s, sky.attributes.get(e, {})) for e, s in sky.states.items()}
        return {e: sun for e, sun in found.items() if sun is not None}

    def _world_problems(self) -> list[str]:
        """What is wrong with what the world reads from Home Assistant. An entity that is not
        in Home Assistant is no problem; one that is there with no value is."""
        world = self.world.world
        named: set[str] = set(world.weather_entities()) if world else set()
        quiet = sorted(
            e for e, s in self.weather_states.states.items() if e in named and s in NO_VALUE
        )
        quiet += self.sky_states.without_value()
        problems = [self.weather_states.problem, self.sky_states.problem, self.holidays.problem]
        if quiet:
            problems.append(f"no value from {', '.join(quiet)}")
        return [p for p in problems if p]

    def _load_lists(self) -> None:
        """The lists modules fill at run time, such as what a display shows (design 12)."""
        recognizer = self.modules.instance(INTENT_MODULE)
        if isinstance(recognizer, SlotLists):
            recognizer.set_slot_lists(self.modules.runtime_lists())

    def _displays_changed(self, change: str) -> None:
        """A display client's commands change the tools and sentences; its lists change only
        the lists, so no sentences are recompiled. A client that connects, goes or changes its
        commands is remembered for the panel."""
        if change == "commands":
            self._load_sentences()
        elif change == "lists":
            self._load_lists()
        if change in {"commands", "connection"}:
            for display in self.displays.clients():
                self._spawn(self._remember_display(display))
        if change == "connection":
            self._spawn(self.beside.follow())

    async def _delegated(self, text: str, context: RequestContext) -> Outcome:
        return await self.conversation.delegate(text, context)

    def _refused(self, context: RequestContext) -> Outcome | None:
        return self.conversation.refusal(context)

    async def _known_people(self) -> list[KnownPerson]:
        return [KnownPerson(id=person.id, name=person.name) for person in await self.people.all()]

    def _places_read(self) -> None:
        self._spawn(self.displays.tell_places())
        self._spawn(self.beside.follow())

    def _satellite_changed(self, change: SatelliteState) -> None:
        for device_id, satellite in self.rooms.satellites.items():
            if satellite.entity_id == change.entity_id:
                self.listening.satellite(device_id, change.state)

    def _display_place(self, pairing: DisplayPairing) -> surface.Place:
        """Where a display client is, with Home Assistant's names; what Home Assistant does not
        know, or has not said yet, is named by its ID."""

        def named(id_: str, name: str | None) -> surface.Named:
            return surface.Named(id=id_, name=name or id_)

        areas = self.rooms.areas
        device, area_id = pairing.satellite_device_id, pairing.area_id
        if device is None:
            if area_id is None:
                return surface.Place()
            area = areas.get(area_id)
            return surface.Place(area=named(area_id, area.name if area else None))
        satellite = self.rooms.satellites.get(device)
        room = self.rooms.room_for(device, satellite.entity_id if satellite else None)
        return surface.Place(
            satellite=named(device, self.rooms.device_names.get(device)),
            area=named(room.id, room.name) if room else None,
        )

    async def place_display(self, pairing_id: int, place: DisplayPlace, actor: str) -> None:
        """Say where a display client is; raises DisplayError("not_found")."""
        pairing = await self.display_pairings.place(pairing_id, place)
        detail: dict[str, object] = {"pairing": pairing_id, **place.model_dump()}
        await self.audit.record(actor, "display.place", detail)
        await self.displays.move(pairing)

    async def rename_display(self, pairing_id: int, name: str, actor: str) -> None:
        """Change what people call a display client; raises DisplayError."""
        pairing = await self.display_pairings.rename(pairing_id, name)
        await self.audit.record(actor, "display.rename", {"pairing": pairing_id, "name": name})
        self.displays.rename(pairing)

    async def _remember_display(self, display: Display) -> None:
        """Note what a client says of itself, for the panel while it is offline."""
        declared = bool(display.commands) or "commands.update" in display.seqs
        await self.display_pairings.remember(
            display.pairing.id, display.hello, display.commands.values() if declared else None
        )

    async def display_voice(self) -> tuple[DisplaySettings, PresenceSettings]:
        """The display clients' voice settings, by instance name: commands voice may not use,
        speaking offsets, and who is not told what was heard and said."""
        return (
            await self.settings.get(settings_key(DISPLAY_MODULE), DisplaySettings),
            await self.settings.get(settings_key(PRESENCE_MODULE), PresenceSettings),
        )

    async def display_reminders(self) -> RemindersSettings:
        """Which display clients are not sent alarms and reminders, and which only show them."""
        return await self.settings.get(settings_key(REMINDERS_MODULE), RemindersSettings)

    async def _display_people(self, instance: str | None) -> surface.People:
        """The people Seneschal knows, for a display that may be told who asked, so that its own
        settings can say which of its people each one is."""
        commands, _presence = await self.display_voice()
        if instance not in commands.tell_who:
            raise NotAllowed("the administrator has not let this display be told who asked")
        people = sorted((await self.identity.names()).items(), key=lambda p: p[1].casefold())
        return surface.People(people=tuple(surface.Named(id=i, name=n) for i, n in people))

    async def set_display_voice(
        self,
        instance: str,
        disabled: Iterable[str],
        offset_ms: int,
        actor: str,
        *,
        tell_who: bool = False,
        captions: bool = True,
        reminders: bool = True,
        change_reminders: bool = True,
    ) -> None:
        """A client's voice settings; those that are as by default are removed rather than kept.
        Raises KeyError when a module is not installed."""
        commands, presence = await self.display_voice()
        off = dict(commands.disabled_commands)
        off[instance] = tuple(sorted(set(disabled)))
        if not off[instance]:
            del off[instance]

        def having(instances: tuple[str, ...], on: bool) -> tuple[str, ...]:
            return tuple(sorted({*instances, instance} if on else {*instances} - {instance}))

        offsets = dict(presence.speaking_offset_ms)
        offsets[instance] = offset_ms
        if not offsets[instance]:
            del offsets[instance]
        told = having(commands.tell_who, tell_who)
        changed = commands.model_copy(update={"disabled_commands": off, "tell_who": told})
        if changed != commands:
            await self.modules.configure(DISPLAY_MODULE, changed, actor)
        silent = having(presence.captions_off, not captions)
        shown = presence.model_copy(update={"speaking_offset_ms": offsets, "captions_off": silent})
        if shown != presence:
            await self.modules.configure(PRESENCE_MODULE, shown, actor)
        kept = await self.display_reminders()
        without = kept.model_copy(
            update={
                "not_shown_on": having(kept.not_shown_on, not reminders),
                "not_changed_on": having(kept.not_changed_on, not change_reminders),
            }
        )
        if without != kept and REMINDERS_MODULE in self.modules.modules:
            await self.modules.configure(REMINDERS_MODULE, without, actor)

    async def forget_display(self, pairing_id: int, actor: str) -> Remembered | None:
        """Forget a pairing's offline client, and its voice settings unless another pairing's
        client has the same instance name."""
        found = await self.display_pairings.forget(pairing_id)
        if found is None:
            return None
        instance = found.hello.key
        others = {r.hello.key for r in (await self.display_pairings.remembered()).values()}
        others |= {d.hello.key for d in self.displays.clients() if d.pairing.id != pairing_id}
        if instance not in others:
            installed = {DISPLAY_MODULE, PRESENCE_MODULE} <= self.modules.modules.keys()
            if installed:
                await self.set_display_voice(instance, (), 0, actor)
        await self.audit.record(
            actor, "display.forget", {"pairing": pairing_id, "instance": instance}
        )
        return found

    async def forget_old_displays(self) -> None:
        """Forget clients not connected for longer than the administrator allows."""
        memory = await self.settings.get(DISPLAY_MEMORY, DisplayMemory)
        if memory.forget_after_days is None:
            return
        cutoff = Instant.now().subtract(hours=24 * memory.forget_after_days)
        live = set(self.displays.connected)
        for pairing_id in await self.display_pairings.seen_before(
            cutoff.timestamp(unit="millisecond")
        ):
            if pairing_id not in live:
                await self.forget_display(pairing_id, "retention")

    def _core_lists(self, locales: set[str]) -> dict[str, str]:
        """The lists the core fills: `area` and `floor` from Home Assistant (design 8), each name
        and alias giving the area's or floor's ID, empty until the registries are read; and
        `person`, the names of the people Seneschal knows, each giving the name as it is written."""
        lists = {
            key: {
                "values": [
                    {"in": said, "out": place.id}
                    for place in sorted(places, key=lambda p: p.id)
                    for name in (place.name, *place.aliases)
                    if spoken.get(name.casefold()) == place.id
                    for said in sorted({name, name.casefold()})
                ]
            }
            for key, places in (
                ("area", list[Area | Floor](self.rooms.areas.values())),
                ("floor", list[Area | Floor](self.rooms.floors.values())),
            )
            for spoken in (spoken_names(places),)
        }
        lists["person"] = {
            "values": [
                {"in": said, "out": name}
                for name in self.names
                for said in sorted({name, name.casefold()})
            ]
        }
        return dict.fromkeys(sorted(locales), json.dumps({"lists": lists}))

    # The administrator's sentences.

    @cached_property
    def sentences(self) -> SentenceStore:
        return SentenceStore(self.config.data_dir / "sentences")

    def _sentence_editor(self) -> SentenceEditor:
        module = self.modules.instance(INTENT_MODULE)
        if not isinstance(module, SentenceEditor):
            raise SentencesError("intent_off", f"{INTENT_MODULE} is off, so nothing is matched.")
        return module

    def tool_sentences(self) -> tuple[list[SourceSentences], SentenceState]:
        """Every tool's sentences by source, and how the intent module finds them. What displays
        may be asked is left out while none can do it, but never the administrator's own."""
        state = self._sentence_editor().sentence_state()
        running, own = self.modules.tools(), self.sentences.sources()
        found = by_tool({**self.modules.sentences(), **own})
        return [s for s in found if s.tool in running or s.source in own], state

    async def save_sentences(
        self, tool: str, locale: str, sentences: Sequence[str], actor: str
    ) -> None:
        """Replace the administrator's own sentences for a tool, and match them at once. Those
        for a tool that is not running can only be removed."""
        if sentences:
            editor = self._sentence_editor()
            owner = self.modules.tools().get(tool)
            if owner is None:
                raise SentencesError("not_found", "No running module has this tool.")
            for sentence in sentences:
                problem = editor.sentence_problem(owner[1], locale, sentence)
                if problem is not None:
                    raise SentencesError("invalid_sentence", f"“{sentence}”: {problem}")
        self.sentences.save(tool, locale, sentences)
        self._load_sentences()
        await self.audit.record(actor, "tool.sentences", {"tool": tool, "locale": locale})

    async def try_sentence(
        self, text: str, locale: str, where: RequestContext | None = None
    ) -> TriedSentence:
        """What a request would do, whichever character it is said to, in the room of the request
        `where` it is if any; nothing is run. Home Assistant is asked only when no tool matches."""
        module = self.modules.instance(INTENT_MODULE)
        text = self._to_a_character(text, called)
        context = (
            where.model_copy(update={"text": text, "language": locale})
            if where is not None
            else RequestContext(
                character_id="panel",
                language=locale,
                text=text,
                timezone=self.conversation.timezone,
            )
        )
        people = await self.identity.names()
        claim = (
            module.claim(text, context, people)
            if people and isinstance(module, ClaimRecognizer)
            else None
        )
        person = None
        if claim is not None and claim.person_id is not None:
            person, text = people[claim.person_id], claim.text
        meaning = self.phrases.meaning(text)
        text = text if meaning is None else meaning
        text = several.without_end(text) or text

        def tools_for(text: str) -> tuple[IntentMatch, ...]:
            return self.conversation.matches(context.model_copy(update={"text": text}))

        async def instead(text: str) -> TriedSentence:
            """What it would do as another text."""
            tried = await self.try_sentence(text, locale, where)
            return replace(tried, person=person, meaning=meaning or tried.meaning)

        ending = self._ending(text) if person is None else None
        if self.conversation.is_taken_back(context.model_copy(update={"text": text})):
            ending = "always"
        if ending == "always":
            return TriedSentence(person, meaning, (), (), silent=False, ends=ending)
        matches = tools_for(text)
        if ending is not None:
            # A tool for emergencies takes such a word only while it has something to stop.
            tools = self.modules.tools()
            matches = tuple(
                m for m in matches if not (m.tool_id in tools and tools[m.tool_id][1].always)
            )
        if person is None and self._asks_again(text, matches):
            return TriedSentence(None, meaning, matches, (), silent=False, again=True)
        if each := await self._each([text], context, where):
            return TriedSentence(person, meaning, (), (), False, ending, requests=each)
        plain = None if matches else self.conversation.plainly(text)
        if plain and tools_for(plain):
            return await instead(plain)
        shorter = self._to_a_character(text, without_name)
        home: tuple[Asked, ...] | None = ()
        if not matches and text.strip():
            asked = context.model_copy(update={"text": text})
            if shorter != text and not tools_for(shorter):
                asked = asked.model_copy(update={"nameless": shorter})
            home = await self._at_home([asked])
        last = None if matches else self._last_resort(text, context)
        missed = [a.instead for a in home or () if a.instead and not_followed(a.instead)]
        if last is None and (missed or home is None):
            if shorter != text:
                return await instead(shorter)
            if plain and not any(map(says_why, missed)):
                return await instead(plain)
        return _tried(home, last, person=person, meaning=meaning, matches=matches, ends=ending)

    async def _each(
        self, ways: Iterable[str], context: RequestContext, where: RequestContext | None = None
    ) -> tuple[tuple[str, TriedSentence], ...]:
        """The requests in a sentence with several, to whichever character it is said, with what
        each would do: for the first of these `ways` to put it that is several."""
        for way in ways:
            for said in dict.fromkeys((way, self._to_a_character(way, without_name))):
                asked = context.model_copy(update={"text": said})
                if parts := await self.conversation.taken_apart(asked):
                    locale = context.language
                    return tuple([(p, await self.try_sentence(p, locale, where)) for p in parts])
        return ()

    async def _at_home(
        self, ways: Sequence[RequestContext], stand_ins: Collection[str] = ()
    ) -> tuple[Asked, ...] | None:
        """What comes of a request that no tool here takes, for the first of these `ways` to put
        it that is all for Home Assistant, or else the first; None when that does not say. The
        `stand_ins` are words in them that stand for whatever is said in their place."""
        skill = self.modules.instance(DELEGATE_MODULE)
        if not isinstance(skill, Rehearsing):
            return (Asked(instead=Outcome(key="core.ha.unavailable", severity="error")),)
        said = {way.text for way in ways}
        try:
            tried = [await skill.rehearse(way.text, way, stand_ins) for way in ways]
        except (HomeAssistantError, HomeAssistantUnavailable, TimeoutError):
            return None
        best = next((t for t in tried if all(isinstance(one, str) for one in t)), tried[0])
        asks = [one for one in best if isinstance(one, str)]
        heard = await understand(self.ha, asks, ways[0].language)
        if heard is None:
            return None
        makes = {a: h and h.without(stand_ins) for a, h in zip(asks, heard, strict=True)}
        return tuple(
            Asked("" if one in said else one, makes[one])
            if isinstance(one, str)
            else Asked(instead=one)
            for one in best
        )

    def _to_a_character(self, text: str, without: Callable[[str, str], str]) -> str:
        """The text without the name of whichever character it is said to, if any."""
        said = (without(text, c.name) for c in self.known.values())
        return next((rest for rest in said if rest != text), text)

    def _last_resort(self, text: str, context: RequestContext) -> str | None:
        """The tool tried once Home Assistant has not understood a request."""
        for name in ["", *(c.name for c in self.known.values())]:
            asked = context.model_copy(update={"text": without_name(text, name)})
            if found := self.conversation.matches(asked, last=True):
                return found[0].tool_id
        return None

    def _ending(self, text: str) -> Literal["always", "listening"] | None:
        """Whether a request ends the conversation, to whichever character it is said."""
        names = ["", *(c.name for c in self.known.values())]
        if any(ends(text, name, listening=False) for name in names):
            return "always"
        return "listening" if any(ends(text, name, listening=True) for name in names) else None

    def _asks_again(self, text: str, matches: Sequence[IntentMatch] = ()) -> bool:
        """Whether a request asks for the last reply again, to whichever character it is said.
        "Read that again" is first for a tool that it matches."""
        asked = {asks_again(text, name) for name in ["", *(c.name for c in self.known.values())]}
        return "said" in asked or ("read" in asked and not matches)

    # The administrator's phrases.

    def languages(self) -> list[str]:
        """The languages the characters speak, without their regions, the first one's first."""
        spoken = (c.language.replace("_", "-").split("-")[0] for c in self.known.values())
        return list(dict.fromkeys(spoken)) or ["en"]

    async def check_meaning(self, means: str) -> TriedSentence:
        """What a phrase's meaning would do, in the first character's language; nothing is run.
        A placeholder is tried as a word and as a number, since either may be what fits, and is
        itself no unknown name."""
        ending = self._ending(means)
        if ending == "always":
            return TriedSentence(None, None, (), (), silent=False, ends=ending)
        language = self.languages()[0]
        names = placeholders(means)
        ways = [fill(means, {})]
        if names:
            ways.append(fill(means, dict.fromkeys(names, "10")))
        context = RequestContext(
            character_id="panel", language=language, text="", timezone=self.conversation.timezone
        )
        if each := await self._each(ways, context):
            return TriedSentence(None, None, (), (), False, ending, requests=each)
        for way in ways:
            if matches := self.conversation.matches(context.model_copy(update={"text": way})):
                again = self._asks_again(means, matches)
                return TriedSentence(
                    None, None, matches, (), silent=False, ends=ending, again=again
                )
        if self._asks_again(means):
            return TriedSentence(None, None, (), (), silent=False, again=True)
        last = self._last_resort(ways[0], context)
        filled = {*(name.casefold() for name in names), "10"} if names else set[str]()
        home = await self._at_home(
            [context.model_copy(update={"text": way}) for way in ways], filled
        )
        return _tried(home, last, ends=ending)

    async def save_phrases(self, settings: PhraseSettings, actor: str) -> None:
        """Replace the phrases; the next request is matched with them."""
        await self.settings.set(PHRASE_SETTINGS, settings, actor)
        self.phrases = Phrases(settings)

    def _load_packs(self, character: Character) -> None:
        responder = self.modules.instance(RESPONDER_MODULE)
        if isinstance(responder, Responder):
            responder.load_packs(character.id, self.characters.packs(character.id))

    def _load_shared_packs(self) -> None:
        """The lines skills give for every character, such as an administrator's small talk."""
        responder = self.modules.instance(RESPONDER_MODULE)
        if isinstance(responder, SharedPacks):
            responder.load_shared_packs(self.modules.shared_packs())

    async def _seed(self) -> None:
        """Fill an empty database from the environment, once (ADR-023 8)."""
        seed = self.config.seed
        keys = set(await self.settings.keys())
        if CORE_SETTINGS in keys:
            unused = seed.variables()
            if unused:
                note = (
                    f"{', '.join(unused)} set in the environment but no longer used: the "
                    "settings are in the database; change them in the panel."
                )
                self.notices.append(note)
                log.warning("%s", note)
            return
        defaults = CoreSettings()
        await self.settings.set(
            CORE_SETTINGS,
            CoreSettings(
                ha_url=seed.ha_url or defaults.ha_url,
                allowed_hosts=seed.allowed_hosts or defaults.allowed_hosts,
                announce=defaults.announce if seed.announce is None else seed.announce,
                announce_addresses=seed.announce_addresses or defaults.announce_addresses,
            ),
            actor="environment",
        )
        if seed.ha_token and self.secrets.unlocked:
            await self.secrets.set(HA_TOKEN_SECRET, seed.ha_token, actor="environment")
        for module_id, model, servers, variable in (
            (STT_MODULE, WyomingSttSettings, seed.stt_servers, "SENESCHAL_STT_SERVERS"),
            (TTS_MODULE, WyomingTtsSettings, seed.tts_servers, "SENESCHAL_TTS_SERVERS"),
        ):
            if not servers or settings_key(module_id) in keys:
                continue
            try:
                value = model.model_validate({"servers": servers})
            except ValidationError:
                note = (
                    f"{variable} is not used: its servers must be tcp://host:port. Set them on "
                    "the panel's Skills page."
                )
                self.notices.append(note)
                log.warning("%s", note)
                continue
            await self.settings.set(settings_key(module_id), value, actor="environment")

    async def _ha_config(self) -> HomeAssistantConfig | None:
        if not self.core_settings.ha_url or not self.secrets.unlocked:
            return None
        try:
            token = await self.secrets.get(HA_TOKEN_SECRET)
        except SecretsLocked as err:
            log.error("Home Assistant's token cannot be read: %s", err)
            return None
        return HomeAssistantConfig(url=self.core_settings.ha_url, token=token) if token else None

    def _restore_pending(self) -> None:
        """Swap in a restore staged before the last stop, before the database opens."""
        try:
            restored = backup.apply_pending(self.config.data_dir)
        except OSError as err:
            note = f"A staged restore could not be applied: {err.strerror}."
            self.notices.append(note)
            log.error("%s", note)
            return
        if restored is not None:
            made = Instant.from_timestamp(restored.created_ms, unit="millisecond")
            self.notices.append(
                f"The backup made {made.format_iso(unit='minute')} was restored. The data it "
                "replaced is kept and can be brought back from the Backup page."
            )

    async def make_backup(self, passphrase: str, *, voice: bool = False) -> bytes:
        """A backup archive (ADR-017 point 7); raises BackupError or SecretsLocked."""
        backup.check_passphrase(passphrase)
        data_key = self.secrets.data_key()
        with tempfile.TemporaryDirectory(dir=self.config.data_dir, prefix=".backup-") as tmp:
            snapshot = Path(tmp) / backup.DATABASE
            await self.db.copy_to(snapshot)
            return await asyncio.to_thread(
                backup.make_backup,
                snapshot,
                self.config.data_dir,
                data_key,
                passphrase,
                created_ms=Instant.now().timestamp(unit="millisecond"),
                core_version=__version__,
                voice=voice,
            )

    async def stage_restore(self, raw: bytes, passphrase: str) -> backup.BackupManifest:
        """Validate a backup and stage it for the next start; raises BackupError."""
        backup.check_passphrase(passphrase)
        try:
            wrapping = await asyncio.to_thread(read_wrapping_key, self.config.key_file)
        except KeyUnavailable as err:
            raise backup.BackupError(f"This install's key cannot be read: {err}.") from err
        return await asyncio.to_thread(
            backup.stage_restore,
            raw,
            passphrase,
            self.config.data_dir,
            wrapping,
            self.db.schema_version,
        )

    def settings_sections(self) -> dict[str, Section]:
        """The settings the administrator owns, for export and import (ADR-014 point 3): the
        core's own sections and each loaded module's, keyed as they are stored, each with how to
        put it to use once stored. Setup state and secrets are not here."""

        async def core(value: BaseModel) -> None:
            assert isinstance(value, CoreSettings)
            await self.apply_core_settings(value)

        async def rooms(value: BaseModel) -> None:
            assert isinstance(value, RoomSettings)
            self.rooms.set_overrides(value)

        async def listening(value: BaseModel) -> None:
            assert isinstance(value, ListeningSettings)
            self.listening.settings = value

        async def quiet(value: BaseModel) -> None:
            assert isinstance(value, QuietTimes)
            self.quiet = value

        async def identity(value: BaseModel) -> None:
            assert isinstance(value, IdentitySettings)
            self.identity_settings = value

        async def needs(value: BaseModel) -> None:
            assert isinstance(value, PersonNeeds)
            self.person_needs = value

        async def world(value: BaseModel) -> None:
            assert isinstance(value, WorldSettings)
            self.world_settings = value

        async def phrases(value: BaseModel) -> None:
            assert isinstance(value, PhraseSettings)
            self.phrases = Phrases(value)

        async def retention(value: BaseModel) -> None:
            assert isinstance(value, RetentionSettings)
            self.apply_retention(value)

        async def monitoring(value: BaseModel) -> None:
            assert isinstance(value, MonitoringSettings)
            self.monitoring_settings = value

        async def updates(value: BaseModel) -> None:
            assert isinstance(value, UpdateSettings)
            self.update_settings = value

        async def modules(value: BaseModel) -> None:
            assert isinstance(value, ModulesSettings)
            await self.modules.apply_disabled(value)

        # Debug capture is not one: a settings file must never start recording.
        sections = {
            CORE_SETTINGS: Section(CoreSettings, core),
            MONITORING_SETTINGS: Section(MonitoringSettings, monitoring),
            ROOM_SETTINGS: Section(RoomSettings, rooms),
            LISTENING_SETTINGS: Section(ListeningSettings, listening),
            QUIET_SETTINGS: Section(QuietTimes, quiet),
            IDENTITY_SETTINGS: Section(IdentitySettings, identity),
            PERSON_NEEDS: Section(PersonNeeds, needs),
            WORLD_SETTINGS: Section(WorldSettings, world),
            PHRASE_SETTINGS: Section(PhraseSettings, phrases),
            RETENTION_SETTINGS: Section(RetentionSettings, retention),
            UPDATE_SETTINGS: Section(UpdateSettings, updates),
            MODULES_SETTINGS: Section(ModulesSettings, modules),
        }
        for module_id, loaded in self.modules.modules.items():
            if loaded.cls is None or loaded.cls.settings_model is NoSettings:
                continue

            async def restart(_value: BaseModel, module_id: str = module_id) -> None:
                await self.modules.restart(module_id)
                module = self.modules.modules[module_id]
                if module.instance is None and module.problem:
                    raise RuntimeError(module.problem)

            sections[settings_key(module_id)] = Section(loaded.cls.settings_model, restart)
        return sections

    async def current_settings(self, sections: dict[str, Section]) -> dict[str, BaseModel]:
        return {key: await self.settings.get(key, s.model) for key, s in sections.items()}

    async def apply_core_settings(self, settings: CoreSettings) -> None:
        """Put changed core settings to use without a restart."""
        self.core_settings = settings
        await self.ha.configure(await self._ha_config())
        allowed = self._allowed()
        for endpoint in self.endpoints:
            endpoint.set_allowed(allowed)
        if self.announcer is not None:
            await self.announcer.close()
            self.announcer = None
        if settings.announce:
            self.announcer = Announcer(list(settings.announce_addresses) or None)
            for endpoint in self.endpoints:
                await self.announcer.announce(endpoint.character, endpoint.port)

    def _allowed(self) -> tuple[Network, ...]:
        return parse_networks((*self.core_settings.allowed_hosts, *self._ha_addresses()))

    async def _refresh_allowed(self) -> None:
        """Look Home Assistant's addresses up again on every connection: its name may not have
        resolved when the core started, or may give another address since."""
        allowed = await asyncio.to_thread(self._allowed)
        for endpoint in self.endpoints:
            endpoint.set_allowed(allowed)

    def _ha_addresses(self) -> list[str]:
        """Home Assistant's own addresses are always allowed to reach the endpoints. While its
        name cannot be looked up, those last found are."""
        host = urlparse(self.core_settings.ha_url).hostname
        if not host:
            return []
        try:
            infos = socket.getaddrinfo(host, None)
        except OSError:
            log.warning("could not resolve Home Assistant's host for the endpoint allow-list")
            known, addresses = self._ha_found
            return list(addresses) if known == host else []
        found = sorted({str(info[4][0]) for info in infos})
        self._ha_found = (host, tuple(found))
        return found

    async def _start_endpoint(self, character: Character, allowed: tuple[Network, ...]) -> None:
        endpoint = CharacterEndpoint(
            character,
            allowed=allowed,
            stt=self._stt,
            conversation=self.conversation.handle,
            speech=self._speech,
            fallback=self.fallback.audio,
            listen=lambda c, fmt: self.identity.listen(c.id, fmt),
            record=self.captures.record,
            tracer=self.tracing.tracer,
        )
        try:
            await endpoint.start()
        except OSError as err:
            self.endpoint_problems[character.id] = f"port {character.port}: {err.strerror}"
            log.error("character %s cannot listen on port %d", character.id, character.port)
            return
        self.endpoints.append(endpoint)
        log.info("character %s listening on port %d", character.id, endpoint.port)
        if self.announcer is not None:
            await self.announcer.announce(character, endpoint.port)

    # Characters, changed from the panel while the core runs.

    def endpoint(self, character_id: str) -> CharacterEndpoint | None:
        return next((e for e in self.endpoints if e.character.id == character_id), None)

    def _get(self, character_id: str) -> Character:
        character = self.known.get(character_id)
        if character is None:
            raise CharacterError("not_found", "No such character.")
        return character

    def character(self, character_id: str) -> Character:
        """The character with this ID; raises CharacterError("not_found")."""
        return self._get(character_id)

    def characters_portrait(self, character_id: str, name: str | None = None) -> bytes | None:
        """A character's portrait, or its picture of a state or a mood, for display clients; None
        for no such character or picture."""
        if character_id not in self.known:
            return None
        return self.characters.portrait(character_id, name)

    def pictures(self, character_id: str) -> Pictures:
        """Where display clients fetch a character's pictures, tagged so that a path changes when
        its picture does."""
        tag = self.characters.portrait_tag(character_id)
        if tag is None:
            return Pictures()
        tags = {
            name: self.characters.portrait_tag(character_id, name)
            for name in self.characters.portrait_names(character_id)
        }
        return Pictures(
            f"{surface.PORTRAIT_PATH.format(id=character_id)}?v={tag}",
            {
                name: f"{surface.PORTRAITS_PATH.format(id=character_id, name=name)}?v={tag}"
                for name, tag in tags.items()
                if tag is not None
            },
        )

    async def set_portrait(
        self, character_id: str, data: bytes | None, actor: str, name: str | None = None
    ) -> None:
        """Replace the character's portrait, or its picture of a state or a mood, or remove it
        with None; `data` is checked."""
        self._get(character_id)
        if name is not None and data is not None:
            names = self.characters.portrait_names(character_id)
            if self.characters.portrait(character_id) is None:
                raise CharacterError(
                    "portrait_needed", "Give the character a portrait before its other pictures."
                )
            if name not in names and len(names) >= PORTRAITS_MAX:
                raise CharacterError(
                    "too_many_portraits",
                    f"A character has at most {PORTRAITS_MAX} pictures of states and moods.",
                )
        await asyncio.to_thread(self.characters.save_portrait, character_id, data, name)
        action = "character.portrait" if data is not None else "character.portrait_remove"
        self._shown_changed(character_id)
        detail: dict[str, object] = {"character": character_id}
        if name is not None:
            detail["name"] = name
        await self.audit.record(actor, action, detail)

    def _shown_changed(self, character_id: str) -> None:
        """Tell the displays showing a character what it looks like now."""
        self.activity.changed(self._get(character_id), self.pictures(character_id))

    def _check_name(self, name: str, but: str | None = None) -> None:
        """Home Assistant tells characters apart by name, so no two may share one."""
        if any(c.name.casefold() == name.casefold() for c in self.known.values() if c.id != but):
            raise CharacterError("name_taken", f"There is already a character called {name}.")

    async def add_character(
        self, draft: CharacterDraft, actor: str, preferred_id: str | None = None
    ) -> Character:
        """Add a character with an ID from its name, or `preferred_id` when that is free."""
        self._check_name(draft.name)
        taken = {*self.known, *self.characters.ids(), *self.ha_setup.state.deleted}
        ports = {
            *(c.port for c in self.known.values()),
            *self.ha_setup.reserved_ports(),
            self.config.http_port,
        }
        character = Character(
            id=preferred_id
            if preferred_id and preferred_id not in taken
            else new_id(draft.name, taken),
            port=free_port(ports),
            **draft.model_dump(),
        )
        # Known at once, so that another added meanwhile takes another ID, port and name.
        self.known[character.id] = character
        try:
            await asyncio.to_thread(self.characters.save, character)
        except BaseException:
            del self.known[character.id]
            raise
        self._load_packs(character)
        await self._start_endpoint(character, self._allowed())
        await self.audit.record(actor, "character.create", {"character": character.id})
        self._keep_voices_ready()
        return character

    async def update_character(
        self, character_id: str, draft: CharacterDraft, actor: str
    ) -> Character:
        old = self._get(character_id)
        new = Character.model_validate({**old.model_dump(), **draft.model_dump()})
        if new == old:
            return old
        if new.name != old.name:
            self._check_name(new.name, but=character_id)
        await asyncio.to_thread(self.characters.save, new)
        self.known[new.id] = new
        endpoint = self.endpoint(new.id)
        if endpoint is not None:
            endpoint.character = new
        self._shown_changed(new.id)
        if old.name != new.name:
            await self.ha_setup.renamed(old, new, actor)
            if self.announcer is not None and endpoint is not None:
                await self.announcer.withdraw(new.id)
                await self.announcer.announce(new, endpoint.port)
        if old.voice != new.voice:
            await self._clear_tts_cache()
        self._keep_voices_ready()
        changed = sorted(k for k in draft.model_dump() if getattr(old, k) != getattr(new, k))
        await self.audit.record(
            actor, "character.update", {"character": new.id, "changed": changed}
        )
        return new

    async def delete_character(self, character_id: str, actor: str) -> None:
        character = self._get(character_id)
        if len(self.known) == 1:
            raise CharacterError("last_character", "Seneschal needs at least one character.")
        endpoint = self.endpoint(character_id)
        if endpoint is not None:
            await endpoint.stop()
            self.endpoints.remove(endpoint)
        if self.announcer is not None:
            await self.announcer.withdraw(character_id)
        self.endpoint_problems.pop(character_id, None)
        await self.ha_setup.deleted(character, actor)
        await asyncio.to_thread(self.characters.delete, character_id)
        del self.known[character_id]
        self.activity.removed(character_id)
        self._keep_voices_ready()
        await self.audit.record(actor, "character.delete", {"character": character_id})

    # Character archives (design 5.1).

    async def export_character(self, character_id: str, actor: str) -> bytes:
        character = self._get(character_id)
        portrait, portraits = await asyncio.to_thread(self.characters.portraits, character_id)
        packs = self.characters.packs(character_id)
        data = await asyncio.to_thread(write_archive, character, packs, portrait, portraits)
        await self.audit.record(actor, "character.export", {"character": character_id})
        return data

    async def inspect_archive(self, data: bytes) -> ArchiveSummary:
        archive = await asyncio.to_thread(read_archive, data)
        return ArchiveSummary(
            character=archive.character,
            packs=sorted(archive.packs),
            portrait=archive.portrait is not None,
            portraits=sorted(archive.portraits),
            problems=self._archive_problems(archive),
            voice_offered=await self._voice_offered(archive.character.voice.name),
            clash=(c.name if (c := self.known.get(archive.character.id)) else None),
            copy_name=copy_name(archive.character.name, (c.name for c in self.known.values())),
        )

    def _archive_problems(self, archive: Archive) -> list[str]:
        if not archive.packs:
            return []
        try:
            return [
                f"packs/{locale}.json: {p}"
                for locale, text in sorted(archive.packs.items())
                for p in self.pack_problems(text)
            ]
        except CharacterError as err:  # no responder to check them
            return [str(err)]

    async def _voice_offered(self, voice: str) -> bool | None:
        try:
            options = await self.voice_options()
        except Exception:
            log.exception("listing voices for an archive failed")
            return None
        return None if options is None else any(o.name == voice for o in options)

    async def import_character(
        self, data: bytes, mode: Literal["new", "replace"], actor: str
    ) -> Character:
        """Add the archive's character as a new one, or replace the character with its ID,
        keeping that one's port so Home Assistant's setup stays valid."""
        archive = await asyncio.to_thread(read_archive, data)
        problems = self._archive_problems(archive)
        if problems:
            raise CharacterError("invalid_archive", "\n".join(problems))
        archived = archive.character
        draft = CharacterDraft.model_validate(archived.model_dump(exclude={"id"}))
        if mode == "replace":
            if archived.id not in self.known:
                raise CharacterError("not_found", "There is no character to replace.")
            character = await self.update_character(archived.id, draft, actor)
            old = set(self.characters.packs(character.id))
            for locale in old - archive.packs.keys():
                await asyncio.to_thread(self.characters.delete_pack, character.id, locale)
        else:
            name = copy_name(draft.name, (c.name for c in self.known.values()))
            character = await self.add_character(draft.model_copy(update={"name": name}), actor)
        for locale, text in archive.packs.items():
            body = text if text.endswith("\n") else f"{text}\n"
            await asyncio.to_thread(self.characters.save_pack, character.id, locale, body)
        await asyncio.to_thread(
            self.characters.save_portraits, character.id, archive.portrait, archive.portraits
        )
        self._shown_changed(character.id)
        self._load_packs(character)
        await self.audit.record(
            actor,
            "character.import",
            {"character": character.id, "mode": mode, "packs": sorted(archive.packs)},
        )
        return character

    def shipped_missing(self) -> list[Shipped]:
        """The shipped characters not in use: none of the characters has their ID."""
        return [s for cid, s in shipped_cast().items() if cid not in self.known]

    async def add_shipped(self, character_id: str, actor: str) -> Character:
        """Add one of the shipped characters, with its packs and pictures."""
        shipped = shipped_cast().get(character_id)
        if shipped is None:
            raise CharacterError("not_found", "Seneschal ships no such character.")
        if character_id in self.known:
            raise CharacterError("exists", f"{shipped.character.name} is already here.")
        draft = CharacterDraft.model_validate(shipped.character.model_dump(exclude={"id"}))
        name = copy_name(draft.name, (c.name for c in self.known.values()))
        character = await self.add_character(
            draft.model_copy(update={"name": name}), actor, preferred_id=character_id
        )
        await asyncio.to_thread(self.characters.install_shipped_files, character.id, shipped)
        self._load_packs(character)
        await self.audit.record(actor, "character.add_shipped", {"character": character.id})
        return character

    async def voice_options(self) -> list[VoiceOption] | None:
        """The voices the text-to-speech servers offer; None if the module cannot list them."""
        module = self.modules.instance(TTS_MODULE)
        if isinstance(module, VoiceCatalogue):
            return await module.voice_options()
        return None

    def _keep_voices_ready(self) -> None:
        """Have the speech module keep every character's voice ready on its servers, saying the
        character's name to ready it."""
        module = self.modules.instance(TTS_MODULE)
        if isinstance(module, VoiceKeeper):
            module.keep_ready(
                [
                    ReadyVoice(voice=c.voice, language=c.language, text=c.name)
                    for c in self.known.values()
                ]
            )

    async def check_voice(self, character_id: str) -> list[VoiceCheck]:
        """Ask every speech server that lists the character's voice to speak its name, so a
        server that fetches or loads voices on first use is ready before a reply needs it."""
        character = self._get(character_id)
        module = self.modules.instance(TTS_MODULE)
        if not isinstance(module, VoiceChecker):
            raise CharacterError(
                "speech_unavailable", "The text-to-speech module cannot check voices."
            )
        return await module.check_voice(
            character.name, character.voice, character.language, PREVIEW_FIRST_AUDIO_S
        )

    # Response packs (design 6.2).

    def outcome_catalogue(self) -> list[CatalogueEntry]:
        manifests = [m.manifest for m in self.modules.modules.values() if m.manifest is not None]
        return catalogue(manifests, self.modules.runtime_outcomes())

    def packs(self, character_id: str) -> dict[str, str]:
        self._get(character_id)
        return self.characters.packs(character_id)

    def cues(self, character_id: str) -> Counter[str]:
        """How many of the lines a character may say have each cue: its own, and those written
        for every character."""
        own = self.packs(character_id).values()
        return cues([*own, *self.modules.shared_packs().values()])

    def _pack_editor(self) -> PackEditor:
        module = self.modules.instance(RESPONDER_MODULE)
        if not isinstance(module, PackEditor):
            raise CharacterError("packs_unavailable", "The template responder is not running.")
        return module

    def pack_problems(self, text: str) -> list[str]:
        return self._pack_editor().check_pack(text)

    @staticmethod
    def _locale(locale: str) -> str:
        if not LOCALE_PATTERN.fullmatch(locale):
            raise CharacterError(
                "invalid_locale", "A locale is a language code such as en or en-GB."
            )
        return locale

    async def save_pack(self, character_id: str, locale: str, text: str, actor: str) -> None:
        """Save a pack that loads cleanly, and load it at once."""
        character = self._get(character_id)
        self._locale(locale)
        problems = self.pack_problems(text)
        if problems:
            raise CharacterError("invalid_pack", "\n".join(problems))
        text = text if text.endswith("\n") else text + "\n"
        await asyncio.to_thread(self.characters.save_pack, character_id, locale, text)
        self._load_packs(character)
        await self.audit.record(
            actor, "character.pack.save", {"character": character_id, "locale": locale}
        )

    async def delete_pack(self, character_id: str, locale: str, actor: str) -> None:
        character = self._get(character_id)
        self._locale(locale)
        existing = self.characters.packs(character_id)
        if locale not in existing:
            raise CharacterError("not_found", "No such pack.")
        await asyncio.to_thread(self.characters.delete_pack, character_id, locale)
        self._load_packs(character)
        await self.audit.record(
            actor, "character.pack.delete", {"character": character_id, "locale": locale}
        )

    def preview_pack(
        self,
        character_id: str,
        locale: str,
        key: str,
        text: str,
        *,
        optional: bool = True,
        facts: Mapping[str, Fact | None] | None = None,
    ) -> tuple[dict[str, Fact], list[LinePreview], list[Reference]]:
        """Each line written for `key` in a draft pack, with the sample facts it was given and
        every name a line or condition can use with them. `facts` replaces samples the
        administrator changed; None leaves a fact out."""
        self._get(character_id)
        self._locale(locale)
        editor = self._pack_editor()
        entry = {e.key: e for e in self.outcome_catalogue()}.get(key)
        timezone = self.conversation.timezone
        sample = sample_facts(entry, Instant.now(), timezone, optional=optional)
        for name, fact in (facts or {}).items():
            if fact is None:
                sample.pop(name, None)
            else:
                sample[name] = fact
        context = self._sample_context(character_id, locale)
        outcome = Outcome(key="core.pack.preview", facts=sample)
        lines = editor.preview_lines(text, key, outcome, context)
        return sample, lines, editor.references(outcome, context)

    def _sample_context(self, character_id: str, language: str) -> RequestContext:
        """A request as the pack editor imagines it: in the sample room, from no device."""
        return RequestContext(
            character_id=character_id,
            language=language,
            text="",
            area_id=SAMPLE_ROOM.area_id,
            timezone=self.conversation.timezone,
        )

    async def sample_outcome(
        self, character_id: str, locale: str, tool_id: str, arguments: Mapping[str, str]
    ) -> Outcome:
        """The real outcome of a read-only tool, for the pack editor to show and preview with.
        Only a tool its manifest marks read-only runs: one that only reads changes nothing."""
        self._get(character_id)
        self._locale(locale)
        for module_id, loaded in self.modules.modules.items():
            manifest = loaded.manifest
            tool = next((t for t in manifest.tools if t.id == tool_id), None) if manifest else None
            if tool is None:
                continue
            if not tool.read_only:
                raise CharacterError("not_read_only", "That tool changes things, so it is not run.")
            skill = self.modules.instance(module_id)
            if not isinstance(skill, Skill):
                break
            given = {k: v for k, v in arguments.items() if k in tool.arguments and v.strip()}
            context = self._sample_context(character_id, locale)
            try:
                async with asyncio.timeout(SAMPLE_TIMEOUT_S):
                    return await skill.run(tool_id, given, context)
            except TimeoutError as err:
                raise CharacterError(
                    "sample_failed", f"{module_id} did not answer in time."
                ) from err
        raise CharacterError("not_found", "No running module offers that tool.")

    async def preview(self, text: str, voice: Voice, language: str) -> bytes:
        """`text` spoken in `voice`, as a WAV file, for the panel to play."""
        audio, fmt = await self._spoken(text, voice, language)
        out = io.BytesIO()
        with wave.open(out, "wb") as writer:
            writer.setnchannels(fmt.channels)
            writer.setsampwidth(fmt.width)
            writer.setframerate(fmt.rate)
            writer.writeframes(audio)
        return out.getvalue()

    async def _spoken(self, text: str, voice: Voice, language: str) -> tuple[bytes, AudioFormat]:
        module = self.modules.instance(TTS_MODULE)
        if not isinstance(module, TtsProvider):
            raise CharacterError("speech_unavailable", "No text-to-speech module is running.")
        audio = bytearray()
        fmt: AudioFormat | None = None
        try:
            async for chunk in module.synthesize(
                text, voice, language, first_audio_timeout_s=PREVIEW_FIRST_AUDIO_S
            ):
                fmt = fmt or chunk.fmt
                audio += chunk.audio
        except (SpeechUnavailable, ConnectionError) as err:
            raise CharacterError(
                "speech_unavailable",
                f"No server could speak it: {err}",
            ) from err
        if fmt is None:
            raise CharacterError("speech_unavailable", "The server sent no audio.")
        return bytes(audio), fmt

    async def test_speech_to_text(self, uri: str) -> speech.TranscriptionTest:
        """Have a speech-to-text server, saved or not, transcribe a sentence said by the first
        character whose voice can be heard: no recording is shipped, or needed. Raises
        ValueError for a URI that is not a server's."""
        speech.parse_server(uri)
        module = self.modules.instance(STT_MODULE)
        if not isinstance(module, SttTester):
            raise CharacterError("speech_unavailable", "No speech-to-text module is running.")
        silent = CharacterError("speech_unavailable", "There is no character to speak.")
        for character in self.known.values():
            language = character.language
            try:
                audio, fmt = await self._spoken(speech.SAMPLE, character.voice, language)
                sample = await asyncio.to_thread(speech.as_home_assistant_sends, audio, fmt)
            except CharacterError as err:
                silent = err
            except ValueError as err:
                silent = CharacterError("speech_unavailable", f"The voice gives {err}.")
            else:
                return await speech.test_transcription(
                    module, uri, sample, language, PREVIEW_FIRST_AUDIO_S
                )
        raise silent

    async def _clear_tts_cache(self) -> None:
        """Home Assistant caches speech by text and voice name, and a character's voice name
        does not change with its voice: clear the cache so the new voice is heard."""
        try:
            await self.ha.command(
                "call_service", domain="tts", service="clear_cache", service_data={}
            )
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            log.warning("could not clear Home Assistant's speech cache: %s", err)

    def _stt(self) -> SttProvider | None:
        module = self.modules.instance(STT_MODULE)
        return module if isinstance(module, SttProvider) else None

    def _speech(self, text: str, character: Character) -> AsyncIterator[SpeechChunk]:
        module = self.modules.instance(TTS_MODULE)
        if isinstance(module, SubstituteSpeaker):
            return module.synthesize_or_substitute(text, character.voice, character.language)
        if isinstance(module, TtsProvider):
            return module.synthesize(text, character.voice, character.language)
        return _no_speech()

    def health(self) -> HealthSummary:
        components: dict[str, Health] = {
            "home_assistant": self.ha.health(),
            "rooms": self.rooms.health(),
        }
        components.update(self.modules.health())
        for kind in KINDS:
            companion = self.companions.health(kind, kind in self.paired_kinds)
            if companion is not None:
                components[kind] = companion
        self.identity.ledger.sweep()
        for endpoint in self.endpoints:
            problems = self.pipelines.problems(endpoint.character.id)
            if missed := self.reach.problem(endpoint.character.id):
                problems = (*problems, missed)
            components[f"character.{endpoint.character.id}"] = (
                Health.not_set_up(UNUSED, "degraded")
                if tuple(problems) == (UNUSED,)
                else Health.degraded("; ".join(problems))
                if problems
                else Health.ok()
            )
        for cid, problem in self.endpoint_problems.items():
            components[f"character.{cid}"] = Health.down(problem)
        if self.announcer is not None and self.announcer.problem:
            components["announcement"] = Health.degraded(self.announcer.problem)
        if self.world.problem:
            components["world"] = Health.down(self.world.problem)
        elif problems := self._world_problems():
            components["world"] = Health.degraded("; ".join(problems))
        else:
            components["world"] = Health.ok()
        if self.export_status is not None:
            components["export"] = self.export_status.health()
        if self.db.read_only:
            components["database"] = Health.degraded("read-only: from a newer Seneschal")
        else:
            components["database"] = Health.ok()
        if self.secrets.problem:
            components["secrets"] = Health.down(self.secrets.problem)
        notices = (
            *self.db.notices,
            *self.settings.notices,
            *self.characters.notices,
            *self.notices,
            *filter(None, [self.updates.notice()]),
        )
        return HealthSummary(
            status=worst(list(components.values())),
            version=__version__,
            components=components,
            notices=tuple(notices),
            restartable=tuple(
                m for m in sorted(self.modules.modules) if self.modules.restartable(m)
            ),
        )

    async def _start_http(self) -> None:
        """The panel, the Admin API and `/healthz`, over HTTPS on one port (ADR-023 6)."""
        configured = (
            (self.config.tls_cert, self.config.tls_key)
            if self.config.tls_cert and self.config.tls_key
            else None
        )
        try:
            self.certificate = tls.ensure(
                self.config.data_dir / "tls", configured, self.config.tls_names
            )
            context = tls.server_context(self.certificate)
        except (OSError, ValueError) as err:
            log.error("the TLS certificate cannot be used: %s", err)
            self.notices.append(f"The TLS certificate cannot be used: {err}")
            return
        app = web.Application(client_max_size=1024**2)
        app.router.add_get("/healthz", self._healthz)
        app.router.add_get("/api/health", self._api_health)
        app.router.add_get("/metrics", self._metrics)
        self.companions.add_to(app)
        self.displays.add_to(app)
        AdminApi(self, PANEL_DIR).add_to(app)
        self._http = web.AppRunner(app, access_log=None)
        await self._http.setup()
        site = web.TCPSite(
            self._http, host=self.config.http_host, port=self.config.http_port, ssl_context=context
        )
        await site.start()
        self._spawn(self._housekeeping())
        self._spawn(self.updates.run())
        self._spawn(self._flush_traces())

    async def _pair_locally(self) -> None:
        """Pair the companion services on this host through the shared directory (design 4.3)."""
        directory = self.config.pairing_dir
        if directory is None or self.certificate is None:
            return
        for kind in KINDS:
            try:
                path = await self.pairings.pair_locally(
                    directory, kind, self.certificate.fingerprint
                )
            except OSError as err:
                note = f"Companion services on this host cannot be paired: {err.strerror}"
                self.notices.append(note)
                log.error("%s", note)
                return
            log.info("paired the %s service on this host through %s", kind, path.parent)

    async def refresh_pairings(self) -> None:
        self.paired_kinds = {p.kind for p in await self.pairings.all() if in_use(p)}

    async def _housekeeping(self) -> None:
        """Hourly: retention (design 13, ADR-017 point 8), the daily snapshot (point 7) and
        the day's holidays."""
        while True:
            await self.housekeep()
            await asyncio.sleep(3600)

    def apply_retention(self, settings: RetentionSettings) -> None:
        """Use these retention periods from the next housekeeping on."""
        self.retention = settings
        self.people.scores_kept_days = settings.match_scores_days
        self.db.snapshots_kept = settings.snapshots
        self.feedback.kept_days = settings.feedback_days

    async def _flush_traces(self) -> None:
        while True:
            await asyncio.sleep(TRACE_FLUSH_S)
            try:
                await self.tracing.flush()
            except Exception:
                log.exception("request traces could not be written")

    async def housekeep(self) -> None:
        self.conversation.forget_old()
        if self.ha.connected:
            try:
                await self.holidays.refresh_if_stale()
            except Exception:
                log.exception("the holidays could not be read")
        if not self.db.read_only:
            try:
                await self.captures.prune()
                await self.feedback.prune()
                await self.accounts.prune()
                await self.people.prune_scores()
                await self.audit.prune(self.retention.audit_days)
                await self.forget_old_displays()
                await self.tracing.prune(self.retention.traces_days, self.retention.traces_kept)
            except Exception:
                log.exception("data past its retention could not be removed")
        try:
            taken = await self.db.daily_snapshot()
        except Exception:
            log.exception("the daily database snapshot failed")
        else:
            if taken is not None:
                log.info("database snapshot %s taken", taken.name)

    def _companion_connected(self, kind: str) -> None:
        self.metrics.companion_connections.add(1, {"kind": kind})

    def _server_states(self) -> list[tuple[str, str, bool]]:
        """Each running module's upstream servers, and whether each answered its last call."""
        out: list[tuple[str, str, bool]] = []
        for module_id in sorted(self.modules.modules):
            module = self.modules.instance(module_id)
            if not isinstance(module, ServerStates):
                continue
            try:
                states = module.server_states()
            except Exception:
                log.exception("module %s could not say how its servers are", module_id)
                continue
            out += [(module_id, uri, up) for uri, up in states.items()]
        return out

    def _component_states(self) -> dict[str, str]:
        return {k: h.state for k, h in self.health().components.items()}

    async def _start_export(self, endpoint: str) -> None:
        """Push spans and metrics to an OTLP receiver, if one is set (ADR-022), with the headers
        it needs from the vault."""
        if not endpoint:
            return
        status = export.ExportStatus()
        headers: dict[str, str] = {}
        try:
            text = await self.secrets.get(export.HEADERS_SECRET)
            headers = export.parse_headers(text or "")
        except SecretsLocked:
            status.problem = "secrets are locked, so export runs without its headers"
            log.warning("secrets are locked: exporting over OTLP without its headers")
        except export.HeadersError:
            status.problem = "the stored headers are not valid, so export runs without them"
            log.warning("the stored OTLP headers are not valid: exporting without them")
        self.export_status = status
        self.tracing.add_processor(export.span_processor(endpoint, headers, status))
        self.metrics.shutdown()
        self.metrics = Metrics(
            self._component_states,
            export.metric_reader(endpoint, headers, status),
            servers=self._server_states,
        )
        log.info("exporting spans and metrics over OTLP")

    async def _monitor(self, request: web.Request) -> web.Response | None:
        """The refusal for a request without a monitoring token (ADR-022 point 6); None if it
        has one."""
        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() == "bearer" and await self.monitoring_tokens.check(token.strip()):
            return None
        return web.json_response(
            {"error": {"code": "unauthorised", "message": "Send a monitoring token."}},
            status=401,
            headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
        )

    async def _metrics(self, request: web.Request) -> web.Response:
        """Metrics for Prometheus, when turned on, to a monitoring token (ADR-022 point 2)."""
        if not self.monitoring_settings.prometheus:
            return web.json_response(
                {"error": {"code": "off", "message": "Metrics are turned off."}}, status=404
            )
        refused = await self._monitor(request)
        if refused is not None:
            return refused
        response = web.Response(
            body=self.metrics.exposition(), headers={"Cache-Control": "no-store"}
        )
        response.headers["Content-Type"] = CONTENT_TYPE
        return response

    def request_restart(self, delay_s: float = 0.5) -> None:
        """Restart soon, once the reply that asked for it has gone (ADR-017 point 7)."""
        log.info("restarting at the administrator's request")
        asyncio.get_running_loop().call_later(delay_s, self.restart.set)

    async def _api_health(self, request: web.Request) -> web.Response:
        """The health summary for monitoring, such as Home Assistant's RESTful sensor; it needs a
        monitoring token as a bearer token (ADR-022 points 4 and 6). The status code follows the
        health: 503 when it is down, else 200."""
        refused = await self._monitor(request)
        if refused is not None:
            return refused
        summary = self.health()
        return web.Response(
            status=503 if summary.status == "down" else 200,
            text=summary.model_dump_json(),
            content_type="application/json",
            headers={"Cache-Control": "no-store"},
        )

    async def _healthz(self, _request: web.Request) -> web.Response:
        """Liveness for the container's health check: the loop answers and the database is
        open. No detail, no authentication (ADR-022)."""
        try:
            await asyncio.wait_for(self.db.query("SELECT 1"), 2)
        except Exception:
            return web.Response(status=503, text="unhealthy\n")
        return web.Response(text="ok\n")


async def _no_speech() -> AsyncIterator[SpeechChunk]:
    raise SpeechUnavailable("no text-to-speech module is running")
    yield  # pragma: no cover - makes this an async generator


async def run(config: CoreConfig) -> bool:
    """Run the core until a signal stops it; True if the administrator asked for a restart."""
    core = Core(config)
    await core.start()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)
    waits = [asyncio.create_task(stop.wait()), asyncio.create_task(core.restart.wait())]
    try:
        await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in waits:
            task.cancel()
        await core.stop()
    return core.restart.is_set() and not stop.is_set()
