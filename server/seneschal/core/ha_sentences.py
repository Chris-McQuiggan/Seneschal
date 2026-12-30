"""What Home Assistant's own agent understands, for the Phrases page (design 9.1).

Its built-in sentences come from the package Home Assistant uses, `home-assistant-intents`. An
automation's sentences can be listed only by an administrator, and those in `custom_sentences`
files not at all, so neither is listed. Home Assistant can still say what it makes of one
sentence, from any of the three, without running it.
"""

from __future__ import annotations

import importlib.metadata
import json
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cache
from importlib import resources
from typing import Any, Literal, Protocol, cast

from home_assistant_intents import get_intents

from seneschal.api import HomeAssistantError, HomeAssistantUnavailable, Outcome

PACKAGE = "home-assistant-intents"
DEBUG = "conversation/agent/homeassistant/debug"


class Commands(Protocol):
    async def command(self, type_: str, **payload: object) -> object: ...


@dataclass(frozen=True)
class Understanding:
    """What Home Assistant makes of a sentence."""

    #: Its own sentences, the administrator's files, or an automation's.
    source: Literal["builtin", "custom", "trigger"]
    #: Empty for an automation's.
    intent: str = ""
    values: dict[str, str] = field(default_factory=dict[str, str])
    #: What it heard but does not know, such as a device's name.
    unknown: dict[str, str] = field(default_factory=dict[str, str])

    def without(self, stand_ins: Collection[str]) -> Understanding:
        """The same without what stands for whatever is said in its place."""

        def rest(values: Mapping[str, str]) -> dict[str, str]:
            given = set(stand_ins)
            return {k: v for k, v in values.items() if given.isdisjoint(v.casefold().split())}

        return replace(self, values=rest(self.values), unknown=rest(self.unknown))


@dataclass(frozen=True)
class Asked:
    """What comes of one thing that a request wants of Home Assistant."""

    #: What it is asked for, where that is not what was said.
    text: str = ""
    #: What it makes of that; None when none of its sentences match.
    says: Understanding | None = None
    #: What is said instead of asking it.
    instead: Outcome | None = None


@dataclass(frozen=True)
class Example:
    say: str
    intent: str


@dataclass(frozen=True)
class Topic:
    id: str
    examples: tuple[Example, ...]


def _mapping(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


def _texts(value: object) -> dict[str, str]:
    return {k: str(v) for k, v in _mapping(value).items() if v not in (None, "")}


def _understanding(result: object) -> Understanding | None:
    found = _mapping(result)
    if found.get("source") == "trigger":
        return Understanding("trigger")
    intent = _mapping(found.get("intent")).get("name")
    if not isinstance(intent, str) or not intent:
        return None
    return Understanding(
        "custom" if found.get("source") == "custom" else "builtin",
        intent,
        _texts(found.get("slots")),
        {} if found.get("match") is True else _texts(found.get("unmatched_slots")),
    )


async def understand(
    ha: Commands, sentences: Sequence[str], language: str
) -> list[Understanding | None] | None:
    """What Home Assistant makes of each sentence, running none; None when it does not say. No
    understanding of a sentence is not the last word: it also has a looser matcher, which this
    does not cover."""
    if not sentences:
        return []
    try:
        answer = await ha.command(DEBUG, sentences=list(sentences), language=language)
    except (HomeAssistantError, HomeAssistantUnavailable, TimeoutError):
        return None
    results = _mapping(answer).get("results")
    if not isinstance(results, list) or len(cast("list[object]", results)) != len(sentences):
        return None
    return [_understanding(r) for r in cast("list[object]", results)]


def version() -> str:
    """The package's version; its first two parts are the Home Assistant release it is for."""
    return importlib.metadata.version(PACKAGE)


@cache
def patterns(language: str) -> dict[str, tuple[str, ...]]:
    """Every built-in sentence template by intent, or none for a language there are none in.
    Reads a file the first time."""
    tag = language.replace("_", "-")
    data: dict[str, Any] | None = get_intents(tag) or get_intents(tag.split("-")[0])
    if data is None:
        return {}
    intents = cast("Mapping[str, Mapping[str, Any]]", data.get("intents", {}))
    return {
        name: tuple(str(s) for entry in intent.get("data", []) for s in entry.get("sentences", []))
        for name, intent in sorted(intents.items())
    }


@cache
def topics(language: str) -> tuple[Topic, ...]:
    """Requests as people say them, by topic: written for this page, and tested against the
    package. None for a language nobody has written them in."""
    raw = json.loads(
        resources.files("seneschal.core").joinpath("ha_examples.json").read_text("utf-8")
    )
    given = cast("dict[str, dict[str, list[dict[str, str]]]]", raw).get(
        language.replace("_", "-").split("-")[0], {}
    )
    return tuple(
        Topic(topic, tuple(Example(**example) for example in examples))
        for topic, examples in given.items()
    )
