"""The module host: finds modules by entry point, checks their manifests, starts them, and keeps
each one's failure to itself (design 4, ADR-003).
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass, field
from importlib import resources
from importlib.metadata import EntryPoint, entry_points
from typing import Annotated, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from whenever import Instant

from seneschal.api import (
    MODULE_API_VERSION,
    Activity,
    ActivityFeed,
    Announced,
    Announcements,
    AreaRef,
    Carried,
    ControlList,
    DisplayClient,
    DisplayClients,
    FeedbackBox,
    FloorRef,
    Health,
    HomeAssistant,
    IntentMatch,
    KnownPerson,
    Manifest,
    Message,
    Module,
    Outcome,
    OutcomeSpec,
    Places,
    Rehearsal,
    RequestContext,
    Requests,
    RuntimeTools,
    SatellitePlace,
    SatelliteState,
    SharedLines,
    SlotList,
    ToolSpec,
)
from seneschal.core.settings import SettingsStore

log = logging.getLogger(__name__)

ENTRY_POINT_GROUP = "seneschal.modules"
#: The settings key of which modules are switched off (ADR-014: the Modules page).
MODULES_SETTINGS = "modules"

type ModuleClass = type[Module[BaseModel]]


class NoPlaces:
    """Places before the core knows any."""

    def areas(self) -> list[AreaRef]:
        return []

    def floors(self) -> list[FloorRef]:
        return []

    def satellites(self) -> list[SatellitePlace]:
        return []

    def quiet_until(self, area_id: str | None, at: Instant | None = None) -> Instant | None:
        return None

    def room_of(self, entity_id: str) -> str | None:
        return None

    def satellite_state(self, entity_id: str) -> str | None:
        return None

    def follow_satellites(self, callback: Callable[[SatelliteState], None]) -> Callable[[], None]:
        return lambda: None


class NoActivity:
    """No requests to follow."""

    def follow(self, callback: Callable[[Activity], None]) -> Callable[[], None]:
        return lambda: None

    def last(self, device_id: str) -> Activity | None:
        return None


class NoFeedback:
    """Nowhere to send feedback."""

    ready = False

    def last(self, context: RequestContext) -> str | None:
        return None

    async def send(self, context: RequestContext, expected: str) -> bool:
        return False


class NoAnnouncements:
    """No satellites to speak on."""

    async def say(self, entity_id: str, outcome: Outcome, *, urgent: bool = False) -> Announced:
        return Announced(result="failed")

    async def ask(self, entity_id: str, outcome: Outcome) -> Announced:
        return Announced(result="failed")


class NoDisplays:
    """Display clients before the core accepts any."""

    def clients(self) -> list[DisplayClient]:
        return []

    def answer[M: Message](
        self,
        method: str,
        model: type[M],
        handler: Callable[[DisplayClient, M], Awaitable[Message]],
    ) -> Callable[[], None]:
        return lambda: None


class NoRequests:
    """No characters to ask for anything."""

    def characters(self) -> dict[str, str]:
        return {}

    def matches(
        self, text: str, context: RequestContext, without: Collection[str] = ()
    ) -> tuple[tuple[IntentMatch, ToolSpec], ...]:
        return ()

    async def rehearse(self, text: str, context: RequestContext) -> Rehearsal:
        return Rehearsal(instead=Outcome(key="core.ha.unavailable", severity="error"))

    async def carry_out(
        self, text: str, character_id: str, place: SatellitePlace | None, area_id: str | None
    ) -> tuple[Carried, ...]:
        return (Carried(outcome=Outcome(key="core.ha.unavailable", severity="error")),)


async def _nobody(_text: str, _context: RequestContext) -> Outcome:
    """Home Assistant's own agent before the core can ask it anything."""
    return Outcome(key="core.ha.unavailable", severity="error")


def _nothing_allowed(_context: RequestContext) -> Outcome | None:
    """What a character may ask Home Assistant's own agent before the core knows any."""
    return Outcome(key="core.ha.unavailable", severity="error")


