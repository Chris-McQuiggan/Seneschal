"""How people say which of several things they mean: an app, a video on the screen, a timer on
offer, a display (design 12).

A name counts as speech-to-text may write it: in any case, with or without its accents and
punctuation, and with numbers as words or digits. What is on a screen can also be said by its
place there ("the second one", "number two", "the last one"), or by a part of its name ("the
Halfords one"). The words are English, like v1; the sentences around them are in `sentences/`.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence

from seneschal.api import ListValue, formatting

#: The most words in a part of a name that people may say.
PART_WORDS = 4
#: The fewest words of a long name's start that say it: "how to fix a puncture". Fewer may be
#: about something else, such as "open the garage door", unless said as a part.
OPENING_WORDS = 4
#: What people call a display, after its room's name: "the kitchen screen".
SCREENS = ("screen", "display", "panel", "hub", "tablet")
#: The most words in a name the character reads out in a question.
ALOUD_WORDS = 10

_BRACKETS = re.compile(r"\([^()]*\)|\[[^\[\]]*\]")
#: What stands between the parts of a title: "Fix a puncture | Halfords UK".
_BETWEEN = re.compile(r"\s*[|:\u2022\u00b7\u2013\u2014]\s*|\s+[-/]\s+")
#: Words that name nothing, so that no part of a name begins or ends with one.
_SINGULAR = re.compile(r"\b(hour|minute|second)s\b")
_WEAK = frozenset(
    [
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "at",
        "for",
        "from",
        "by",
        "with",
        "about",
        "is",
        "are",
        "it",
        "its",
        "this",
        "that",
        "my",
        "your",
        "our",
        "his",
        "her",
        "their",
        "how",
        "what",
        "why",
        "when",
        "where",
        "who",
        "do",
        "does",
        "i",
        "you",
        "we",
    ]
)
_ARTICLES = frozenset({"a", "an", "the"})
_ORDINALS = [
    "first",
    "second",
    "third",
    "fourth",
    "fifth",
    "sixth",
    "seventh",
    "eighth",
    "ninth",
    "tenth",
    "eleventh",
    "twelfth",
    "thirteenth",
    "fourteenth",
    "fifteenth",
    "sixteenth",
    "seventeenth",
    "eighteenth",
    "nineteenth",
    "twentieth",
]


def _spaced(number: int) -> str:
    return formatting.number_words(number).replace("-", " ")


def _places() -> dict[str, int]:
    """A place on a screen by the words for it, from 0; the last is -1."""
    found = {"top": 0, "last": -1, "bottom": -1, "final": -1}
    for n, word in enumerate(_ORDINALS, start=1):
        ways = (word, formatting.ordinal(n), f"number {_spaced(n)}", f"number {n}")
        found |= dict.fromkeys(ways, n - 1)
    return found


#: The words for a place on a screen, to the place.
PLACES: Mapping[str, int] = _places()
#: The last thing on a screen, or the song before this one. It is a place only on a screen that
#: shows something, so that a request for the song before is never told that there is nothing there.
LAST_SONG = ("last song", "last track", "last tune")
_DIGITS = {_spaced(n): str(n) for n in range(1, 100)}
_NUMBER = re.compile(rf"\b(?:{'|'.join(sorted(_DIGITS, key=len, reverse=True))})\b")


def tidy(text: str) -> str:
    """In lower case, with single spaces."""
    return " ".join(text.casefold().split())


def plain(text: str) -> str:
    """Tidy, and without accents and punctuation: "Crème Brûlée!" is "creme brulee"."""
    apart = unicodedata.normalize("NFKD", text.replace("&", " and ").casefold())
    kept = (
        "" if c in "'\u2019" or unicodedata.combining(c) else c if c.isalnum() else " "
        for c in apart
    )
    return " ".join("".join(kept).split())


def _numbers(text: str) -> dict[str, None]:
    """The text as it is, and with its numbers as words and as digits."""
    words = (_spaced(int(w)) if w.isdecimal() and len(w) <= 3 else w for w in text.split())
    digits = _NUMBER.sub(lambda found: _DIGITS[found[0]], text)
    return dict.fromkeys(way for way in (text, " ".join(words), digits) if way)


def forms(name: str) -> dict[str, None]:
    """Every way to write a name that is said in full, in order."""
    return _numbers(tidy(name)) | _numbers(plain(name))


def _main(name: str) -> str:
    """The first part of a title, without what it has in brackets: "Blade Runner" of "Blade
    Runner: The Final Cut (2007)"."""
    return " ".join(_BETWEEN.split(_BRACKETS.sub(" ", name).strip())[0].split())


def _short(name: str) -> dict[str, None]:
    """A name without what it has in brackets, and its main part, each also without the article
    before it: "Lasagne (vegetarian)", "The Archers"."""
    found: dict[str, None] = {}
    for bare in (plain(_BRACKETS.sub(" ", name)), plain(_main(name))):
        first, _, rest = bare.partition(" ")
        found |= _numbers(bare) | (_numbers(rest) if first in _ARTICLES else {})
    return found


