"""`core.surface.display`: the assistant's presence on display clients (design 11, ADR-010).

A client shows what happens on its own satellite, and on those in its room that are no other
display's: with a satellite on the shelf and a display on the wall, the display shows who is
answering. What it is sent depends on what it says it can do:

- `avatar`: the character answering (`assistant.character`) and what the assistant is doing
  (`assistant.state`).
- `captions`: those, with what was heard (`assistant.heard`) and what is said (`assistant.reply`)
  as text, unless the administrator switched that off for the client.
- `media`: the state alone, so that it can duck.
- `ends_listening`: how long to let its own satellite wait for someone to speak, when that listens
  only in case there is more (`assistant.wait`).

The state follows the satellites in Home Assistant (`idle`, `listening`, `processing`,
`responding`) and the core's own work on a request: `thinking` as a request arrives, and
`speaking` from `responding` plus the client's offset, so that the portrait speaks while the
satellite plays the reply. With several satellites busy, a client shows the last of them to
change. A client that has just connected, or was moved in the panel, is sent the character that
last answered where it is and the state there; clients showing a character are told when it
changes or is deleted. Nobody is told who spoke, and no text is kept or logged.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from seneschal.api import (
    MODULE_API_VERSION,
    Activity,
    AssistantHeard,
    AssistantReply,
    AssistantState,
    AssistantWait,
    Capability,
    CharacterInfo,
    DisplayClient,
    Health,
    Manifest,
    Message,
    Module,
    ModuleHost,
    NoCharacter,
    SatelliteState,
    area_of,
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
#: The capabilities of a client that shows the assistant, or makes way for it; and of one that
#: shows which character it is.
FOLLOWS: frozenset[Capability] = frozenset({"avatar", "captions", "media"})
SHOWS_CHARACTER: frozenset[Capability] = frozenset({"avatar", "captions"})
#: How often clients that connect or move are looked for, to send them what happens there.
WATCH_S = 1.0


class PresenceSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Per client instance, the delay from the satellite's `responding` to `speaking`.
    speaking_offset_ms: dict[str, int] = Field(default_factory=dict[str, int])
    #: The client instances not told what was heard and said, though they can show it.
    captions_off: tuple[str, ...] = ()


class DisplayPresence(Module[PresenceSettings]):
    settings_model = PresenceSettings

    def __init__(self, host: ModuleHost, settings: PresenceSettings) -> None:
        super().__init__(host, settings)
        self._unfollow: list[Callable[[], None]] = []
        self._sent: dict[str, State] = {}
        self._later: dict[str, asyncio.TimerHandle] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        #: What each satellite that is not idle is doing, by device, the last to change at the end.
        self._busy: dict[str, State] = {}
        #: The clients connected at the last look and the satellites each showed, by instance.
        self._seen: dict[str, tuple[DisplayClient, frozenset[str]]] = {}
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
        for satellite in self.host.places.satellites():
            state = self._in_home_assistant(satellite.device_id)
            if state != "idle":
                self._busy[satellite.device_id] = state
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

    def _can(self, client: DisplayClient) -> frozenset[Capability]:
        """What a client says it can do, less what the administrator switched off."""
        off = client.instance in self.settings.captions_off
        return frozenset(client.capabilities) - ({"captions"} if off else set())

    def _following(self) -> list[DisplayClient]:
        """The connected clients that show the assistant, or make way for it."""
        clients = self.host.displays.clients()
        return [c for c in clients if c.connected and self._can(c) & FOLLOWS]

    def _satellites(self, client: DisplayClient) -> frozenset[str]:
        """The satellites a client shows, by device: its own, and those in its room that no other
        display has. One that has just gone still has its own, since it may come straight back."""
        own = client.satellite_device_id
        area = area_of(client, self.host.places)
        taken = {
            c.satellite_device_id for c in self.host.displays.clients() if self._can(c) & FOLLOWS
        }
        near = {
            p.device_id
            for p in self.host.places.satellites()
            if area is not None and p.area_id == area and p.device_id not in taken
        }
        return frozenset(near | ({own} if own is not None else set()))

    def _clients(self, device_id: str | None) -> list[DisplayClient]:
        """The clients that show what happens on a satellite."""
        return [c for c in self._following() if device_id in self._satellites(c)]

    def _device(self, entity_id: str) -> str | None:
        return next(
            (p.device_id for p in self.host.places.satellites() if p.entity_id == entity_id),
            None,
        )

    def _in_home_assistant(self, device_id: str) -> State:
        """What a satellite is doing by Home Assistant's account; `idle` when that is not known."""
        places = self.host.places
        entity = next((p.entity_id for p in places.satellites() if p.device_id == device_id), None)
        state = places.satellite_state(entity) if entity is not None else None
        return FROM_SATELLITE.get(state or "idle", "idle")

    # Events.

    def _satellite(self, change: SatelliteState) -> None:
        device = self._device(change.entity_id)
        if device is not None:
            self._note(device, FROM_SATELLITE.get(change.state, "idle"))

    def _activity(self, activity: Activity) -> None:
        device = activity.device_id
        if device is None:
            return
        clients = self._clients(device)
        if activity.phase == "thinking":
            heard = AssistantHeard(turn=activity.turn, text=activity.text)
            self._caption(clients, "assistant.heard", heard)
            if self._busy.get(device) != "speaking":
                self._note(device, "thinking")
            return
        for client in clients:
            last = self._last(client)
            if last is not None and last.turn == activity.turn:  # not another satellite's
                self._show(client, last)
        if activity.phase == "answered":
            reply = AssistantReply(
                turn=activity.turn, text=activity.text, listening=activity.listening
            )
            self._caption(clients, "assistant.reply", reply)
            if activity.wait_s is not None:
                self._wait(device, AssistantWait(seconds=activity.wait_s))
            if self._in_home_assistant(device) == "idle":  # a typed request: nothing is said
                self._note(device, "idle")

    def _note(self, device: str, state: State) -> None:
        """Show that a satellite is doing something else now."""
        self._busy.pop(device, None)
        if state != "idle":
            self._busy[device] = state
        for client in self._clients(device):
            self._set(client, self._state(client))

    def _state(self, client: DisplayClient) -> State:
        shown = self._satellites(client)
        for device in reversed(self._busy):
            if device in shown:
                return self._busy[device]
        return "idle"

    def _last(self, client: DisplayClient) -> Activity | None:
        """The last answer where a client is."""
        found = [self.host.activity.last(device) for device in self._satellites(client)]
        return max((a for a in found if a is not None), key=lambda a: a.turn, default=None)

    def _show(self, client: DisplayClient, activity: Activity) -> None:
        """Tell a client which character answered where it is, or that it is gone."""
        if activity.phase == "removed":
            self._forget_character(client)
        elif self._can(client) & SHOWS_CHARACTER:
            info = CharacterInfo(
                id=activity.character_id,
                name=activity.character_name,
                accent=activity.accent,
                portrait=activity.portrait,
            )
            self._send(client, "assistant.character", info)

    def _forget_character(self, client: DisplayClient) -> None:
        if self._can(client) & SHOWS_CHARACTER:
            self._send(client, "assistant.no_character", NoCharacter())

    def _caption(self, clients: list[DisplayClient], method: str, message: Message) -> None:
        for client in clients:
            if "captions" in self._can(client):
                self._send(client, method, message)

    def _wait(self, device: str, message: AssistantWait) -> None:
        """Tell the display that can end a satellite's listening: the one whose own it is."""
        for client in self.host.displays.clients():
            if client.satellite_device_id == device and "ends_listening" in self._can(client):
                self._send(client, "assistant.wait", message)

    async def _watch_clients(self) -> None:
        """Tell each client that connects, or is now somewhere else, who last answered there and
        what is happening."""
        while True:
            now = {c.instance: (c, self._satellites(c)) for c in self._following()}
            for instance, (client, satellites) in now.items():
                before = self._seen.get(instance)
                if before == (client, satellites):
                    continue
                # One that went and came back between two looks is another connection, which
                # knows nothing.
                moved = before is not None and before[0] is client
                if not moved:
                    self._sent.pop(instance, None)
                if not satellites and not moved:
                    continue
                last = self._last(client)
                if last is not None:
                    self._show(client, last)
                elif moved:
                    self._forget_character(client)
                self._set(client, self._state(client), at_once=True)
            self._seen = now
            await asyncio.sleep(WATCH_S)

    # Sending.

    def _set(self, client: DisplayClient, state: State, *, at_once: bool = False) -> None:
        waiting = self._later.get(client.instance)
        if waiting is not None:
            if state == "speaking" and not at_once:
                return  # it is about to
            waiting.cancel()
            del self._later[client.instance]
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

    def _send(self, client: DisplayClient, method: str, message: Message) -> None:
        task = asyncio.create_task(client.notify(method, message))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