async def _no_people() -> Sequence[KnownPerson]:
    return ()


class ModulesSettings(BaseModel):
    """Which installed modules the administrator has switched off. A module that is off is not
    started, so its kind's fallback applies (design 4.1) and it reports no health; its tools
    and sentences go with it, as when it is removed (design 4.4). Its settings are kept."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    disabled: tuple[Annotated[str, Field(max_length=200)], ...] = Field(default=(), max_length=200)
    #: Those switched on that are off by default.
    enabled: tuple[Annotated[str, Field(max_length=200)], ...] = Field(default=(), max_length=200)


@dataclass
class LoadedModule:
    """A module the host knows about, started or not, and why not."""

    id: str
    cls: ModuleClass | None = None
    manifest: Manifest | None = None
    instance: Module[BaseModel] | None = None
    problem: str = ""
    #: True when `problem` is a failure to start, which new settings may fix; other problems
    #: (not loadable, an invalid manifest) stay until the core restarts.
    start_failed: bool = False
    reported: Health | None = None

    def health(self) -> Health:
        if self.instance is None:
            return Health.down(self.problem or "not started")
        if self.reported is not None and self.reported.state != "ok":
            return self.reported
        try:
            return self.instance.health()
        except Exception as err:
            return Health.down(f"health check failed: {type(err).__name__}")


@dataclass
class _Host:
    """What one module sees of the core (`seneschal.api.ModuleHost`)."""

    module: LoadedModule
    ha: HomeAssistant
    where: Places
    screens: DisplayClients
    feed: ActivityFeed
    box: FeedbackBox
    speaking: Announcements
    asking: Requests
    control: Callable[[str], bool]
    agent: Callable[[str, RequestContext], Awaitable[Outcome]]
    refused: Callable[[RequestContext], Outcome | None]
    known: Callable[[], Awaitable[Sequence[KnownPerson]]]
    settings: SettingsStore
    logger: logging.Logger = field(init=False)

    def __post_init__(self) -> None:
        self.logger = logging.getLogger(f"seneschal.module.{self.module.id}")

    @property
    def home_assistant(self) -> HomeAssistant:
        return self.ha

    @property
    def places(self) -> Places:
        return self.where

    @property
    def displays(self) -> DisplayClients:
        return self.screens

    @property
    def activity(self) -> ActivityFeed:
        return self.feed

    @property
    def feedback(self) -> FeedbackBox:
        return self.box

    @property
    def announcements(self) -> Announcements:
        return self.speaking

    @property
    def requests(self) -> Requests:
        return self.asking

    async def people(self) -> Sequence[KnownPerson]:
        return await self.known()

    async def note(self) -> str:
        return await self.settings.note(self.module.id)

    async def keep_note(self, note: str) -> None:
        if len(note) > NOTE_LENGTH:
            raise ValueError("a module's note is too long")
        await self.settings.keep_note(self.module.id, note)

    def may_control(self, entity_id: str) -> bool:
        return self.control(entity_id)

    async def delegate(self, text: str, context: RequestContext) -> Outcome:
        return await self.agent(text, context)

    def refusal(self, context: RequestContext) -> Outcome | None:
        return self.refused(context)

    def report_health(self, health: Health) -> None:
        self.module.reported = health


#: The most that a module may note for itself, in characters.
NOTE_LENGTH = 1000


def settings_key(module_id: str) -> str:
    return f"module.{module_id}"


class ModuleHost:
    """Loads, starts and stops modules; one module's failure never stops another."""

    def __init__(
        self,
        settings: SettingsStore,
        home_assistant: HomeAssistant,
        places: Places | None = None,
        displays: DisplayClients | None = None,
        activity: ActivityFeed | None = None,
        *,
        feedback: FeedbackBox | None = None,
        announcements: Announcements | None = None,
        requests: Requests | None = None,
        delegate: Callable[[str, RequestContext], Awaitable[Outcome]] = _nobody,
        refusal: Callable[[RequestContext], Outcome | None] = _nothing_allowed,
        people: Callable[[], Awaitable[Sequence[KnownPerson]]] = _no_people,
    ) -> None:
        self._settings = settings
        self._ha = home_assistant
        self._places = NoPlaces() if places is None else places
        self._displays = NoDisplays() if displays is None else displays
        self._activity = NoActivity() if activity is None else activity
        self._feedback = NoFeedback() if feedback is None else feedback
        self._announcements = NoAnnouncements() if announcements is None else announcements
        self._requests = NoRequests() if requests is None else requests
        self._delegate = delegate
        self._refusal = refusal
        self._people = people
        self.modules: dict[str, LoadedModule] = {}
        #: The modules switched off; read from settings by `start_all`.
        self.disabled: frozenset[str] = frozenset()
        self._stored = ModulesSettings()
        #: Called with a module's ID once `configure` has restarted it.
        self.restarted: list[Callable[[str], None]] = []
        #: Held while modules stop and start: two changes at once would start one twice.
        self._changing = asyncio.Lock()

    def discover(self, points: list[EntryPoint] | None = None) -> None:
        for point in points if points is not None else list(entry_points(group=ENTRY_POINT_GROUP)):
            loaded = LoadedModule(id=point.name)
            self.modules[point.name] = loaded
            try:
                cls = point.load()
            except Exception as err:
                loaded.problem = f"could not be loaded: {type(err).__name__}: {err}"
                log.error("module %s %s", point.name, loaded.problem)
                continue
            self.add(cls, loaded)

    def add(self, cls: object, loaded: LoadedModule | None = None) -> LoadedModule:
        """Register a module class, checking its manifest; returns its record."""
        if not (isinstance(cls, type) and issubclass(cls, Module)):
            name = loaded.id if loaded else repr(cast(object, cls))
            loaded = loaded or LoadedModule(id=name)
            loaded.problem = "is not a Seneschal module"
            self.modules[loaded.id] = loaded
            return loaded
        module_cls = cast(ModuleClass, cls)
        try:
            manifest = module_cls.manifest()
        except (ValidationError, Exception) as err:
            loaded = loaded or LoadedModule(id=module_cls.__name__)
            loaded.problem = f"has an invalid manifest: {err}"
            self.modules[loaded.id] = loaded
            log.error("module %s %s", loaded.id, loaded.problem)
            return loaded
        if loaded is None:
            loaded = LoadedModule(id=manifest.id)
        elif loaded.id != manifest.id:
            self.modules.pop(loaded.id, None)
            loaded.id = manifest.id
        loaded.cls = module_cls
        loaded.manifest = manifest
        if manifest.api > MODULE_API_VERSION:
            loaded.problem = (
                f"needs module API {manifest.api}; this core offers {MODULE_API_VERSION}"
            )
        elif manifest.isolation == "companion":
            loaded.problem = "is a companion service; it runs on its own and pairs with the core"
        self.modules[loaded.id] = loaded
        return loaded

    async def start_all(self) -> None:
        stored = await self._settings.get(MODULES_SETTINGS, ModulesSettings)
        self.disabled = self._off(stored)
        for loaded in self.modules.values():
            await self.start(loaded)

    def _off(self, settings: ModulesSettings) -> frozenset[str]:
        """The modules switched off, and those off by default that nobody switched on."""
        off = {
            mid
            for mid, m in self.modules.items()
            if m.manifest is not None and m.manifest.off_by_default
        }
        self._stored = settings
        return frozenset(settings.disabled) | (off - set(settings.enabled))

    def may_control(self, entity_id: str) -> bool:
        """Whether the administrator's list lets a module control an entity; no module may
        while none keeps the list."""
        lists = [m.instance for m in self.modules.values() if isinstance(m.instance, ControlList)]
        return bool(lists) and all(c.may_control(entity_id) for c in lists)

    async def start(self, loaded: LoadedModule) -> None:
        if (
            loaded.cls is None
            or loaded.problem
            or loaded.instance is not None
            or loaded.id in self.disabled
        ):
            return
        try:
            settings = await self._settings.get(settings_key(loaded.id), loaded.cls.settings_model)
            instance = loaded.cls(
                _Host(
                    loaded,
                    self._ha,
                    self._places,
                    self._displays,
                    self._activity,
                    self._feedback,
                    self._announcements,
                    self._requests,
                    self.may_control,
                    self._delegate,
                    self._refusal,
                    self._people,
                    self._settings,
                ),
                settings,
            )
            await instance.start()
        except Exception as err:
            loaded.problem = f"failed to start: {type(err).__name__}: {err}"
            loaded.start_failed = True
            log.error("module %s %s", loaded.id, loaded.problem)
            return
        loaded.instance = instance
        log.info("module %s started", loaded.id)

    async def configure(self, module_id: str, settings: BaseModel, actor: str) -> None:
        """Keep a module's new settings and restart it with them. Raises KeyError for a module
        the host does not know, and TypeError for settings of the wrong model."""
        loaded = self.modules[module_id]
        if loaded.cls is None or not isinstance(settings, loaded.cls.settings_model):
            raise TypeError(f"settings for {module_id} must be its own settings model")
        await self._settings.set(settings_key(module_id), settings, actor)
        await self.restart(module_id)

    async def restart(self, module_id: str) -> None:
        """Restart a module with its stored settings, and try again to start one that failed
        to start. Raises KeyError for a module the host does not know."""
        loaded = self.modules[module_id]
        async with self._changing:
            if loaded.start_failed:
                loaded.problem, loaded.start_failed = "", False
            await self._stop(loaded)
            await self.start(loaded)
            for callback in self.restarted:
                callback(module_id)

    def enabled(self, module_id: str) -> bool:
        return module_id not in self.disabled

    async def set_enabled(self, module_id: str, enabled: bool, actor: str) -> None:
        """Switch a module on or off, keeping the choice in settings: a module switched on is
        started, one switched off is stopped. Raises KeyError for a module the host does not
        know."""
        if module_id not in self.modules:
            raise KeyError(module_id)
        async with self._changing:
            off, on = set(self._stored.disabled), set(self._stored.enabled)
            off.discard(module_id)
            on.discard(module_id)
            manifest = self.modules[module_id].manifest
            by_default = manifest is not None and manifest.off_by_default
            if enabled and by_default:
                on.add(module_id)
            elif not enabled and not by_default:
                off.add(module_id)
            settings = ModulesSettings(disabled=tuple(sorted(off)), enabled=tuple(sorted(on)))
            await self._settings.set(MODULES_SETTINGS, settings, actor)
            await self._apply_disabled(settings)

    async def apply_disabled(self, settings: ModulesSettings) -> None:
        """Put stored on and off choices to use: stop the modules now off and start those now
        on. A name the host does not know is kept, for a module installed later."""
        async with self._changing:
            await self._apply_disabled(settings)

    async def _apply_disabled(self, settings: ModulesSettings) -> None:
        before = self.disabled
        self.disabled = self._off(settings)
        changed = sorted((before ^ self.disabled) & self.modules.keys())
        for module_id in changed:
            loaded = self.modules[module_id]
            if module_id in self.disabled:
                await self._stop(loaded)
            else:
                if loaded.start_failed:
                    loaded.problem, loaded.start_failed = "", False
                await self.start(loaded)
            for callback in self.restarted:
                callback(module_id)

    @staticmethod
    async def _stop(loaded: LoadedModule) -> None:
        if loaded.instance is None:
            return
        try:
            await loaded.instance.stop()
        except Exception as err:
            log.warning("module %s did not stop cleanly: %s", loaded.id, err)
        loaded.instance = None
        loaded.reported = None

    async def stop_all(self) -> None:
        for loaded in self.modules.values():
            await self._stop(loaded)

    def instance(self, module_id: str) -> Module[BaseModel] | None:
        loaded = self.modules.get(module_id)
        return loaded.instance if loaded else None

    def health(self) -> dict[str, Health]:
        """Each module's health; a module switched off has none."""
        return {
            mid: m.health() for mid, m in sorted(self.modules.items()) if mid not in self.disabled
        }

    def restartable(self, module_id: str) -> bool:
        """Whether a module failed to start, so that restarting it may help. A running module
        that is down recovers by itself (an upstream server reconnects), and one that could not
        be loaded, or whose manifest was refused, needs the core to restart once it is fixed."""
        return self.modules[module_id].start_failed and module_id not in self.disabled

    def tools(self) -> dict[str, tuple[str, ToolSpec]]:
        """The tools of the running modules: tool ID to (module ID, spec). The first module
        to declare a tool keeps it."""
        found: dict[str, tuple[str, ToolSpec]] = {}
        for mid, loaded in sorted(self.modules.items()):
            if loaded.instance is None or loaded.manifest is None:
                continue
            for spec in loaded.manifest.tools:
                found.setdefault(spec.id, (mid, spec))
            for spec in self._runtime(loaded, "tools", list[ToolSpec]()):
                found.setdefault(spec.id, (mid, spec))
        return found

    def runtime_lists(self) -> dict[str, SlotList]:
        """The lists the running modules' runtime sentences use."""
        found: dict[str, SlotList] = {}
        for loaded in self.modules.values():
            for name, values in self._runtime(loaded, "lists", dict[str, SlotList]()).items():
                found.setdefault(name, values)
        return found

    @staticmethod
    def _runtime[T](loaded: LoadedModule, what: str, empty: T) -> T:
        """A runtime-tools module's tools, sentences or lists; `empty` when it has none or
        fails, which is logged."""
        instance = loaded.instance
        if (
            instance is None
            or loaded.manifest is None
            or not loaded.manifest.runtime_tools
            or not isinstance(instance, RuntimeTools)
        ):
            return empty
        try:
            return cast("T", getattr(instance, f"runtime_{what}")())
        except Exception:
            log.exception("module %s could not give its runtime %s", loaded.id, what)
            return empty

    def runtime_outcomes(self) -> list[tuple[str, list[OutcomeSpec]]]:
        """The outcomes runtime-tools modules declare now, such as display clients', by module."""
        found: list[tuple[str, list[OutcomeSpec]]] = []
        for mid, loaded in sorted(self.modules.items()):
            specs = self._runtime(loaded, "outcomes", list[OutcomeSpec]())
            if specs:
                found.append((mid, list(specs)))
        return found

    def shared_packs(self) -> dict[str, str]:
        """The running skills' lines for every character, one pack per locale. Each skill words
        only its own outcomes, so none replaces another's."""
        found: dict[str, dict[str, object]] = {}
        for mid, loaded in sorted(self.modules.items()):
            if not isinstance(loaded.instance, SharedLines):
                continue
            try:
                for locale, text in loaded.instance.shared_packs().items():
                    found.setdefault(locale, {}).update(json.loads(text))
            except Exception:
                log.exception("module %s could not give its lines for every character", mid)
        return {locale: json.dumps(pack) for locale, pack in found.items()}

    def sentences(self) -> dict[str, dict[str, str]]:
        """Each running module's sentence files, `sentences/<locale>.json` in its package."""
        found: dict[str, dict[str, str]] = {}
        for mid, loaded in sorted(self.modules.items()):
            if loaded.instance is None or loaded.cls is None:
                continue
            try:
                folder = resources.files(loaded.cls.__module__) / "sentences"
                files = [f for f in folder.iterdir() if f.name.endswith(".json")]
            except (ModuleNotFoundError, FileNotFoundError, NotADirectoryError, TypeError):
                continue
            locales = {f.name.removesuffix(".json"): f.read_text(encoding="utf-8") for f in files}
            if locales:
                found[f"module {mid}"] = locales
        for mid, loaded in sorted(self.modules.items()):
            runtime = self._runtime(loaded, "sentences", dict[str, dict[str, str]]())
            for source, locales in runtime.items():
                found[f"module {mid} {source}"] = dict(locales)
        return found
