"""A reminder as it is said to the one it is for. English, like v1: whoever asks says "remind me to
call my mum", and hears "call your mum"."""

from __future__ import annotations

import re
from typing import Final

_YOURS: Final = {
    "i": "you",
    "me": "you",
    "my": "your",
    "mine": "yours",
    "myself": "yourself",
    "am": "are",
    "i'm": "you're",
    "i've": "you've",
    "i'd": "you'd",
    "i'll": "you'll",
}
#: Of somebody else, only what is surely about them: "feed his cat", but not "call him".
_THEIRS: Final = {
    "his": "your",
    "their": "your",
    "himself": "yourself",
    "herself": "yourself",
    "themselves": "yourselves",
}
_WORD: Final = re.compile(r"[^\s.,?!;:]+")


def to_hearer(text: str, *, own: bool) -> str:
    """What is to be remembered, as its hearer is told: by the one who asked for it (`own`), or by
    somebody else."""
    words = _YOURS if own else _THEIRS

    def turned(found: re.Match[str]) -> str:
        word = found[0]
        return words.get(word.casefold().replace("\u2019", "'"), word)

    return _WORD.sub(turned, text.strip())
