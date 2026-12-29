"""Listening for more once a reply is said (design 6.5, ADR-033): which satellites do, and whether
a request was made while one did or after its wake word.

A satellite that listens again after a reply is told to with the reply. Home Assistant then sends
what is said exactly as it sends a request after the wake word, but "stop" and words nobody
understands mean something else in each case. What the satellite does tells them apart: one that
was told to goes back to listening by itself once it has spoken, and is idle again when nobody
speaks.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Container, Iterable
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict

from seneschal.api import DisplayClient
from seneschal.core.entity_states import NO_VALUE, EntityStates, HaStates
from seneschal.core.rooms import NO_WAKE_WORD, Rooms

LISTENING_SETTINGS = "listening"
#: How long a display that can end the wait lets its satellite wait for someone to speak.
WAIT_S = 5.0
#: How soon after it has spoken a satellite that was told to listen again does.
AT_ONCE_S = 3.0
#: How long an answer may take to come from a satellite whose states are not known.
UNTOLD_S = 30.0
#: How long a reply may take to say and to answer.
KEPT_S = 600.0
PLAYERS = "media_player"
#: A media player's states in which it may be heard. `on` is from one that does not say what it
#: does, such as many televisions.
AUDIBLE = frozenset({"playing", "buffering", "on"})

type ListeningMode = Literal["auto", "on", "off"]
#: Why a satellite was told to listen again: the reply asked something; nobody understood the
#: request, so it may be said again; or there may be more.
type Why = Literal["asked", "again", "more"]


class ListeningSettings(BaseModel):
    """The satellites, by device, that the administrator set to listen for more after a reply, or
    not to. Any other does so where it costs little (`Listening.keeps`)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    satellites: dict[str, Literal["on", "off"]] = {}


@dataclass
class _Told:
    """A reply with which a satellite was told to listen again."""

    character_id: str
    device_id: str | None
    why: Why
    at: float
    #: What the satellite has done since: not yet said the reply, said it, or listened; and
    #: whether that is over.
    phase: Literal["reply", "said", "listening", "over"] = "reply"
    said_at: float = 0.0


class Listening:
    def __init__(
        self,
        *,
        satellites: Callable[[], Container[str]] = tuple,
        displays: Callable[[], Iterable[DisplayClient]] = tuple,
        playing: Callable[[str], bool] = lambda _device: False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._satellites = satellites
        self._displays = displays
        #: Whether something can be heard playing by a satellite.
        self._playing = playing
        self._clock = clock
        self.settings = ListeningSettings()
        #: The last reply of each conversation (or device), if it told its satellite to listen.
        self._told: dict[str, _Told] = {}

    # Which satellites.

    def mode(self, device_id: str) -> ListeningMode:
        return self.settings.satellites.get(device_id, "auto")

    def ends_itself(self, device_id: str) -> bool:
        """Whether a display that is connected now can end a satellite's wait: its own."""
        return any(
            d.connected
            and d.satellite_device_id == device_id
            and "ends_listening" in d.capabilities
            for d in self._displays()
        )

    def keeps(self, device_id: str | None) -> bool:
        """Whether a satellite is to listen for more after a reply that asks nothing. Unless
        the administrator says, only where its own display can end the wait, since Home Assistant
        gives a person 15 seconds to begin with the music turned down; and not while something
        plays there."""
        if device_id is None or device_id not in self._satellites():
            return False
        mode = self.mode(device_id)
        if mode != "auto":
            return mode == "on"
        return self.ends_itself(device_id) and not self._playing(device_id)

    # Requests made while one listens for more.

    def tell(self, key: str, character_id: str, device_id: str | None, why: Why) -> None:
        """Note that a character's reply tells the satellite to listen again."""
        self._told[key] = _Told(character_id, device_id, why, self._clock())

    def satellite(self, device_id: str, state: str) -> None:
        """Note what a satellite does now, as Home Assistant names it."""
        for told in self._told.values():
            if told.device_id != device_id:
                continue
            match told.phase, state:
                case "reply", "idle":
                    told.phase, told.said_at = "said", self._clock()
                case "reply", "listening":
                    told.phase = "listening"
                case "said", "listening":
                    at_once = self._clock() - told.said_at <= AT_ONCE_S
                    told.phase = "listening" if at_once else "over"
                case "listening", "idle" | "responding" | "unavailable":
                    told.phase = "over"  # nobody spoke, or Home Assistant answered by itself
                case _:
                    pass

    def take(self, key: str | None, character_id: str) -> Why | None:
        """Why the satellite was listening when a request came, if the character's last reply in
        the conversation told it to; None when it was not, such as after the wake word."""
        now = self._clock()
        self._told = {k: t for k, t in self._told.items() if now - t.at < KEPT_S}
        told = self._told.pop(key, None) if key is not None else None
        if told is None or told.character_id != character_id or told.phase == "over":
            return None
        if told.phase == "listening":
            return told.why
        # Its states do not say, as in a chat, so an answer is taken for one, and nothing else.
        return told.why if told.why != "more" and now - told.at < UNTOLD_S else None


class _Ha(HaStates, Protocol):
    @property
    def connected(self) -> bool: ...


class Beside:
    """What is by a satellite, followed as it changes: the words that wake it, and, where its
    display can end its wait, whether something plays there."""

    def __init__(self, ha: _Ha, rooms: Rooms, ends_itself: Callable[[str], bool]) -> None:
        self._ha = ha
        self._rooms = rooms
        self._ends_itself = ends_itself
        self.states = EntityStates(ha, self._wanted)

    def attach(self) -> None:
        self.states.attach()

    async def follow(self) -> None:
        """Follow what is newly there, once the rooms were read or a display has connected."""
        if self._ha.connected:
            await self.states.follow()

    def wake_words(self, device_id: str) -> list[str]:
        """The words that wake a satellite, as Home Assistant lists them."""
        chosen = (self.states.states.get(e, "unknown") for e in self._selects(device_id))
        return [word for word in chosen if word not in NO_VALUE | {NO_WAKE_WORD}]

    def playing(self, device_id: str) -> bool:
        players = self._rooms.beside(device_id, PLAYERS)
        return any(self.states.states.get(e) in AUDIBLE for e in players)

    def _selects(self, device_id: str) -> list[str]:
        satellite = self._rooms.satellites.get(device_id)
        found = satellite.selects if satellite is not None else {}
        return [entity for key, entity in found.items() if key.startswith("wake_word")]

    def _wanted(self) -> list[str]:
        found: list[str] = []
        for device_id in self._rooms.satellites:
            found += self._selects(device_id)
            if self._ends_itself(device_id):
                found += self._rooms.beside(device_id, PLAYERS)
        return found
