"""What Seneschal's own tools may control in Home Assistant (ADR-012 point 5): a list of patterns
the administrator edits, one per line.

A pattern is an entity ID in which `*` stands for any text: `light.*` is every light, `*` is
everything. One that starts with `!` denies, and always wins, wherever it is in the list. What no
pattern allows is denied, so an empty list denies everything.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Annotated

from pydantic import AfterValidator

#: Everything but what opens the home or guards it, and scripts, which may do either.
DEFAULT_CONTROL = (
    "*",
    "!lock.*",
    "!alarm_control_panel.*",
    "!cover.*",
    "!valve.*",
    "!script.*",
)

_PATTERN = re.compile(r"!?(\*|[a-z0-9_*]+\.[a-z0-9_*]+)")


def _pattern(text: str) -> str:
    if not _PATTERN.fullmatch(text):
        raise ValueError(
            f"not a pattern: {text}. Write a kind of device (light.*), an entity "
            "(light.kitchen) or * for everything, with ! in front to deny it"
        )
    return text


#: Not a `type` alias, which the JSON Schema would refer to instead of spelling out as text.
ControlPattern = Annotated[str, AfterValidator(_pattern)]


class Control:
    """The administrator's patterns, ready to match."""

    def __init__(self, patterns: Iterable[str]) -> None:
        patterns = tuple(patterns)
        self._allow = [_compile(p) for p in patterns if not p.startswith("!")]
        self._deny = [_compile(p[1:]) for p in patterns if p.startswith("!")]

    def denies(self, name: str) -> bool:
        """Whether a pattern denies this entity, or action, by name."""
        return any(p.fullmatch(name) for p in self._deny)

    def allows(self, name: str) -> bool:
        return not self.denies(name) and any(p.fullmatch(name) for p in self._allow)


def _compile(pattern: str) -> re.Pattern[str]:
    return re.compile(".*".join(re.escape(part) for part in pattern.split("*")))
