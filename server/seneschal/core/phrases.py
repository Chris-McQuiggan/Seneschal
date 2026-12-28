"""The administrator's phrases: "when someone says this, treat it as that" (design 9.1).

What was said is swapped for its meaning before the request is routed, so the meaning runs
whatever it would run if someone had said it: one of Seneschal's own tools, or Home Assistant's
agent, whose answer the character words as usual (ADR-026). A phrase is plain words. `{name}` in
it stands for any words, which go where the meaning has the same `{name}`.

A meaning is not looked up among the phrases again, so phrases cannot go round in circles.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from seneschal.api import without_politeness

#: The settings section the phrases are kept in.
PHRASE_SETTINGS = "phrases"
MAX_PHRASES = 200
MAX_WAYS = 20
MAX_LENGTH = 200
#: Each may stand for many words, and every way to share the words out is tried.
MAX_PLACEHOLDERS = 3
#: Longer requests than this are never a phrase.
MAX_REQUEST = 500

_PLACEHOLDER = re.compile(r"\{([A-Za-z][A-Za-z0-9_]*)\}")
_TOKEN = re.compile(r"\{[A-Za-z][A-Za-z0-9_]*\}|[^\s{},.;:!?\-]+")
_GAP = r"[\s,.;:!?\-]+"
_END = r"[\s,.;:!?\-]*$"

type Words = Annotated[str, Field(min_length=1, max_length=MAX_LENGTH)]


class Phrase(BaseModel):
    """Ways to say something, and what each is treated as."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    says: tuple[Words, ...] = Field(min_length=1, max_length=MAX_WAYS)
    means: Words


class PhraseSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    phrases: tuple[Phrase, ...] = Field(default=(), max_length=MAX_PHRASES)

    @model_validator(mode="after")
    def _usable(self) -> PhraseSettings:
        if found := problem(self.phrases):
            raise ValueError(found)
        return self


def placeholders(text: str) -> list[str]:
    return _PLACEHOLDER.findall(text)


def _key(says: str) -> str:
    """The same for two phrases that match the same requests."""
    return " ".join(
        "{}" if token.startswith("{") else token.casefold().replace("\u2019", "'")
        for token in _TOKEN.findall(says)
    )


def problem(phrases: Iterable[Phrase]) -> str | None:
    """Why the phrases cannot be used, naming the one at fault; None when they can."""
    seen: set[str] = set()
    for phrase in phrases:
        wanted = set(placeholders(phrase.means))
        if re.search(r"[{}]", _PLACEHOLDER.sub("", phrase.means)):
            return f"“{phrase.means}”: write a placeholder as one word in braces, such as {{name}}."
        for says in phrase.says:
            names = placeholders(says)
            if re.search(r"[{}]", _PLACEHOLDER.sub("", says)):
                return f"“{says}”: write a placeholder as one word in braces, such as {{name}}."
            if re.search(r"[\[\]()|<>]", says):
                return f"“{says}”: brackets do not work here; write each way to say it in full."
            if all(token.startswith("{") for token in _TOKEN.findall(says)):
                return f"“{says}” needs a word of its own, or it would match everything."
            if len(names) != len(set(names)):
                return f"“{says}” has the same placeholder twice."
            if len(names) > MAX_PLACEHOLDERS:
                return f"“{says}” has more than {MAX_PLACEHOLDERS} placeholders."
            if re.search(r"\}[\s,.;:!?\-]*\{", says):
                return f"“{says}” needs a word between its placeholders."
            if missing := sorted(wanted - set(names)):
                return f"“{says}” needs {{{missing[0]}}}, which its meaning uses."
            if _key(says) in seen:
                return f"“{says}” is there twice."
            seen.add(_key(says))
    return None


def fill(means: str, values: Mapping[str, str]) -> str:
    return _PLACEHOLDER.sub(lambda m: values.get(m[1], m[1]), means)


@dataclass(frozen=True)
class _Compiled:
    pattern: re.Pattern[str]
    means: str
    #: Fewer placeholders first, then more letters: the most exact phrase wins.
    rank: tuple[int, int]


def _compile(says: str, means: str) -> _Compiled:
    parts: list[str] = []
    end = None
    letters = 0
    for token in _TOKEN.finditer(says):
        if end is not None and token.start() > end:
            parts.append(_GAP)
        end = token.end()
        word = token[0]
        if word.startswith("{"):
            parts.append(rf"(?P<{word[1:-1]}>\S.{{0,99}}?)")
        else:
            letters += len(word)
            # Speech-to-text may write either apostrophe, or leave it out.
            parts.append(re.sub(r"['\u2019]", "['\u2019]?", re.escape(word)))
    pattern = re.compile(r"^\s*" + "".join(parts) + _END, re.IGNORECASE)
    return _Compiled(pattern, means, (len(placeholders(says)), -letters))


class Phrases:
    """The phrases, ready to match."""

    def __init__(self, settings: PhraseSettings | None = None) -> None:
        self.settings = settings or PhraseSettings()
        self._compiled = sorted(
            (_compile(says, p.means) for p in self.settings.phrases for says in p.says),
            key=lambda c: c.rank,
        )

    def meaning(self, text: str) -> str | None:
        """What the request is treated as, politeness aside, or None when it is no phrase."""
        if len(text) > MAX_REQUEST:
            return None
        for said in dict.fromkeys((without_politeness(text, "en"), text)):  # English, like v1
            for phrase in self._compiled:
                if found := phrase.pattern.match(said):
                    return fill(phrase.means, {k: v.strip() for k, v in found.groupdict().items()})
        return None
