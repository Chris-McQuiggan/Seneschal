"""The request context the core builds for each conversation request (design 3.3)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class PersonRef(BaseModel):
    """Who is speaking, and how the core knows (design 7.3). Context, never authorisation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    source: Literal["voice", "claimed"]


class WorldState(BaseModel):
    """The world on the day of a request (design 5.5, ADR-025): the real days and world events
    that are on, each one's day number, the days off, and the facts the world's bridges give.
    IDs are the calendar's (`harvest_fair`), or the holiday calendar's (`holiday.christmas_day`)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: The local date, ISO.
    date: str
    days: tuple[str, ...] = ()
    #: Holidays observed today, weekend substitutes included.
    days_off: tuple[str, ...] = ()
    events: tuple[str, ...] = ()
    #: For each day and event that is on, which of its days today is, from 1.
    event_day: dict[str, int] = Field(default_factory=dict[str, int])
    facts: dict[str, str] = Field(default_factory=dict[str, str])
    #: When the sun next rises and sets, in epoch milliseconds, as Home Assistant's Sun
    #: integration reports them; None while it reports nothing.
    sunrise_ms: int | None = None
    sunset_ms: int | None = None
    #: The weather entity that the world's bridges name, which is the weather at home.
    weather: str | None = None


class RequestContext(BaseModel):
    """Everything a tool may know about a request. Room and person may be unknown."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    character_id: str
    #: What the character is called; None outside a request to one.
    character_name: str | None = None
    language: str
    text: str
    #: The text without the name of whoever it is said to, when it may have one: "turn on the
    #: lights Isabeau". The name may also be part of the request, as in "play Isabeau".
    nameless: str | None = None
    conversation_id: str | None = None
    device_id: str | None = None
    satellite_id: str | None = None
    area_id: str | None = None
    person: PersonRef | None = None
    #: Home Assistant's time zone, for saying instants in local time.
    timezone: str = "UTC"
    #: The world today; None when no world is loaded.
    world: WorldState | None = None
    #: The outcome of the last reply on this satellite or in this chat, such as
    #: `core.ha.done.timer_started`, while it is recent enough that "it" is what that was about.
    after: str | None = None
    #: The entity IDs in Home Assistant that that reply was about (`Outcome.about`), for as long.
    about: tuple[str, ...] = ()
    #: Which turn of the conversation it is in. Requests in one sentence are in the same one, and so
    #: is the answer to what one of them asked: what they were about together is "them" after that.
    #: None outside a conversation.
    turn: int | None = None
