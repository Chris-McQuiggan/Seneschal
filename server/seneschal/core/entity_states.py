"""Entities' states, followed as they change: in one Home Assistant domain (voice satellites'
for display clients, design 11; weather entities' for the world's bridges, and calendars' for the
world's holidays to come from, design 5.5), or named one by one (the sun and moon entities the
world's bridges name).

`subscribe_entities` subscriptions, made again on every connection: a non-admin user may make
them, and sees the states it may read.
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
SUN = "sun"


class HaStates(Protocol):
    async def subscribe(
        self, handler: Callable[[dict[str, object]], None], type_: str, **payload: object
    ) -> None: ...

    def on_connect(self, callback: Callable[[], Awaitable[None]]) -> None: ...


def _dict(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


class DomainStates:
    def __init__(
        self, ha: HaStates, domain: str, wanted: Callable[[], bool] = lambda: True
    ) -> None:
        self._ha = ha
        self.domain = domain
        #: Whether to follow the domain now; asked on each connection.
        self._wanted = wanted
        #: Each entity's state, such as `idle` or `rainy`.
        self.states: dict[str, str] = {}
        self.followers = Followers[SatelliteState]()
        self.problem = ""
        self.following = False
        #: True until a new subscription's first event, which holds every entity there is.
        self._first = False

    def attach(self) -> None:
        self._ha.on_connect(self.follow)

    async def follow(self) -> None:
        """Subscribe, when wanted; made again on every connection, and once more when it
        becomes wanted."""
        self.following = False
        if not self._wanted():
            return
        # The first event may come before `subscribe` returns.
        self._first = True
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
        if self._first:
            # What was removed while Home Assistant was away is not in it, and no event says so.
            self._first = False
            for entity_id in self.states.keys() - changed.keys():
                del self.states[entity_id]
                changed[entity_id] = "unavailable"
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


#: States of an entity that exists but has nothing to give.
NO_VALUE = frozenset({"unavailable", "unknown"})


class EntityStates:
    """Named entities' states and attributes, followed as they change: the sun and moon
    entities the world's bridges name (design 5.5), and what is beside a satellite (design 6.5).

    Followed by `entity_ids` rather than by domain, since the Moon integration's sensor is in
    the busy `sensor` domain. Home Assistant cannot be asked to drop part of a subscription,
    so an entity named later gets a subscription of its own, and the next connection follows
    only those named then. An entity that is not in Home Assistant gives nothing and is no
    problem: only one that is there and has no value is.
    """

    def __init__(self, ha: HaStates, wanted: Callable[[], list[str]]) -> None:
        self._ha = ha
        #: The entities to follow now; asked on each connection and each change of world.
        self._wanted = wanted
        self._subscribed: set[str] = set()
        self.states: dict[str, str] = {}
        self.attributes: dict[str, dict[str, object]] = {}
        self.problem = ""

    def attach(self) -> None:
        self._ha.on_connect(self._connected)

    async def _connected(self) -> None:
        self._subscribed.clear()
        self.states.clear()
        self.attributes.clear()
        await self.follow()

    async def follow(self) -> None:
        """Subscribe to the wanted entities not followed yet."""
        new = sorted(set(self._wanted()) - self._subscribed)
        if not new:
            return
        # Home Assistant sends the first event, with every entity's state, straight after its
        # result: the entities must be known before then, or that event is dropped.
        self._subscribed.update(new)
        try:
            await self._ha.subscribe(self._event, "subscribe_entities", entity_ids=new)
        except (HomeAssistantError, HomeAssistantUnavailable) as err:
            self._subscribed.difference_update(new)
            self.problem = f"cannot follow {', '.join(new)}: {err}"
            log.warning("%s", self.problem)
            return
        self.problem = ""

    def _event(self, event: dict[str, object]) -> None:
        for entity_id, state in _dict(event.get("a")).items():
            if entity_id in self._subscribed:
                fields = _dict(state)
                value = fields.get("s")
                self.states[entity_id] = value if isinstance(value, str) else "unknown"
                self.attributes[entity_id] = dict(_dict(fields.get("a")))
        for entity_id, diff in _dict(event.get("c")).items():
            if entity_id not in self.states:
                continue
            added = _dict(_dict(diff).get("+"))
            value = added.get("s")
            if isinstance(value, str):
                self.states[entity_id] = value
            attributes = self.attributes.setdefault(entity_id, {})
            attributes.update(_dict(added.get("a")))
            gone = _dict(_dict(diff).get("-")).get("a")
            if isinstance(gone, list):
                for name in cast("list[object]", gone):
                    if isinstance(name, str):
                        attributes.pop(name, None)
        removed = event.get("r")
        if isinstance(removed, list):
            for entity_id in cast("list[object]", removed):
                if isinstance(entity_id, str):
                    self.states.pop(entity_id, None)
                    self.attributes.pop(entity_id, None)

    def without_value(self) -> list[str]:
        """The wanted entities that are in Home Assistant but give no value now."""
        wanted = set(self._wanted())
        return sorted(e for e, s in self.states.items() if e in wanted and s in NO_VALUE)
