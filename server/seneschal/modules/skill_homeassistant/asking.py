"""How a request is put to Home Assistant, and when it is not.

Home Assistant has sentences for what it can do. Where none fits a request in English, it tries a
looser matcher, which passes over a few words it does not know and acts on the rest: "don't unlock
the front door" unlocks it, "turn on the lights at seven" turns them on now, and "should I open the
garage door" opens it. It does not say which words those were.

So every word has to be accounted for, here or by a sentence of Home Assistant's. The words of
each language are in `asking.json`:

- `known`: what the looser matcher makes proper sense of. A request of nothing else is `plain`.
- `leave_out` and `instead`: words that change nothing, and what to say for a request that Home
  Assistant has other words for ("in half an hour"). `or`: what else it may go by there.
- `doubts`: words that change what is wanted, and so what to say of a request that none of its
  sentences covers.
- `misread`: what it has a sentence for that means something else: "who is the king" asks nothing
  about who is where.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import cache
from importlib import resources
from typing import Any

from seneschal.api import without_politeness

#: A longer request than this is no sentence for a device; it is only asked about as it was said.
MAX_REQUEST = 300
#: How alike a misheard word and one of a name must be ("kitchin"), from 0 to 1.
ALIKE = 0.76
#: Shorter words are too easily like another.
_ALIKE_LETTERS = 4
#: How many ways to try for what a part of a request leaves out.
_IN_FULL = 10
#: More words than this are not a name that was said.
_NAME_WORDS = 4
#: Home Assistant takes no more minutes than this at once.
_MOST_MINUTES = 100

_WORD = re.compile(r"%|[^\W_]+(?:'[^\W_]+)*")
_GAPS = re.compile(r"\s+")
_ENDS = ' \t\n.,;:!?"“”'


#: The doubts that hold for all of a request when one part of it raises them, or is them: "turn off
#: the lights and the fan at ten", "tomorrow morning, turn on the heating". They have a reply only
#: for a request about the home: "meet me at seven" is none.
OF_ALL = frozenset({"later", "rule", "except", "amount"})


@dataclass(frozen=True)
class Doubt:
    """Why a request must not be left to the looser matcher: what the words are about."""

    #: Empty when there is nothing to say of it but that it was not understood.
    kind: str
    #: What has to be a request of its own for the reply to fit: "turn it off" of "don't turn it
    #: off".
    rest: str | None = None


@dataclass(frozen=True)
class InFull:
    """What a part of a request may be short for."""

    #: The ways to put it, in the order to try, each with what it is in full as it was said. The
    #: first that Home Assistant has a sentence for is meant.
    tries: Mapping[str, str]
    #: What it is when Home Assistant has a sentence for none.
    likely: str


def _tidy(text: str) -> str:
    return _GAPS.sub(" ", text.replace("\u2019", "'")).strip(_ENDS)


def words(text: str) -> list[str]:
    return _WORD.findall(text.replace("\u2019", "'").casefold())


class Asking:
    """The ways to ask Home Assistant in one language."""

    def __init__(self, language: str, data: Mapping[str, Any]) -> None:
        def pattern(name: str) -> re.Pattern[str]:
            return re.compile(data[name], re.IGNORECASE)

        self._language = language
        self._known = frozenset(w for some in data["known"].values() for w in some.split())
        #: What says that a request is about the home.
        self._home = frozenset(
            w for name in ("doing", "things") for w in data["known"][name].split()
        )
        self._doing = frozenset(data["known"]["doing"].split())
        self._starts = self._doing | frozenset(data["starts"].split())
        self._things = frozenset(data["things"].split())
        self._nameless = frozenset(data["nameless"].split())
        self._about = frozenset(data["about"].split())
        #: Home Assistant's intents for its own Shopping List integration, and how to ask the
        #: same of any other `{list}`.
        self.lists: Mapping[str, str] = data["lists"]
        #: Words in the name of a list that things to buy go on.
        self.shopping = frozenset(data["shopping"].split())
        #: What to call several of a kind of device, by Home Assistant's name for it or by its
        #: own.
        self.kinds: Mapping[str, str] = data["kinds"]
        #: Replies of Home Assistant's that say nothing of what went wrong.
        self.says_nothing = frozenset(s.casefold() for s in data["says_nothing"])
        out = data["leave_out"]
        self._before = re.compile(out["before"], re.IGNORECASE)
        self._anywhere = re.compile(
            rf"[ ,]*(?<![\w'])(?:{'|'.join(out['anywhere'])})(?![\w'])", re.IGNORECASE
        )
        self._after = re.compile(rf"[ ,]+(?:{'|'.join(out['after'])})$", re.IGNORECASE)
        self._instead = [(re.compile(said, re.I), words) for said, words in data["instead"]]
        self._or = [(re.compile(said, re.I), words) for said, words in data["or"]]
        self._minutes = re.compile(data["minutes"]["said"], re.IGNORECASE)
        self._hours: str = data["minutes"]["instead"]
        self._doubts = [(kind, re.compile(said, re.I)) for kind, said in data["doubts"]]
        self._misread = pattern("misread")
        self._moves = pattern("moves")
        self._leave = pattern("leave")
        self._question = pattern("question")
        self._and = pattern("and")

    # What to ask.

    def bare(self, text: str) -> str:
        """The request without the words that change nothing."""
        rest = _tidy(text)
        while True:
            shorter = without_politeness(rest, self._language)
            shorter = self._anywhere.sub("", self._before.sub("", _tidy(shorter)))
            shorter = _tidy(self._after.sub("", _tidy(shorter)))
            if shorter == rest or not shorter:
                return rest
            rest = shorter

    def ways(self, text: str) -> tuple[str, ...]:
        """What to ask for, in the order to try: what was said, without what changes nothing, as
        Home Assistant says it, and what else it may go by. The first it has a sentence for is
        meant."""
        if len(text) > MAX_REQUEST or self._asks_leave(text):
            return (text,)
        bare, other = self._reworded(text)
        ways = {_tidy(text).casefold(): text}
        for way in (bare, other, *(said.sub(instead, other) for said, instead in self._or)):
            ways.setdefault(way.casefold(), way)
        return tuple(ways.values())

    def _reworded(self, text: str) -> tuple[str, str]:
        """A request without what changes nothing, and the same as Home Assistant says it."""
        bare = other = self.bare(text)
        for said, instead in self._instead:
            other = _tidy(said.sub(instead, other))
        return bare, self._minutes.sub(self._in_hours, other)

    def _in_hours(self, said: re.Match[str]) -> str:
        """A time that is too many minutes for Home Assistant: it takes up to 100."""
        hours, minutes = divmod(int(said[1]), 60)
        if int(said[1]) <= _MOST_MINUTES or not minutes:
            return said[0] if minutes else self._hours.split(" and ")[0].format(hours=hours)
        return self._hours.format(hours=hours, minutes=minutes)

    def parts(self, text: str) -> tuple[str, ...]:
        """The requests in one that has several: "lock the door and turn off the lights"."""
        return tuple(p for p in (_tidy(p) for p in self._and.split(self.bare(text))) if p)

    def in_full(self, part: str, before: str | None, last: str) -> InFull:
        """What a part of a request may be short for. It leaves out what the one `before` it began
        with ("turn off the kitchen lights and the hall lights") or, as the first, what the `last`
        ends with ("turn on the kitchen and hall lights").

        Home Assistant has a sentence for more than is meant: "the kitchen" alone is one where a
        speaker is called that, and so is "turn off the kitchen the hall lights"."""
        said, spoken = part.split(), words(part)
        own = {way: part for way in self.ways(part)}
        thing = not self._things.isdisjoint(spoken)
        likely = part
        if before:
            head = before.split()
            cuts = range(1, len(head))
            # A part with a thing of its own lacks only what to do; "the hall", all before it.
            longer = [" ".join((*head[:n], *said)) for n in (cuts if thing else reversed(cuts))]
            whole = spoken[:1] != [] and (spoken[0] in self._doing or self.asks(part))
            if not whole:
                does = next((n for n, w in enumerate(words(before)) if w not in self._starts), 0)
                likely = " ".join((*head[:does], *said))
        else:
            tail = last.split()
            at = next((n for n, w in enumerate(tail) if w.casefold() in self._things), 0)
            cuts = [n for n in (at, *range(len(tail) - 1, 0, -1)) if n]
            longer = [" ".join((*said, *tail[n:])) for n in dict.fromkeys(cuts)]
            whole = thing or not at
            likely = part if whole else longer[0]
        more = {way: text for text in reversed(longer[:_IN_FULL]) for way in self._reworded(text)}
        more = dict(reversed(more.items()))
        return InFull(own | more if whole else more | own, likely)

    # What must not be left to it.

    def plain(self, text: str, places: frozenset[str]) -> bool:
        """Whether there is nothing in a request that Home Assistant could pass over: one thing,
        in words that it knows and those of its rooms and floors."""
        if len(text) > MAX_REQUEST:
            return False
        return (
            all(way.casefold() == _tidy(text).casefold() for way in self._reworded(text))
            and len(self.parts(text)) == 1
            and not self.misread(text)
            and self.doubt(text) is None
            and not self.unplaced(text, places)
        )

    def doubt(self, text: str) -> Doubt | None:
        """What the words of a request that no sentence covers are about, or None when they are
        nothing out of the ordinary."""
        if self._asks_leave(text):
            return Doubt("question")
        bare = self.bare(text)
        for kind, said in self._doubts:
            if found := said.search(bare):
                about_home = kind not in OF_ALL or not self._home.isdisjoint(words(bare))
                return Doubt(kind if about_home else "", found.groupdict().get("rest"))
        return None

    def misread(self, text: str) -> bool:
        """Whether it means something else than what Home Assistant would make of it."""
        return self._asks_leave(text) or self._misread.search(self.bare(text)) is not None

    def moves(self, text: str) -> bool:
        """Whether it is about a lock or a door, which a word heard wrongly must not move."""
        return self._moves.search(text) is not None

    def _asks_leave(self, text: str) -> bool:
        """Whether it asks if a door may be opened. With a light "can I" is mere politeness, and
        left out with the rest of it: "excuse me, can I turn on the lights"."""
        said, bare = _tidy(text), self.bare(text)
        left = self._leave.search(bare)
        asked = left.start() == 0 if left else self._leave.search(said) is not None
        return asked and self.moves(said)

    def unplaced(self, text: str, names: frozenset[str], *, like: bool = False) -> tuple[str, ...]:
        """The words of a request that are neither known nor in these names; with `like`, nor
        close to one that is."""
        left = [w for w in words(self.bare(text)) if not (w in self._known or w.isdecimal())]
        near = [n for n in names if len(n) >= _ALIKE_LETTERS] if like else []
        return tuple(w for w in left if w not in names and not any(_alike(w, n) for n in near))

    # What to say of it.

    def asks(self, text: str) -> bool:
        """Whether it is a question."""
        return self._question.search(_tidy(text)) is not None

    def name(self, text: str, left: Sequence[str]) -> str | None:
        """The name that the words left over are, as it was said: "reeding lamp"; None when they
        look like none."""
        bare = self.bare(text)
        said = [(m.group(), m.start(), m.end()) for m in _WORD.finditer(bare)]
        low = [w.casefold() for w, _, _ in said]
        first = next((n for n, w in enumerate(low) if w in left), None)
        if first is None or first == 0:
            return None  # it begins with what is to be done
        last = first
        while first > 1 and not (low[first - 1] in self._known or low[first - 1].isdecimal()):
            first -= 1  # "outside" of "the outside sensor" is in the name of another
        while last + 1 < len(low) and (low[last + 1] in left or low[last + 1] == "of"):
            last += 1
        while last > first and low[last] == "of":
            last -= 1
        if last + 1 < len(low) and low[last + 1] in self._things:
            last += 1
        name, before = bare[said[first][1] : said[last][2]], low[:first]
        rest = {*before, *low[last + 1 :]}
        if (
            self.nameless(name)
            or before[-1] in self._things
            or before[-1] in {"a", "an", "some", "any"}
            or (self.asks(bare) and not rest & self._about)
        ):
            return None
        return name

    def nameless(self, text: str) -> bool:
        """Whether some words cannot be a name, such as "on the" or "up the heating"."""
        said = words(text)
        if said[:1] in (["the"], ["my"], ["our"]):
            said = said[1:]
        return not 0 < len(said) <= _NAME_WORDS or not self._nameless.isdisjoint(said)


def _alike(one: str, other: str) -> bool:
    if len(one) < _ALIKE_LETTERS or abs(len(one) - len(other)) > len(one) // 2:
        return False
    match = SequenceMatcher(None, one, other, autojunk=False)
    return match.quick_ratio() >= ALIKE and match.ratio() >= ALIKE


@cache
def _data() -> dict[str, dict[str, Any]]:
    return json.loads((resources.files(__package__ or "") / "asking.json").read_text("utf-8"))


@cache
def asking(language: str) -> Asking | None:
    """How to ask in a language; None where a request is only ever put as it was said: Home
    Assistant's looser matcher knows English alone."""
    name = language.replace("_", "-").split("-")[0].lower()
    data = _data().get(name)
    return None if data is None else Asking(name, data)


__all__ = ["OF_ALL", "Asking", "Doubt", "asking", "words"]
