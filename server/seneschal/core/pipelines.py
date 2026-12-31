"""Each character's Assist pipelines, checked against the setup requirements (design 5.3, 14.2).

A non-admin user may read the pipelines and the entity registry (spike S14). A pipeline belongs
to a character when its conversation agent is the character's: Home Assistant names the
Wyoming entities after the program names the endpoint reports, and keeps that original name
whatever a user renames the entity to. The check flags "Prefer handling commands locally"
switched on (a setup requirement: off), and a speech-to-text or voice that is not the
character's own; a character no pipeline uses is flagged too, and so is a pipeline that hears
through a character's speech-to-text but asks another conversation agent.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from typing import Protocol, cast

from seneschal.api import HomeAssistantError, HomeAssistantUnavailable
from seneschal.core.characters import Character
from seneschal.transports.character_endpoint import ProgramNames, program_names

log = logging.getLogger(__name__)

INTERVAL_S = 300.0
#: The option of a satellite's assistant select for Home Assistant's preferred pipeline.
PREFERRED = "preferred"
#: The problem of a character that no pipeline uses: it has still to be set up there.
UNUSED = "no Home Assistant pipeline uses this character"


class _Ha(Protocol):
    async def command(self, type_: str, **payload: object) -> object: ...

    def on_connect(self, callback: Callable[[], Awaitable[None]]) -> None: ...


def _dict(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


class PipelineCheck:
    def __init__(
        self,
        ha: _Ha,
        characters: Callable[[], list[Character]],
        interval_s: float = INTERVAL_S,
        former: Callable[[str], list[str]] = lambda _id: [],
    ) -> None:
        self._ha = ha
        self._characters = characters
        self._former = former
        self._interval_s = interval_s
        self._problems: dict[str, tuple[str, ...]] = {}
        self._names: dict[str, str | None] = {}
        self._owners: dict[str, Character] = {}
        #: Whether the last check could read the pipelines, so that `problems` is the whole story.
        self.readable = False
        self._loop: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()

    def attach(self) -> None:
        self._ha.on_connect(self._connected)

    async def _connected(self) -> None:
        if self._loop is None or self._loop.done():
            self._loop = asyncio.create_task(self._keep_checking())
        else:
            await self.check()  # it may have changed while it was away

    async def _keep_checking(self) -> None:
        while True:
            await self.check()  # one that fails is tried again, connected all along or not
            await asyncio.sleep(self._interval_s)

    async def close(self) -> None:
        if self._loop is not None:
            self._loop.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._loop

    def problems(self, character_id: str) -> tuple[str, ...]:
        return self._problems.get(character_id, ())

    def owner(self, pipeline_name: str) -> Character | None:
        """The character whose conversation agent the named pipeline uses, as of the last
        check. Satellites' assistant selects name pipelines, or `PREFERRED`."""
        return self._owners.get(pipeline_name)

    async def _original_name(self, entity_id: str | None) -> str | None:
        if not entity_id:
            return None
        if entity_id not in self._names:
            try:
                entry = _dict(
                    await self._ha.command("config/entity_registry/get", entity_id=entity_id)
                )
            except HomeAssistantError:
                entry = {}
            name = entry.get("original_name")
            self._names[entity_id] = name if isinstance(name, str) else None
        return self._names[entity_id]

    async def check(self) -> bool:
        """Check every character's pipelines; False when Home Assistant cannot be asked."""
        async with self._lock:
            self.readable = await self._check()
            return self.readable

    async def _check(self) -> bool:
        try:
            listed = _dict(await self._ha.command("assist_pipeline/pipeline/list"))
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            log.warning("cannot read the Assist pipelines: %s", err)
            return False
        pipelines = [_dict(p) for p in cast("list[object]", listed.get("pipelines") or [])]
        self._names.clear()
        found: dict[str, list[str]] = {c.id: [] for c in self._characters()}
        used: set[str] = set()
        # After a rename Home Assistant keeps the old names until setup reloads the entry, so a
        # pipeline is matched under any of the character's names, and checked under that name.
        by_agent: dict[str, tuple[Character, ProgramNames]] = {}
        by_stt: dict[str, Character] = {}
        for c in self._characters():
            for name in [*self._former(c.id), c.name]:
                names = program_names(c.model_copy(update={"name": name}))
                by_agent[names.agent] = (c, names)
                by_stt[names.stt] = c
        owners: dict[str, Character] = {}
        try:
            for pipeline in pipelines:
                agent = await self._original_name(_text(pipeline, "conversation_engine"))
                match = by_agent.get(agent or "")
                label = _text(pipeline, "name") or "unnamed"
                if match is None:
                    stt = await self._original_name(_text(pipeline, "stt_engine"))
                    if (heard_by := by_stt.get(stt or "")) is not None:
                        found[heard_by.id].append(
                            f"pipeline '{label}' uses this character's speech-to-text but "
                            "another conversation agent"
                        )
                    continue
                character, names = match
                used.add(character.id)
                owners.setdefault(label, character)
                if pipeline.get("id") == listed.get("preferred_pipeline"):
                    owners[PREFERRED] = character
                if pipeline.get("prefer_local_intents"):
                    found[character.id].append(
                        f"pipeline '{label}' has Prefer handling commands locally on"
                    )
                if await self._original_name(_text(pipeline, "stt_engine")) != names.stt:
                    found[character.id].append(f"pipeline '{label}' uses another speech-to-text")
                if await self._original_name(_text(pipeline, "tts_engine")) != names.tts:
                    found[character.id].append(f"pipeline '{label}' uses another voice")
        except HomeAssistantUnavailable:
            return False
        for cid, problems in found.items():
            if cid not in used:
                problems.append(UNUSED)
        self._owners = owners
        previous = self._problems
        self._problems = {cid: tuple(p) for cid, p in found.items()}
        for cid, problems in self._problems.items():
            for problem in problems:
                if problem not in previous.get(cid, ()):
                    log.warning("character %s: %s", cid, problem)
        return True


def _text(row: dict[str, object], key: str) -> str | None:
    value = row.get(key)
    return value if isinstance(value, str) and value else None
