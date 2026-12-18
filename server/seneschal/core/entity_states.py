"""Entities' states in one Home Assistant domain, followed as they change: voice satellites'
for display clients (design 11), weather entities' for the world's bridges, and calendars' for
the world's holidays to come from (design 5.5).

One `subscribe_entities` subscription for the domain, made again on every connection: a non-admin
user may make it, and sees the states it may read.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Protocol, cast

from seneschal.api import HomeAssistantError, HomeAssistantUnavailable, SatelliteState
from seneschal.core.followers import Followers

log = logging.getLogger(__name__)

SATELLITES = "assist_satellite"
WEATHER = "weather"
CALENDARS = "calendar"


class _Ha(Protocol):
    async def subscribe(
        self, handler: Callable[[dict[str, object]], None], type_: str, **payload: object
    ) -> None: ...

    def on_connect(self, callback: Callable[[], Awaitable[None]]) -> None: ...


def _dict(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


class DomainStates:
    def __init__(self, ha: _Ha, domain: str, wanted: Callable[[], bool] = lambda: True) -> None:
        self._ha = ha
        self.domain = domain
        #: Whether to follow the domain now; asked on each connection.
        self._wanted = wanted
        #: Each entity's state, such as `idle` or `rainy`.
        self.states: dict[str, str] = {}
        self.followers = Followers[SatelliteState]()
        self.problem = ""
        self.following = False

    def attach(self) -> None:
        self._ha.on_connect(self.follow)

    async def follow(self) -> None:
        """Subscribe, when wanted; made again on every connection, and once more when it
        becomes wanted."""
        self.following = False
        if not self._wanted():
            return
        try:
            await self._ha.subscribe(
                self._event, "subscribe_entities", include={"domains": [self.domain]}
            )
            self.problem = ""
            self.following = True
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            self.problem = f"cannot follow {self.domain} states: {err}"
            log.warning("%s", self.problem)

    def _event(self, event: dict[str, object]) -> None:
        """An event of `subscribe_entities`: entities added (`a`, with full compressed states),
        changed (`c`, with the changed fields under `+`) or removed (`r`)."""
        changed: dict[str, str] = {}
        for entity_id, state in _dict(event.get("a")).items():
            value = _dict(state).get("s")
            if isinstance(value, str):
                changed[entity_id] = value
        for entity_id, diff in _dict(event.get("c")).items():
            value = _dict(_dict(diff).get("+")).get("s")
            if isinstance(value, str):
                changed[entity_id] = value
        removed = event.get("r")
        if isinstance(removed, list):
            for entity_id in cast("list[object]", removed):
                if isinstance(entity_id, str) and self.states.pop(entity_id, None) is not None:
                    changed[entity_id] = "unavailable"
        for entity_id, state in changed.items():
            if not entity_id.startswith(f"{self.domain}."):
                continue
            if entity_id in self.states and self.states[entity_id] == state:
                continue
            if state != "unavailable" or entity_id in self.states:
                self.states[entity_id] = state
            self.followers.emit(SatelliteState(entity_id=entity_id, state=state))
