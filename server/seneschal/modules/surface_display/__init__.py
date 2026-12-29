"""`core.surface.display`: the assistant's presence on display clients (design 11, ADR-010).

To each client paired with a satellite that declared `avatar`, the character answering there
(`assistant.character`) and what the assistant is doing (`assistant.state`); to clients that
declared only `media`, the state alone, so that they can duck. The state follows the satellite
in Home Assistant (`idle`, `listening`, `processing`, `responding`) and the core's own work on a
request: `thinking` as a request arrives, and `speaking` from `responding` plus the client's
offset, so that the portrait speaks while the satellite plays the reply. A client that has just
connected, or was moved to another satellite in the panel, is sent the character that last answered
there and the state of its satellite; clients showing a character are told when it changes or is
deleted. Clients receive no request text, audio or person.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from seneschal.api import (
    MODULE_API_VERSION,
    Activity,
    AssistantState,
    CharacterInfo,
    DisplayClient,
    Health,
    Manifest,
    Module,
    ModuleHost,
    NoCharacter,
    SatelliteState,
)

type State = Literal["idle", "listening", "thinking", "speaking"]

#: A satellite's state in Home Assistant, as the assistant's state; `responding` is `speaking`
#: after the client's offset.
FROM_SATELLITE: dict[str, State] = {
    "idle": "idle",
    "listening": "listening",
    "processing": "thinking",
    "responding": "speaking",
}
#: How often clients that connect or move are looked for, to send them their satellite's state.
WATCH_S = 1.0


class PresenceSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Per client instance, the delay from the satellite's `responding` to `speaking`.
    speaking_offset_ms: dict[str, int] = Field(default_factory=dict[str, int])


class DisplayPresence(Module[PresenceSettings]):
    settings_model = PresenceSettings

    def __init__(self, host: ModuleHost, settings: PresenceSettings) -> None:
        super().__init__(host, settings)
        self._unfollow: list[Callable[[], None]] = []
        self._sent: dict[str, State] = {}
        self._later: dict[str, asyncio.TimerHandle] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        #: The clients connected at the last look and their satellites, by instance.
        self._seen: dict[str, tuple[DisplayClient, str | None]] = {}
        self._watch: asyncio.Task[None] | None = None

    @classmethod
    def manifest(cls) -> Manifest:
        return Manifest(
            id="core.surface.display",
            version="0.1.0",
            api=MODULE_API_VERSION,
            kinds=("surface",),
            resources="negligible",
        )

    async def start(self) -> None:
        self._unfollow = [
            self.host.places.follow_satellites(self._satellite),
            self.host.activity.follow(self._activity),
        ]
        self._watch = asyncio.create_task(self._watch_clients())

    async def stop(self) -> None:
        for unfollow in self._unfollow:
            unfollow()
        for handle in self._later.values():
            handle.cancel()
        self._later.clear()
        if self._watch is not None:
            self._watch.cancel()

    def health(self) -> Health:
        return Health.ok()

    # Where things happen.

    def _following(self) -> list[DisplayClient]:
        """The connected clients that show the assistant, or make way for it."""
        return [
            c
            for c in self.host.displays.clients()
            if c.connected and ("avatar" in c.capabilities or "media" in c.capabilities)
        ]

    def _clients(self, device_id: str | None) -> list[DisplayClient]:
        if device_id is None:
            return []
        return [c for c in self._following() if c.satellite_device_id == device_id]

    def _device(self, entity_id: str) -> str | None:
        return next(
            (p.device_id for p in self.host.places.satellites() if p.entity_id == entity_id),
            None,
        )

    def _entity(self, device_id: str) -> str | None:
        return next(
            (p.entity_id for p in self.host.places.satellites() if p.device_id == device_id),
            None,
        )

    # Events.

    def _satellite(self, change: SatelliteState) -> None:
        state = FROM_SATELLITE.get(change.state, "idle")
        for client in self._clients(self._device(change.entity_id)):
            self._set(client, state)

    def _activity(self, activity: Activity) -> None:
        clients = self._clients(activity.device_id)
        if activity.phase == "thinking":
            for client in clients:
                if self._sent.get(client.instance) != "speaking":
                    self._set(client, "thinking")
            return
        for client in clients:
            self._show(client, activity)

    def _show(self, client: DisplayClient, activity: Activity) -> None:
        """Tell an avatar client which character its satellite has, or that it is gone."""
        if activity.phase == "removed":
            self._forget_character(client)
            return
        if "avatar" not in client.capabilities:
            return
        info = CharacterInfo(
            id=activity.character_id,
            name=activity.character_name,
            accent=activity.accent,
            portrait=activity.portrait,
        )
        self._send(client, "assistant.character", info)

    def _forget_character(self, client: DisplayClient) -> None:
        if "avatar" in client.capabilities:
            self._send(client, "assistant.no_character", NoCharacter())

    async def _watch_clients(self) -> None:
        """Tell each client that connects, or is now with another satellite, who last answered
        there and what that satellite is doing."""
        while True:
            now = {c.instance: (c, c.satellite_device_id) for c in self._following()}
            for instance, (client, device) in now.items():
                before = self._seen.get(instance)
                if before == (client, device):
                    continue
                self._sent.pop(instance, None)
                # One that went and came back between two looks is another connection.
                moved = before is not None and before[0] is client
                if device is None and not moved:
                    continue
                last = self.host.activity.last(device or "")
                if last is not None:
                    self._show(client, last)
                elif moved:
                    self._forget_character(client)
                entity = self._entity(device or "")
                state = self.host.places.satellite_state(entity) if entity else None
                self._set(client, FROM_SATELLITE.get(state or "idle", "idle"), at_once=True)
            self._seen = now
            await asyncio.sleep(WATCH_S)

    # Sending.

    def _set(self, client: DisplayClient, state: State, *, at_once: bool = False) -> None:
        waiting = self._later.pop(client.instance, None)
        if waiting is not None:
            waiting.cancel()
        offset = self.settings.speaking_offset_ms.get(client.instance, 0)
        if state == "speaking" and offset > 0 and not at_once:
            self._later[client.instance] = asyncio.get_running_loop().call_later(
                offset / 1000, self._now, client, state
            )
            return
        self._now(client, state)

    def _now(self, client: DisplayClient, state: State) -> None:
        self._later.pop(client.instance, None)
        if self._sent.get(client.instance) == state:
            return
        self._sent[client.instance] = state
        self._send(client, "assistant.state", AssistantState(state=state))

    def _send(
        self,
        client: DisplayClient,
        method: str,
        message: AssistantState | CharacterInfo | NoCharacter,
    ) -> None:
        task = asyncio.create_task(client.notify(method, message))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
