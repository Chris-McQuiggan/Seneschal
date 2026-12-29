"""`core.surface.display`: the assistant's presence on display clients (design 11, ADR-010).

A client shows what happens on its own satellite, and on those in its room that are no other
display's: with a satellite on the shelf and a display on the wall, the display shows who is
answering. What it is sent depends on what it says it can do:

- `avatar`: the character answering (`assistant.character`) and what the assistant is doing
  (`assistant.state`), with the character's pictures of states and moods and the mood of what it
  says (ADR-031).
- `captions`: those, with what was heard (`assistant.heard`) and what is said (`assistant.reply`)
  as text, unless the administrator switched that off for the client.
- `media`: the state alone, so that it can duck.
- `ends_listening`: how long to let its own satellite wait for someone to speak, when that listens
  only in case there is more (`assistant.wait`).

The state follows the satellites in Home Assistant (`idle`, `listening`, `processing`,
`responding`) and the core's own work on a request: `thinking` as a request arrives, and
`speaking` from `responding` plus the client's offset, so that the portrait speaks while the
satellite plays the reply. With several satellites busy, a client shows the last of them to
change, and that one's character: the one asked while it thinks, and the one speaking while it
speaks, in the mood of its words. Otherwise it shows the last to have spoken there. A client is
told what is different whenever something happens where it is, and everything when it has just
connected. Nobody is told who asked. No text is kept or logged, and no mood once it is over.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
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


@dataclass
class _Told:
    """What a client that is connected was last told, and what it is about to be."""

    character: CharacterInfo | NoCharacter | None = None
    state: AssistantState | None = None
    later: tuple[asyncio.TimerHandle, AssistantState] | None = None

    def cancel(self) -> None:
        if self.later is not None:
            self.later[0].cancel()
            self.later = None


class DisplayPresence(Module[PresenceSettings]):
    settings_model = PresenceSettings

    def __init__(self, host: ModuleHost, settings: PresenceSettings) -> None:
        super().__init__(host, settings)
        self._unfollow: list[Callable[[], None]] = []
        self._told: dict[str, _Told] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        #: What each satellite that is not idle is doing, by device, the last to change at the end.
        self._busy: dict[str, State] = {}
        #: The request being thought about on a satellite, and what is said there, until that is
        #: done; without the words.
        self._asked: dict[str, Activity] = {}
        self._said: dict[str, Activity] = {}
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
        for told in self._told.values():
            told.cancel()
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
            self._asked[device] = activity.model_copy(update={"text": ""})
            heard = AssistantHeard(turn=activity.turn, text=activity.text)
            self._caption(clients, "assistant.heard", heard)
            if self._busy.get(device) != "speaking":
                self._note(device, "thinking", activity.turn)
            return
        if activity.phase in ("answered", "announcing"):
            self._said[device] = activity.model_copy(update={"text": ""})
        else:  # what is held of it is no longer what it looks like
            self._forget(device, activity.character_id)
        for client in clients:
            self._show(client, activity.turn)
        if activity.phase == "answered":
            reply = AssistantReply(
                turn=activity.turn, text=activity.text, listening=activity.listening
            )
            self._caption(clients, "assistant.reply", reply)
            if activity.wait_s is not None:
                self._wait(device, AssistantWait(seconds=activity.wait_s))
            if self._in_home_assistant(device) == "idle":  # a typed request: nothing is said
                self._note(device, "idle")

    def _note(self, device: str, state: State, turn: int | None = None) -> None:
        """Show that a satellite is doing something else now, for a request if it has a `turn`."""
        self._busy.pop(device, None)
        if state != "idle":
            self._busy[device] = state
        if state in ("idle", "listening"):
            self._forget(device)
        for client in self._clients(device):
            self._show(client, turn)

    def _forget(self, device: str, character_id: str | None = None) -> None:
        """Forget what was asked and said on a satellite, or only what this character was."""
        for held in (self._asked, self._said):
            activity = held.get(device)
            if activity is not None and character_id in (None, activity.character_id):
                del held[device]

    def _scene(self, client: DisplayClient) -> tuple[Activity | None, State]:
        """Whose character a client shows, and what it is doing."""
        shown = self._satellites(client)
        last = self.host.activity.last
        device = next((d for d in reversed(self._busy) if d in shown), None)
        state = self._busy[device] if device is not None else "idle"
        if device is not None:
            held = (self._asked if state == "thinking" else self._said).get(device)
            if (who := held or last(device)) is not None:
                return who, state
        found = [a for d in shown if (a := last(d)) is not None]
        return max(found, key=lambda a: a.turn, default=None), state

    # What clients are told.

    def _show(self, client: DisplayClient, turn: int | None = None, *, new: bool = False) -> None:
        """Tell a client what is different where it is, and in any case which character is at work
        on `turn`. A `new` client, or one somewhere else now, is not kept waiting for its offset."""
        told = self._told.setdefault(client.instance, _Told())
        can = self._can(client)
        who, state = self._scene(client)
        if can & SHOWS_CHARACTER:
            character = _character(who, pictures="avatar" in can)
            if character is None and isinstance(told.character, CharacterInfo):
                character = NoCharacter()  # that one answered where the client was before
            again = who is not None and who.turn == turn
            if character is not None and (again or character != told.character):
                told.character = character
                here = isinstance(character, CharacterInfo)
                method = "assistant.character" if here else "assistant.no_character"
                self._send(client, method, character)
        mood = who.mood if who is not None and state == "speaking" and "avatar" in can else None
        self._set(client, AssistantState(state=state, mood=mood), at_once=new)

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
                if not moved and (told := self._told.pop(instance, None)) is not None:
                    told.cancel()
                if satellites or moved:
                    self._show(client, new=True)
            self._seen = now
            await asyncio.sleep(WATCH_S)

    # Sending.

    def _set(self, client: DisplayClient, state: AssistantState, *, at_once: bool) -> None:
        told = self._told[client.instance]
        if told.later is not None and told.later[1] == state and not at_once:
            return  # it is about to
        told.cancel()
        offset = self.settings.speaking_offset_ms.get(client.instance, 0)
        if state.state == "speaking" and state != told.state and offset > 0 and not at_once:
            loop = asyncio.get_running_loop()
            told.later = (loop.call_later(offset / 1000, self._now, client, told, state), state)
            return
        self._now(client, told, state)

    def _now(self, client: DisplayClient, told: _Told, state: AssistantState) -> None:
        told.later = None
        if told.state != state:
            told.state = state
            self._send(client, "assistant.state", state)

    def _send(self, client: DisplayClient, method: str, message: Message) -> None:
        task = asyncio.create_task(client.notify(method, message))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)


def _character(who: Activity | None, *, pictures: bool) -> CharacterInfo | NoCharacter | None:
    """What a client is told of the character in an activity; None when none has spoken there."""
    if who is None:
        return None
    if who.phase == "removed":
        return NoCharacter()
    return CharacterInfo(
        id=who.character_id,
        name=who.character_name,
        accent=who.accent,
        portrait=who.portrait,
        portraits=who.portraits if pictures else {},
    )
