"""Outcomes: what a tool returns, as a key and typed facts (design 6.1, ADR-005).

Facts carry values, never words: the character's responder turns them into speech. Instants
are epoch milliseconds and durations are milliseconds at this boundary (ADR-002); helpers
convert them to `whenever` types for arithmetic and formatting.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from whenever import Date, Instant, TimeDelta

#: An outcome's key.
_KEY = r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$"
_DATE = r"^\d{4}-\d{2}-\d{2}$"


class _Fact(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class TextFact(_Fact):
    """Free text that a responder may say as it is, such as Home Assistant's own speech."""

    type: Literal["text"] = "text"
    value: str


class CountFact(_Fact):
    """A whole number of things ("3 lights")."""

    type: Literal["count"] = "count"
    value: int
    unit: str | None = None


class NumberFact(_Fact):
    """A number with an optional unit, kept as a decimal string so that no precision is lost."""

    type: Literal["number"] = "number"
    value: str
    unit: str | None = None


class DurationFact(_Fact):
    """A length of time, in milliseconds."""

    type: Literal["duration"] = "duration"
    ms: int

    @classmethod
    def of(cls, delta: TimeDelta) -> DurationFact:
        return cls(ms=round(delta.total("milliseconds")))

    def delta(self) -> TimeDelta:
        return TimeDelta(milliseconds=self.ms)


class InstantFact(_Fact):
    """A moment, in epoch milliseconds."""

    type: Literal["instant"] = "instant"
    epoch_ms: int

    @classmethod
    def of(cls, instant: Instant) -> InstantFact:
        return cls(epoch_ms=instant.timestamp(unit="millisecond"))

    def instant(self) -> Instant:
        return Instant.from_timestamp(self.epoch_ms, unit="millisecond")


class DateFact(_Fact):
    """A calendar date in the household's time zone, as an ISO date."""

    type: Literal["date"] = "date"
    iso: str = Field(pattern=_DATE)

    @classmethod
    def of(cls, date: Date) -> DateFact:
        return cls(iso=date.format_iso())

    def date(self) -> Date:
        return Date.parse_iso(self.iso)


class RoomFact(_Fact):
    """A Home Assistant area, by ID and display name."""

    type: Literal["room"] = "room"
    area_id: str
    name: str


class ListFact(_Fact):
    """Names of several things, such as the entities an action changed."""

    type: Literal["list"] = "list"
    items: tuple[str, ...]


class AgendaItem(BaseModel):
    """Something on a day of an `AgendaFact`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: The day, as an ISO date.
    iso: str = Field(pattern=_DATE)
    name: str
    #: What it is there for, such as "lunch"; None when that goes without saying.
    slot: str | None = None

    def date(self) -> Date:
        return Date.parse_iso(self.iso)


class AgendaFact(_Fact):
    """What there is on one or more days, in order, such as a week's meals."""

    type: Literal["agenda"] = "agenda"
    items: tuple[AgendaItem, ...]


class TimerItem(BaseModel):
    """A timer of a `TimersFact`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: None for one that was given none: it goes by how long it was started for.
    name: str | None = None
    #: How long it was started for, in milliseconds.
    length_ms: int
    #: How much of that is left, in milliseconds.
    left_ms: int
    paused: bool = False
    #: The room it is in, when that is not where it is asked about.
    room: str | None = None


class TimersFact(_Fact):
    """Timers and what is left of each, such as all those that are running."""

    type: Literal["timers"] = "timers"
    items: tuple[TimerItem, ...]


Fact = Annotated[
    TextFact
    | CountFact
    | NumberFact
    | DurationFact
    | InstantFact
    | DateFact
    | RoomFact
    | ListFact
    | AgendaFact
    | TimersFact,
    Field(discriminator="type"),
]

Severity = Literal["info", "warning", "error"]

#: The outcome key a tool returns to decline a request a wildcard sentence matched ("what's the
#: temperature in the kitchen" is not arithmetic): the router then passes it on to the next tool
#: it matches, or to Home Assistant.
DECLINED = "router.declined"


class Ask(BaseModel):
    """A question an outcome asks, whose answer fills one of the tool's arguments: the core
    keeps the tool call and, when the next request names one of the choices, runs it again
    with that value (design 6.5). With `yes`, so does an answer that agrees, and one that refuses
    ends the question as "never mind" does. With `words`, the next request is the value, whatever
    it is, and is not acted on in any other way; a tool that declines it, as no answer to what it
    asked, leaves it to be a request of its own."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    argument: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    #: The ways people may say each choice, to its value.
    choices: dict[str, str] = Field(default_factory=dict[str, str], max_length=5000)
    #: The value when the answer agrees ("yes", "please do").
    yes: str | None = Field(default=None, min_length=1)
    words: bool = False
    #: The outcome when the answer is "never mind".
    cancelled: str = Field(default="core.ask.cancelled", pattern=_KEY)

    @model_validator(mode="after")
    def _answerable(self) -> Ask:
        choices = self.yes is not None or len(self.choices) > 1
        if choices == self.words or (self.words and self.choices):
            raise ValueError("a question needs at least two choices, or `yes`, or `words`")
        return self


class Outcome(BaseModel):
    """A tool's result: a key such as `core.ha.done` and the facts a responder may use."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    key: str = Field(pattern=_KEY)
    facts: dict[str, Fact] = Field(default_factory=dict[str, Fact])
    severity: Severity = "info"
    #: False when a display shows the result: its line is a short acknowledgement, left out when
    #: another outcome in the reply speaks.
    speakable: bool = True
    continue_conversation: bool = False
    #: True when nothing is likely to follow, as after a goodbye or a song that starts: the
    #: satellite does not listen for more, even where it otherwise does (design 6.5).
    ends: bool = False
    #: True when the tool did nothing and the request may be for something else: the core tries
    #: the other tools it matches and Home Assistant, as for `DECLINED`, and says this only if
    #: none of them understands it.
    yields: bool = False
    #: The general outcome it is a case of, such as `core.display.refused`: a character with no
    #: line for `key` says its line for this one, so none needs a line for one product's outcomes.
    like: str | None = Field(default=None, pattern=_KEY)
    #: Set when the outcome asks the person to choose; see `Ask`.
    ask: Ask | None = None
