"""Set up in Home Assistant: each character's Wyoming entry and pipeline (design 5.3, ADR-004).

Creating a pipeline or a config entry needs a Home Assistant administrator, which Seneschal's
own user is not. An administrator signs in once through Home Assistant's own sign-in, with the
panel's address as the client (spike S8). With that sign-in the core:

1. adds each character's Wyoming entry that Home Assistant lacks: it confirms a pending
   discovery named after the character's speech-to-text program, or else adds the entry at the
   address the administrator gave;
2. creates the character's pipeline, or updates the one it created before, with **Prefer
   handling commands locally** off. It never changes or deletes a pipeline it did not create;
3. reloads the entry of a renamed character, so that Home Assistant learns its new names (it
   keeps the old ones until then; the core matches both meanwhile);
4. removes the entry and the Seneschal-made pipeline of each deleted character the
   administrator confirmed;
5. revokes the sign-in's refresh token, which ends its access token at once, and discards both.

The tokens are never logged or stored.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol, cast
from urllib.parse import urlencode

import aiohttp
from pydantic import BaseModel, ConfigDict
from whenever import Instant

from seneschal.api import HomeAssistantError, HomeAssistantUnavailable
from seneschal.core.characters import FIRST_PORT, Character
from seneschal.transports.character_endpoint import program_names
from seneschal.transports.home_assistant import HomeAssistantClient, HomeAssistantConfig

log = logging.getLogger(__name__)

HA_SETUP_SETTINGS = "ha_setup"
CALLBACK_PATH = "/setup"
PENDING_MS = 10 * 60 * 1000
CONNECT_S = 10.0
ENTITIES_S = 15.0
#: The local calendar that is made for alarms and reminders (ADR-034).
CALENDAR_NAME = "Alarms and reminders"
CALENDAR_DOMAIN = "local_calendar"
HTTP_TIMEOUT = aiohttp.ClientTimeout(total=20)


class Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class DeletedCharacter(Model):
    """A deleted character whose entry and pipeline may still be in Home Assistant."""

    name: str
    names: list[str]  # every name Home Assistant may still know it by
    port: int
    pipeline_id: str | None = None


class HaSetupState(Model):
    """What setup needs to remember between runs."""

    pipelines: dict[str, str] = {}  # by character ID: the only pipelines setup updates
    former_names: dict[str, list[str]] = {}  # names HA may still use, until setup reloads
    deleted: dict[str, DeletedCharacter] = {}  # awaiting removal from Home Assistant


class CharacterResult(Model):
    character_id: str
    name: str
    entry: Literal["existing", "confirmed", "added", "failed"]
    pipeline: Literal["created", "updated", "failed", "skipped"]
    pipeline_name: str
    problem: str | None = None


class RemovalResult(Model):
    character_id: str
    name: str
    entry: Literal["removed", "absent", "failed"]
    pipeline: Literal["removed", "absent", "failed"]
    problem: str | None = None


class CalendarResult(Model):
    """What became of the calendar for alarms and reminders."""

    calendar: Literal["existing", "made", "failed"]
    entity_id: str | None = None
    problem: str | None = None


class SetupReport(Model):
    characters: list[CharacterResult]
    removed: list[RemovalResult] = []
    #: None when none was asked for.
    calendar: CalendarResult | None = None
    revoked: bool


class HaSetupError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class _Settings(Protocol):
    async def get[M: BaseModel](self, key: str, model: type[M]) -> M: ...

    async def set(self, key: str, value: BaseModel, actor: str) -> None: ...


@dataclass(frozen=True)
class _Pending:
    account_id: int
    client_id: str
    redirect_uri: str
    wyoming_host: str
    expires_ms: int
    remove: tuple[str, ...] = ()
    calendar: bool = False


def _now_ms() -> int:
    return Instant.now().timestamp(unit="millisecond")


def _dict(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


def _rows(value: object) -> list[dict[str, object]]:
    return [_dict(v) for v in cast("list[object]", value)] if isinstance(value, list) else []


def _merged(before: HaSetupState, after: HaSetupState, now: HaSetupState) -> HaSetupState:
    """What a run did (`before` to `after`), on the state as it is now: a character may have been
    renamed or deleted while the run waited for Home Assistant."""
    pipelines = dict(now.pipelines)
    deleted = {
        cid: after.deleted.get(cid, gone)
        for cid, gone in now.deleted.items()
        if cid in after.deleted or cid not in before.deleted
    }
    for cid, pipeline in after.pipelines.items():
        if cid in deleted:
            deleted[cid] = deleted[cid].model_copy(update={"pipeline_id": pipeline})
        else:
            pipelines[cid] = pipeline
    former: dict[str, list[str]] = {}
    for cid, names in now.former_names.items():
        settled = set(before.former_names.get(cid, ())) - set(after.former_names.get(cid, ()))
        if left := [n for n in names if n not in settled]:
            former[cid] = left
    return HaSetupState(pipelines=pipelines, former_names=former, deleted=deleted)


def pipeline_name(character: Character) -> str:
    return program_names(character).stt


def _named(c: Character, name: str) -> Character:
    return c.model_copy(update={"name": name})


class HaSetup:
    def __init__(
        self,
        settings: _Settings,
        ha_url: Callable[[], str],
        now_ms: Callable[[], int] = _now_ms,
        entities_s: float = ENTITIES_S,
    ) -> None:
        self._settings = settings
        self._ha_url = ha_url
        self._now_ms = now_ms
        self._entities_s = entities_s
        self._pending: dict[str, _Pending] = {}
        self._lock = asyncio.Lock()
        self._changing = asyncio.Lock()
        self.state = HaSetupState()

    async def load(self) -> None:
        self.state = await self._settings.get(HA_SETUP_SETTINGS, HaSetupState)

    async def _change(self, change: Callable[[HaSetupState], HaSetupState], actor: str) -> None:
        """Keep a change to the state as it is now, one at a time."""
        async with self._changing:
            state = change(self.state)
            if state != self.state:
                await self._settings.set(HA_SETUP_SETTINGS, state, actor)
                self.state = state

    def former(self, character_id: str) -> list[str]:
        """Earlier names of a character that Home Assistant may still use."""
        return list(self.state.former_names.get(character_id, ()))

    def reserved_ports(self) -> set[int]:
        """Ports of deleted characters still in Home Assistant: a new character must not take
        one, or their old entry would reach it."""
        return {d.port for d in self.state.deleted.values()}

    async def renamed(self, old: Character, new: Character, actor: str) -> None:
        if old.name == new.name:
            return

        def change(state: HaSetupState) -> HaSetupState:
            former = [n for n in state.former_names.get(old.id, ()) if n != new.name]
            if old.name not in former:
                former.append(old.name)
            names = {**state.former_names, old.id: former}
            return state.model_copy(update={"former_names": names})

        await self._change(change, actor)

    async def deleted(self, c: Character, actor: str) -> None:
        def change(state: HaSetupState) -> HaSetupState:
            pipelines = dict(state.pipelines)
            former = dict(state.former_names)
            gone = DeletedCharacter(
                name=c.name,
                names=[c.name, *former.pop(c.id, [])],
                port=c.port,
                pipeline_id=pipelines.pop(c.id, None),
            )
            return HaSetupState(
                pipelines=pipelines, former_names=former, deleted={**state.deleted, c.id: gone}
            )

        await self._change(change, actor)

    def start(
        self,
        account_id: int,
        origin: str,
        browser_ha_url: str,
        wyoming_host: str,
        remove: tuple[str, ...] = (),
        *,
        calendar: bool = False,
    ) -> str:
        """Begin the sign-in: the address to send the browser to, on Home Assistant. `calendar`:
        whether to make one for alarms and reminders too."""
        now = self._now_ms()
        self._pending = {k: p for k, p in self._pending.items() if p.expires_ms > now}
        state = secrets.token_urlsafe(24)
        pending = _Pending(
            account_id=account_id,
            client_id=f"{origin}/",
            redirect_uri=f"{origin}{CALLBACK_PATH}",
            wyoming_host=wyoming_host.strip(),
            expires_ms=now + PENDING_MS,
            remove=remove,
            calendar=calendar,
        )
        self._pending[state] = pending
        query = urlencode(
            {"client_id": pending.client_id, "redirect_uri": pending.redirect_uri, "state": state}
        )
        return f"{browser_ha_url.rstrip('/')}/auth/authorize?{query}"

    async def finish(
        self, account_id: int, state: str, code: str, characters: list[Character], actor: str
    ) -> SetupReport:
        pending = self._pending.pop(state, None)
        if pending is None or pending.account_id != account_id:
            raise HaSetupError("state_unknown", "This sign-in was not started here; start again.")
        if pending.expires_ms <= self._now_ms():
            raise HaSetupError("state_expired", "The sign-in took too long; start again.")
        base = self._ha_url().rstrip("/")
        if not base:
            raise HaSetupError("ha_not_set_up", "Set Home Assistant's address first.")
        async with self._lock, aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as http:
            access, refresh = await self._exchange(http, base, code, pending.client_id)
            try:
                report = await self._set_up(
                    http,
                    base=base,
                    access=access,
                    pending=pending,
                    characters=characters,
                    actor=actor,
                )
            finally:
                revoked = await self._revoke(http, base, refresh)
        return report.model_copy(update={"revoked": revoked})

    async def _exchange(
        self, http: aiohttp.ClientSession, base: str, code: str, client_id: str
    ) -> tuple[str, str]:
        form = {"grant_type": "authorization_code", "code": code, "client_id": client_id}
        try:
            async with http.post(f"{base}/auth/token", data=form) as r:
                body = _dict(await r.json(content_type=None)) if r.status == 200 else {}
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise HaSetupError("ha_unreachable", f"Home Assistant unreachable: {err}") from err
        access, refresh = body.get("access_token"), body.get("refresh_token")
        if not isinstance(access, str) or not isinstance(refresh, str):
            raise HaSetupError("ha_sign_in_failed", "Home Assistant did not accept the sign-in.")
        return access, refresh

    async def _revoke(self, http: aiohttp.ClientSession, base: str, refresh: str) -> bool:
        try:
            async with http.post(f"{base}/auth/revoke", data={"token": refresh}) as r:
                ok = r.status == 200
        except (aiohttp.ClientError, TimeoutError) as err:
            log.warning("could not revoke the Home Assistant sign-in: %s", err)
            return False
        if not ok:
            log.warning("Home Assistant refused to revoke the sign-in")
        return ok

    async def _set_up(
        self,
        http: aiohttp.ClientSession,
        *,
        base: str,
        access: str,
        pending: _Pending,
        characters: list[Character],
        actor: str,
    ) -> SetupReport:
        ha = HomeAssistantClient(HomeAssistantConfig(url=base, token=access))
        await ha.start()
        before = self.state
        created = dict(before.pipelines)
        former = {k: list(v) for k, v in before.former_names.items()}
        deleted = dict(before.deleted)
        try:
            if not await ha.wait_connected(CONNECT_S):
                raise HaSetupError("ha_unreachable", f"Home Assistant: {ha.last_error}")
            runner = _Run(
                ha,
                http,
                base=base,
                access=access,
                wyoming_host=pending.wyoming_host,
                entities_s=self._entities_s,
            )
            # Removals first: Home Assistant knows a character's entry only by its name, so a new
            # character with a deleted one's name would be matched to the old entry, and lose it.
            removed = [
                await runner.remove(cid, deleted) for cid in pending.remove if cid in deleted
            ]
            left = {name for gone in deleted.values() for name in gone.names}
            results = [
                _name_in_use(c) if c.name in left else await runner.character(c, created, former)
                for c in characters
            ]
            made = await runner.calendar() if pending.calendar else None
        finally:
            await ha.stop()
        after = HaSetupState(pipelines=created, former_names=former, deleted=deleted)
        await self._change(lambda now: _merged(before, after, now), actor)
        return SetupReport(characters=results, removed=removed, calendar=made, revoked=False)


def _name_in_use(c: Character) -> CharacterResult:
    return CharacterResult(
        character_id=c.id,
        name=c.name,
        entry="failed",
        pipeline="skipped",
        pipeline_name=pipeline_name(c),
        problem=(
            "Home Assistant still has a deleted character with this name. Run setup again and let "
            "it remove that one."
        ),
    )


class _Run:
    """One setup run with an administrator's access token."""

    def __init__(
        self,
        ha: HomeAssistantClient,
        http: aiohttp.ClientSession,
        *,
        base: str,
        access: str,
        wyoming_host: str,
        entities_s: float,
    ) -> None:
        self._ha = ha
        self._http = http
        self._base = base
        self._headers = {"Authorization": f"Bearer {access}"}
        self._host = wyoming_host
        self._entities_s = entities_s

    async def character(
        self, c: Character, created: dict[str, str], former: dict[str, list[str]]
    ) -> CharacterResult:
        name = pipeline_name(c)
        entry: Literal["existing", "confirmed", "added", "failed"] = "existing"
        problem: str | None = None
        try:
            found = await self._find(c, [c.name, *former.get(c.id, [])])
            entities: dict[str, str] | None = None
            if found is not None:
                entities, matched, entry_id = found
                if matched != c.name and entry_id:
                    # Renamed: reload the entry so that Home Assistant asks for the new names.
                    await self._rest("POST", f"/api/config/config_entries/entry/{entry_id}/reload")
                    if await self._wait_for_entities(c) is None:
                        problem = "Home Assistant still shows the old name; run setup again."
                if problem is None:
                    former.pop(c.id, None)
            else:
                entry = await self._add_entry(c)
                entities = await self._wait_for_entities(c)
            if entities is None:
                return CharacterResult(
                    character_id=c.id,
                    name=c.name,
                    entry="failed" if entry == "existing" else entry,
                    pipeline="skipped",
                    pipeline_name=name,
                    problem="Home Assistant has no entities for this character yet.",
                )
            action = await self._pipeline(c, entities, created)
        except HaSetupError as err:
            return CharacterResult(
                character_id=c.id,
                name=c.name,
                entry="failed" if err.code == "entry_failed" else entry,
                pipeline="skipped" if err.code == "entry_failed" else "failed",
                pipeline_name=name,
                problem=str(err),
            )
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            return CharacterResult(
                character_id=c.id,
                name=c.name,
                entry=entry,
                pipeline="failed",
                pipeline_name=name,
                problem=f"Home Assistant: {err}",
            )
        return CharacterResult(
            character_id=c.id,
            name=c.name,
            entry=entry,
            pipeline=action,
            pipeline_name=name,
            problem=problem,
        )

    async def _find(
        self, c: Character, names: list[str]
    ) -> tuple[dict[str, str], str, str | None] | None:
        """The character's speech-to-text, conversation and voice entities, found by their
        original names under any of `names` (the current one first); with the name they were
        found under and their config entry. None unless all three exist under one name."""
        rows = _rows(await self._ha.command("config/entity_registry/list"))
        for name in names:
            program = program_names(_named(c, name))
            wanted = {"stt": program.stt, "conversation": program.agent, "tts": program.tts}
            found: dict[str, str] = {}
            entry_id: str | None = None
            for row in rows:
                entity_id, original = row.get("entity_id"), row.get("original_name")
                if not isinstance(entity_id, str) or row.get("disabled_by"):
                    continue
                domain = entity_id.split(".", 1)[0]
                if domain in wanted and wanted[domain] == original and domain not in found:
                    found[domain] = entity_id
                    entry = row.get("config_entry_id")
                    entry_id = entry if isinstance(entry, str) and domain == "stt" else entry_id
            if len(found) == len(wanted):
                return found, name, entry_id
        return None

    async def _wait_for_entities(self, c: Character) -> dict[str, str] | None:
        deadline = asyncio.get_running_loop().time() + self._entities_s
        while True:
            found = await self._find(c, [c.name])
            if found is not None or asyncio.get_running_loop().time() >= deadline:
                return found[0] if found else None
            await asyncio.sleep(0.5)

    async def _add_entry(self, c: Character) -> Literal["confirmed", "added"]:
        title = program_names(c).stt
        for entry in _rows(await self._ha.command("config_entries/get", domain="wyoming")):
            if entry.get("title") != title:
                continue
            state = entry.get("state")
            if state == "loaded":
                raise HaSetupError(
                    "entry_failed",
                    f"Home Assistant has '{title}' but not all three of its entities; "
                    "enable any that are disabled.",
                )
            raise HaSetupError("entry_failed", f"Home Assistant has '{title}' but it is {state}.")
        for flow in _rows(await self._ha.command("config_entries/flow/progress")):
            placeholders = _dict(_dict(flow.get("context")).get("title_placeholders"))
            flow_id = flow.get("flow_id")
            if (
                flow.get("handler") == "wyoming"
                and placeholders.get("name") == title
                and isinstance(flow_id, str)
            ):
                await self._flow(f"/api/config/config_entries/flow/{flow_id}", {})
                return "confirmed"
        if not self._host:
            raise HaSetupError(
                "entry_failed",
                "No discovery of this character in Home Assistant, and no address to add it at.",
            )
        start = await self._flow(
            "/api/config/config_entries/flow",
            {"handler": "wyoming", "show_advanced_options": False},
        )
        flow_id = start.get("flow_id")
        if not isinstance(flow_id, str):
            raise HaSetupError("entry_failed", "Home Assistant did not start adding the entry.")
        await self._flow(
            f"/api/config/config_entries/flow/{flow_id}", {"host": self._host, "port": c.port}
        )
        return "added"

    async def calendar(self) -> CalendarResult:
        """The calendar for alarms and reminders: the one of that name, or a new one."""
        try:
            status: Literal["existing", "made"] = "existing"
            entry_id = await self._calendar_entry()
            if entry_id is None:
                status = "made"
                start = await self._flow(
                    "/api/config/config_entries/flow",
                    {"handler": CALENDAR_DOMAIN, "show_advanced_options": False},
                )
                await self._flow(
                    f"/api/config/config_entries/flow/{start.get('flow_id')}",
                    {"calendar_name": CALENDAR_NAME},
                )
                entry_id = await self._calendar_entry()
            entity_id = await self._calendar_of(entry_id) if entry_id is not None else None
        except (HomeAssistantError, HomeAssistantUnavailable, HaSetupError) as err:
            return CalendarResult(calendar="failed", problem=str(err))
        if entity_id is None:
            problem = f"Home Assistant shows no calendar called '{CALENDAR_NAME}'."
            return CalendarResult(calendar="failed", problem=problem)
        return CalendarResult(calendar=status, entity_id=entity_id)

    async def _calendar_entry(self) -> str | None:
        for entry in _rows(await self._ha.command("config_entries/get", domain=CALENDAR_DOMAIN)):
            if entry.get("title") == CALENDAR_NAME and isinstance(entry.get("entry_id"), str):
                return str(entry["entry_id"])
        return None

    async def _calendar_of(self, entry_id: str) -> str | None:
        """The calendar of an entry, once Home Assistant has it."""
        deadline = asyncio.get_running_loop().time() + self._entities_s
        while True:
            for row in _rows(await self._ha.command("config/entity_registry/list")):
                entity_id = str(row.get("entity_id"))
                if row.get("config_entry_id") == entry_id and entity_id.startswith("calendar."):
                    return entity_id
            if asyncio.get_running_loop().time() >= deadline:
                return None
            await asyncio.sleep(0.5)

    async def _rest(
        self, method: str, path: str, body: dict[str, object] | None = None
    ) -> dict[str, object]:
        try:
            async with self._http.request(
                method, self._base + path, json=body, headers=self._headers
            ) as r:
                data = _dict(await r.json(content_type=None))
                status = r.status
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise HaSetupError("entry_failed", f"Home Assistant unreachable: {err}") from err
        if status != 200:
            raise HaSetupError("entry_failed", f"Home Assistant refused the entry ({status}).")
        return data

    async def _flow(self, path: str, body: dict[str, object]) -> dict[str, object]:
        data = await self._rest("POST", path, body)
        if data.get("type") == "abort":
            raise HaSetupError("entry_failed", f"Home Assistant stopped: {data.get('reason')}.")
        errors = _dict(data.get("errors"))
        if data.get("type") == "form" and errors:
            reasons = ", ".join(str(v) for v in errors.values())
            raise HaSetupError("entry_failed", f"Home Assistant could not add it: {reasons}.")
        return data

    async def _pipeline(
        self, c: Character, entities: dict[str, str], created: dict[str, str]
    ) -> Literal["created", "updated"]:
        fields: dict[str, object] = {
            "name": pipeline_name(c),
            "language": c.language,
            "conversation_engine": entities["conversation"],
            "conversation_language": c.language,
            "stt_engine": entities["stt"],
            "stt_language": c.language,
            "tts_engine": entities["tts"],
            "tts_language": c.language,
            "tts_voice": c.id,
            "wake_word_entity": None,
            "wake_word_id": None,
            "prefer_local_intents": False,
        }
        listed = _dict(await self._ha.command("assist_pipeline/pipeline/list"))
        ids = {p.get("id") for p in _rows(listed.get("pipelines"))}
        mine = created.get(c.id)
        if mine is not None and mine in ids:
            await self._ha.command("assist_pipeline/pipeline/update", pipeline_id=mine, **fields)
            return "updated"
        result = _dict(await self._ha.command("assist_pipeline/pipeline/create", **fields))
        new_id = result.get("id")
        if not isinstance(new_id, str):
            raise HaSetupError("pipeline_failed", "Home Assistant created no pipeline.")
        created[c.id] = new_id
        return "created"

    async def remove(self, cid: str, deleted: dict[str, DeletedCharacter]) -> RemovalResult:
        """Remove a deleted character's entry and Seneschal's pipeline for it."""
        gone = deleted[cid]
        entry: Literal["removed", "absent", "failed"] = "absent"
        pipeline: Literal["removed", "absent", "failed"] = "absent"
        problem: str | None = None
        try:
            for entry_id in await self._entries_named(gone.names):
                await self._rest("DELETE", f"/api/config/config_entries/entry/{entry_id}")
                entry = "removed"
        except HaSetupError as err:
            entry, problem = "failed", str(err)
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            entry, problem = "failed", f"Home Assistant: {err}"
        try:
            if gone.pipeline_id is not None:
                listed = _dict(await self._ha.command("assist_pipeline/pipeline/list"))
                if gone.pipeline_id in {p.get("id") for p in _rows(listed.get("pipelines"))}:
                    await self._ha.command(
                        "assist_pipeline/pipeline/delete", pipeline_id=gone.pipeline_id
                    )
                    pipeline = "removed"
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            pipeline, problem = "failed", problem or f"Home Assistant: {err}"
        if "failed" not in (entry, pipeline):
            deleted.pop(cid)
        return RemovalResult(
            character_id=cid, name=gone.name, entry=entry, pipeline=pipeline, problem=problem
        )

    async def _entries_named(self, names: list[str]) -> list[str]:
        """Config entries of the endpoint that went by any of `names`: those its entities name,
        and Wyoming entries titled after it."""
        programs = {
            n
            for name in names
            for n in program_names(_named_any(name))  # every program name
        }
        found: list[str] = []
        for row in _rows(await self._ha.command("config/entity_registry/list")):
            entry = row.get("config_entry_id")
            if row.get("original_name") in programs and isinstance(entry, str):
                found.append(entry)
        for row in _rows(await self._ha.command("config_entries/get", domain="wyoming")):
            entry = row.get("entry_id")
            if row.get("title") in programs and isinstance(entry, str):
                found.append(entry)
        return list(dict.fromkeys(found))


def _named_any(name: str) -> Character:
    return Character(id="x", name=name, port=FIRST_PORT)
