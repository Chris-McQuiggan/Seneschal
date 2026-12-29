"""Which character last spoke on each satellite, for display clients (design 11).

Kept in memory only, by satellite: no request, no person and no time.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import NamedTuple

from seneschal.api import Activity
from seneschal.core.characters import Character
from seneschal.core.followers import Followers


class Pictures(NamedTuple):
    """Where display clients fetch a character's pictures: each path changes when its picture
    does."""

    portrait: str | None = None
    #: Those of states and moods, by name.
    portraits: Mapping[str, str] = {}


class Answering(Followers[Activity]):
    """The core's activity, and the character last heard on each satellite."""

    def __init__(self) -> None:
        super().__init__()
        self._last: dict[str, Activity] = {}
        self._answered: dict[str, str] = {}

    def emit(self, event: Activity) -> None:
        if event.device_id is not None and event.phase != "thinking":
            forgotten = {"text": "", "mood": None, "listening": False, "wait_s": None}
            self._last[event.device_id] = event.model_copy(update=forgotten)
        if event.device_id is not None and event.phase == "answered":
            self._answered[event.device_id] = event.character_id
        super().emit(event)

    def last(self, device_id: str) -> Activity | None:
        return self._last.get(device_id)

    def answered(self, device_id: str) -> str | None:
        """The ID of the character that last answered a request on a satellite."""
        return self._answered.get(device_id)

    def changed(self, character: Character, pictures: Pictures) -> None:
        """Say so on each satellite where the character spoke last, if what a display shows of
        it is different."""
        shown = {
            "character_name": character.name,
            "accent": character.accent,
            "portrait": pictures.portrait,
            "portraits": dict(pictures.portraits),
        }
        for last in self._of(character.id):
            new = last.model_copy(update=shown)
            if new != last:
                self.emit(new.model_copy(update={"phase": "changed"}))

    def removed(self, character_id: str) -> None:
        """Say that a character is gone on each satellite where it spoke last."""
        nothing: dict[str, str] = {}
        gone = {"phase": "removed", "portrait": None, "portraits": nothing}
        for last in self._of(character_id):
            self.emit(last.model_copy(update=gone))

    def _of(self, character_id: str) -> list[Activity]:
        return [
            a
            for a in self._last.values()
            if a.character_id == character_id and a.phase != "removed"
        ]