def _openings(name: str) -> dict[str, None]:
    """The starts of a long name, and of each part of a title, that can be meant alone."""
    found: dict[str, None] = {}
    for words in (way.split() for piece in _BETWEEN.split(name) for way in _numbers(plain(piece))):
        said = words[1:] if words[0] in _ARTICLES else words
        for end in range(OPENING_WORDS, len(said) + 1):
            if said[end - 1] not in _WEAK:
                found[" ".join(said[:end])] = None
    return found


def parts(name: str) -> dict[str, None]:
    """The words of a name, alone and together, that people may pick it out by."""
    found: dict[str, None] = {}
    for words in (way.split() for way in _numbers(plain(name))):
        for start, first in enumerate(words):
            if first in _WEAK:
                continue
            for end in range(start + 1, min(start + PART_WORDS, len(words)) + 1):
                if words[end - 1] not in _WEAK:
                    found[" ".join(words[start:end])] = None
    return found


class Things:
    """The values of a display's list by the ways to say them. With `shown` they are what is on
    its screen, in that order."""

    def __init__(self, items: Sequence[ListValue], *, shown: bool = False) -> None:
        self.items = tuple(items)
        self.shown = shown
        self._names: dict[str, list[int]] = {}
        self._shorter: dict[str, list[int]] = {}
        self._parts: dict[str, list[int]] = {}
        for at, item in enumerate(items):
            for name in item.names:
                _add(self._names, forms(name), at)
                _add(self._shorter, _short(name), at)
                if shown:
                    _add(self._shorter, _openings(name), at)
                    _add(self._parts, parts(name), at)
        for way in LAST_SONG if shown and items else ():
            self._shorter.setdefault(way, [len(items) - 1])

    def names(self) -> Iterable[str]:
        """Every way to say one by its name."""
        return dict.fromkeys((*self._names, *self._shorter))

    def parts(self) -> Iterable[str]:
        """Every part of a name that one can be picked out by."""
        return self._parts

    def find(self, words: str) -> tuple[int, ...] | None:
        """Where in `items` the things are that the words may mean, by the most exact way to say
        them: by name, by place, by the start of a name, by a part of one. Empty for a place with
        nothing in it; None when they mean nothing here."""
        said, bare = tidy(words), plain(words)
        if at := self._names.get(said) or self._names.get(bare):
            return tuple(at)
        if self.shown and (place := PLACES.get(said)) is not None:
            place = len(self.items) - 1 if place < 0 else place
            return (place,) if 0 <= place < len(self.items) else ()
        at = self._shorter.get(bare) or self._parts.get(bare)
        return tuple(at) if at else None


def _add(ways: dict[str, list[int]], names: Iterable[str], at: int) -> None:
    for name in names:
        found = ways.setdefault(name, [])
        if at not in found:
            found.append(at)


def lengths(seconds: float) -> tuple[str, ...]:
    """The ways to say how long something lasts before its name: "twelve minute", "half hour"."""
    whole = round(seconds)
    said = [formatting.duration(whole * 1000)]
    for size, unit in ((3600, "hour"), (60, "minute"), (1, "second")):
        count, rest = divmod(whole, size)
        if rest == 0 and 0 < count < 100:
            said.append(f"{formatting.number_words(count)} {unit}s")
            said += [unit] if count == 1 else []
        elif rest * 2 == size and count < 2:
            said.append(f"{unit} and a half" if count else f"half {unit}")
    return tuple(dict.fromkeys(way for s in said for way in (s, _SINGULAR.sub(r"\1", s))))


def aloud(names: Sequence[str], most_words: int = ALOUD_WORDS) -> tuple[str, ...] | None:
    """What to call each of several things in a question: the main part of its name, where that
    tells them apart. None when their names do not, or one has more words than `most_words`."""
    whole = tuple(" ".join(name.split()) for name in names)
    for said in (tuple(_main(name) or name for name in whole), whole):
        if len({plain(name) for name in said}) == len(said):
            return said if all(len(n.split()) <= most_words for n in said) else None
    return None


def choices(items: Sequence[tuple[Sequence[str], str]], places: Sequence[int]) -> dict[str, str]:
    """The answers to "which one?", to the value each gives: a thing's names, then its place.
    A way to say two of them is the first one's."""
    ways: dict[str, str] = {}
    for names, value in items:
        for name in names:
            for form in forms(name):
                ways.setdefault(form, value)
    by_place = {place: value for (_names, value), place in zip(items, places, strict=True)}
    last = max(places, default=0)
    for words, place in PLACES.items():
        value = by_place.get(last if place < 0 else place)
        if value is not None:
            ways.setdefault(words, value)
    return ways


__all__ = [
    "ALOUD_WORDS",
    "PLACES",
    "SCREENS",
    "Things",
    "aloud",
    "choices",
    "forms",
    "lengths",
    "parts",
    "plain",
    "tidy",
]
