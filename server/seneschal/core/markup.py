"""Reply markup (design 6.3): text with cues in square brackets, such as `[smile]` or
`[gesture:bow]`.

The core parses markup once into plain text plus cues at character offsets. Text sent to Home
Assistant, TTS or a text surface is always the plain text: it never contains cues.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict

CUE = re.compile(r"\[(?P<cue>[a-z][a-z0-9_-]*(?::[a-z0-9_-]+)?)\]")
_SPACES = re.compile(r"[ \t]{2,}")
_SPACE_BEFORE_PUNCT = re.compile(r"\s+([,.;:!?…])")


class Cue(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    offset: int
    name: str


class Markup(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str
    cues: tuple[Cue, ...] = ()


def parse(markup: str) -> Markup:
    """Plain text and its cues. Offsets index the plain text."""
    out: list[str] = []
    cues: list[Cue] = []
    length = 0
    pos = 0
    for m in CUE.finditer(markup):
        piece = markup[pos : m.start()]
        out.append(piece)
        length += len(piece)
        cues.append(Cue(offset=length, name=m.group("cue")))
        pos = m.end()
    out.append(markup[pos:])
    raw = "".join(out)
    if not cues:
        return Markup(text=raw.strip())
    # Tidy the spaces cues leave behind, keeping each cue at the same word.
    text, mapped = _tidy(raw, [c.offset for c in cues])
    return Markup(
        text=text,
        cues=tuple(Cue(offset=o, name=c.name) for o, c in zip(mapped, cues, strict=True)),
    )


def _tidy(raw: str, offsets: list[int]) -> tuple[str, list[int]]:
    keep: list[bool] = [True] * len(raw)
    for regex in (_SPACES,):
        for m in regex.finditer(raw):
            for i in range(m.start() + 1, m.end()):
                keep[i] = False
    for m in _SPACE_BEFORE_PUNCT.finditer(raw):
        for i in range(m.start(), m.start(1)):
            keep[i] = False
    lead = len(raw) - len(raw.lstrip())
    for i in range(lead):
        keep[i] = False
    trail = len(raw.rstrip())
    for i in range(trail, len(raw)):
        keep[i] = False
    prefix = [0]
    for k in keep:
        prefix.append(prefix[-1] + (1 if k else 0))
    text = "".join(ch for ch, k in zip(raw, keep, strict=True) if k)
    return text, [min(prefix[o], len(text)) for o in offsets]


def plain(markup: str) -> str:
    return parse(markup).text
