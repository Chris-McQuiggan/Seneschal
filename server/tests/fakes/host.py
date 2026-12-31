"""A fake module host and Home Assistant connection for module tests."""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection

from seneschal.api import (
    ActivityFeed,
    Announcements,
    Carried,
    DisplayClients,
    FeedbackBox,
    Health,
    IntentMatch,
    KnownPerson,
    Outcome,
    Places,
    Rehearsal,
    RequestContext,
    SatellitePlace,
    ToolSpec,
)
from seneschal.core.modules import NoActivity, NoAnnouncements, NoDisplays, NoFeedback, NoPlaces


class FakeHa:
    """Records commands and returns a set result or raises a set error."""

    def __init__(self) -> None:
        self._connected = True
        self.sent: list[tuple[str, dict[str, object]]] = []
        self.result: object = None
        self.error: Exception | None = None
        self.followed: list[tuple[str, dict[str, object], Callable[[dict[str, object]], None]]] = []

    @property
    def connected(self) -> bool:
        return self._connected

    @connected.setter
    def connected(self, value: bool) -> None:
        self._connected = value

    async def command(self, type_: str, **payload: object) -> object:
        self.sent.append((type_, payload))
        if self.error:
            raise self.error
        return self.result

    async def follow(
        self, handler: Callable[[dict[str, object]], None], type_: str, **payload: object
    ) -> Callable[[], None]:
        if self.error:
            raise self.error
        entry = (type_, payload, handler)
        self.followed.append(entry)
        return lambda: self.followed.remove(entry)


class FakeRequests:
    """Characters who may be asked for something later."""

    def __init__(self) -> None:
        self.names = {"isabeau": "Isabeau"}
        #: The other tools that would take what was said, with their arguments.
        self.others: list[tuple[IntentMatch, ToolSpec]] = []
        #: What would come of a request; anything else would be done.
        self.comes: dict[str, Rehearsal] = {}
        #: What comes of one, and each that was carried out: its words, by whom, where.
        self.done: dict[str, tuple[Carried, ...]] = {}
        self.carried: list[tuple[str, str, str | None, str | None]] = []

    def characters(self) -> dict[str, str]:
        return self.names

    def matches(
        self, text: str, context: RequestContext, without: Collection[str] = ()
    ) -> tuple[tuple[IntentMatch, ToolSpec], ...]:
        return tuple(self.others)

    async def rehearse(self, text: str, context: RequestContext) -> Rehearsal:
        return self.comes.get(text, Rehearsal())

    async def carry_out(
        self, text: str, character_id: str, place: SatellitePlace | None, area_id: str | None
    ) -> tuple[Carried, ...]:
        device = None if place is None else place.device_id
        self.carried.append((text, character_id, device, area_id))
        return self.done.get(text, (Carried(outcome=Outcome(key="core.ha.done")),))


class FakeHost:
    def __init__(self) -> None:
        self.ha = FakeHa()
        self.reports: list[Health] = []
        self.screens: DisplayClients = NoDisplays()
        self.feed: ActivityFeed = NoActivity()
        self.box: FeedbackBox = NoFeedback()
        self.speaking: Announcements = NoAnnouncements()
        self.asking = FakeRequests()
        self.where: Places = NoPlaces()
        self.denied: set[str] = set()
        self.known: list[KnownPerson] = []
        self.noted = ""
        #: What Home Assistant's own agent was asked, and what came of it.
        self.delegated: list[str] = []
        self.agent: Callable[[str], Outcome] = lambda _text: Outcome(key="core.ha.done")
        #: What a character that may not ask it is told.
        self.refused: Outcome | None = None

    @property
    def logger(self) -> logging.Logger:
        return logging.getLogger("test")

    @property
    def home_assistant(self) -> FakeHa:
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

    @property
    def feedback(self) -> FeedbackBox:
        return self.box

    @property
    def announcements(self) -> Announcements:
        return self.speaking

    @property
    def requests(self) -> FakeRequests:
        return self.asking

    async def people(self) -> list[KnownPerson]:
        return self.known

    async def note(self) -> str:
        return self.noted

    async def keep_note(self, note: str) -> None:
        self.noted = note

    def may_control(self, entity_id: str) -> bool:
        return entity_id not in self.denied

    async def delegate(self, text: str, context: RequestContext) -> Outcome:
        self.delegated.append(text)
        return self.agent(text)

    def refusal(self, context: RequestContext) -> Outcome | None:
        return self.refused

    def report_health(self, health: Health) -> None:
        self.reports.append(health)
