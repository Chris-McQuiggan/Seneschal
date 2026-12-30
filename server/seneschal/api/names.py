"""Names as people say them and as somebody wrote them down: "the lasagna" for "Beef lasagne",
"eggs" for "Free-range egg". English, like v1."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from difflib import SequenceMatcher

#: How alike two words are that may be one, misheard or written another way: "lasagna" and
#: "lasagne", but not "salad" and "salsa".
ALIKE = 0.82
#: The fewest letters of a word that may stand for a longer one, or for one written otherwise.
PART = 4

_WORD = re.compile(r"[^\W_]+")
#: Words that say nothing about a thing: "macaroni and cheese" is "Macaroni cheese".
_SMALL = frozenset(
    ("a", "an", "and", "for", "in", "my", "of", "on", "or", "our", "some", "the", "to", "with")
)


def words(name: str) -> tuple[str, ...]:
    """A name's words, without accents, apostrophes and the small words between them."""
    apart = unicodedata.normalize("NFKD", name.casefold())
    kept = "".join(c for c in apart if c not in "'\u2019" and not unicodedata.combining(c))
    found = _WORD.findall(kept)
    return tuple(w for w in found if w not in _SMALL) or tuple(found)


def forms(word: str) -> set[str]:
    """A word, and what it may be the plural of: "cherries" of "cherry", or of "cherrie"."""
    found = {word}
    if len(word) >= PART and word.endswith("s") and not word.endswith(("ss", "us")):
        found.add(word[:-1])
        if word.endswith("ies"):
            found.add(f"{word[:-3]}y")
        elif word.endswith(("oes", "shes", "ches", "xes")):
            found.add(word[:-2])
    return found


def same(said: str, word: str) -> bool:
    """Whether two words are one, or its singular and its plural."""
    return not forms(said).isdisjoint(forms(word))


def alike(said: str, word: str) -> bool:
    """Whether a word said may be this one, misheard or written another way."""
    return same(said, word) or (
        min(len(said), len(word)) >= PART
        and said[0] == word[0]
        and SequenceMatcher(None, said, word).ratio() >= ALIKE
    )


def joined(asked: Sequence[str], have: Sequence[str]) -> bool:
    """Whether what was asked for stands there in another number of words: "cheese cake"."""
    whole = "".join(asked)
    ends = range(1, len(have) + 1)
    return any(
        same(whole, "".join(have[start:end]))
        for start in range(len(have))
        for end in ends
        if end > start and end - start != len(asked)
    )


def ways(names: Iterable[tuple[str, str]], asked: str = "") -> dict[str, str]:
    """How each of several things may be chosen, given its name and what stands for it: by the
    name, or by what sets it apart from what was asked for, such as "the vegetable one" for
    "Vegetable lasagne"."""
    whole: dict[str, str] = {}
    parts: dict[str, list[str]] = {}
    known = words(asked)
    for name, value in names:
        whole.setdefault(name, value)
        rest = " ".join(w for w in words(name) if not any(alike(k, w) for k in known))
        if rest:
            parts.setdefault(rest, []).append(value)
    short = {rest: values[0] for rest, values in parts.items() if len(values) == 1}
    return short | whole


__all__ = ["PART", "alike", "forms", "joined", "same", "ways", "words"]
