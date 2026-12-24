"""The module host: finds modules by entry point, checks their manifests, starts them, and keeps
each one's failure to itself (design 4, ADR-003).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib import resources
from importlib.metadata import EntryPoint, entry_points
from typing import cast

from pydantic import BaseModel, ValidationError

from seneschal.api import (
    MODULE_API_VERSION,
    Activity,
    ActivityFeed,
    AreaRef,
    DisplayClient,
    DisplayClients,
    Health,
    HomeAssistant,
    Manifest,
    Module,
    OutcomeSpec,
    Places,
    RuntimeTools,
    SatellitePlace,
    SatelliteState,
    SlotList,
    ToolSpec,
)
from seneschal.core.settings import SettingsStore

log = logging.getLogger(__name__)

ENTRY_POINT_GROUP = "seneschal.modules"

type ModuleClass = type[Module[BaseModel]]


class NoPlaces:
    """Places before the core knows any."""

    def areas(self) -> list[AreaRef]:
        return []

    def satellites(self) -> list[SatellitePlace]:
        return []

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


class NoDisplays:
    """Display clients before the core accepts any."""

    def clients(self) -> list[DisplayClient]:
        return []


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

    def report_health(self, health: Health) -> None:
        self.module.reported = health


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
    ) -> None:
        self._settings = settings
        self._ha = home_assistant
        self._places = NoPlaces() if places is None else places
        self._displays = NoDisplays() if displays is None else displays
        self._activity = NoActivity() if activity is None else activity
        self.modules: dict[str, LoadedModule] = {}
        #: Called with a module's ID once `configure` has restarted it.
        self.restarted: list[Callable[[str], None]] = []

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
        for loaded in self.modules.values():
            await self.start(loaded)

    async def start(self, loaded: LoadedModule) -> None:
        if loaded.cls is None or loaded.problem or loaded.instance is not None:
            return
        try:
            settings = await self._settings.get(settings_key(loaded.id), loaded.cls.settings_model)
            instance = loaded.cls(
                _Host(loaded, self._ha, self._places, self._displays, self._activity), settings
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
        if loaded.start_failed:
            loaded.problem, loaded.start_failed = "", False
        if loaded.instance is not None:
            try:
                await loaded.instance.stop()
            except Exception as err:
                log.warning("module %s did not stop cleanly: %s", module_id, err)
            loaded.instance = None
        await self.start(loaded)
        for callback in self.restarted:
            callback(module_id)

    async def stop_all(self) -> None:
        for loaded in self.modules.values():
            if loaded.instance is None:
                continue
            try:
                await loaded.instance.stop()
            except Exception as err:
                log.warning("module %s did not stop cleanly: %s", loaded.id, err)
            loaded.instance = None

    def instance(self, module_id: str) -> Module[BaseModel] | None:
        loaded = self.modules.get(module_id)
        return loaded.instance if loaded else None

    def health(self) -> dict[str, Health]:
        return {mid: m.health() for mid, m in sorted(self.modules.items())}

    def restartable(self, module_id: str) -> bool:
        """Whether a module failed to start, so that restarting it may help. A running module
        that is down recovers by itself (an upstream server reconnects), and one that could not
        be loaded, or whose manifest was refused, needs the core to restart once it is fixed."""
        return self.modules[module_id].start_failed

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
