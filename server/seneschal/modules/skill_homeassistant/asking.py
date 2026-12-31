"""How a request is put to Home Assistant, and when it is not.

Home Assistant has sentences for what it can do. Where none fits a request in English, it tries a
looser matcher, which passes over a few words it does not know and acts on the rest: "don't unlock
the front door" unlocks it, "turn on the lights at seven" turns them on now, and "should I open the
garage door" opens it. It does not say which words those were.

So every word has to be accounted for, here or by a sentence of Home Assistant's, and there can be
only one thing to do, which comes first. The words of each language are in `asking.json`:

- `known`: what the looser matcher makes proper sense of. A request of nothing else is `plain`.
- `leave_out` and `instead`: words that change nothing, and what to say for a request that Home
  Assistant has other words for ("in half an hour"). `or`: what else it may go by there.
- `doubts`: words that change what is wanted, and so what to say of a request that none of its
  sentences covers.
- `order`: something to do, so that a second one is noticed.
- `delay`, `unfinished`, `about_whom` and `takes_back`: what a part of a request says of the others.
- `misread`: what it has a sentence for that means something else: "who is the king" asks nothing
  about who is where, and nothing called "it" goes on a list.
"""

from __future__ import annotations

import itertools
import json
import re
from collections.abc import Collection, Iterator, Mapping, Sequence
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
        self._small = frozenset(data["known"]["small"].split())
        #: What says that a request is about the home.
        self._home = frozenset(
            w for name in ("doing", "things") for w in data["known"][name].split()
        )
        self._doing = frozenset(data["known"]["doing"].split())
        self._starts = self._doing | frozenset(data["starts"].split())
        self._things = frozenset(data["things"].split())
        self._of_a_place = frozenset(data["of_a_place"].split())
        self._numbers = frozenset(data["known"]["numbers"].split())
        self._ways_to = frozenset(data["ways_to"].split())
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
        #: And those that several things would do, when none was named.
        self.says_which = frozenset(s.casefold() for s in data["says_which"])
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
        self._passed_over = pattern("passed_over")
        self._moves = pattern("moves")
        self._order = pattern("order")
        self._leave = pattern("leave")
        self._question = pattern("question")
        self._about_whom = pattern("about_whom")
        self._and = pattern("and")
        self._delay = pattern("delay")
        self._unfinished = pattern("unfinished")
        self._takes_back = pattern("takes_back")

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
        """The requests in one that has several: "lock the door and turn off the lights". What
        follows a question about somebody is more of it: "did you turn off the lights and lock the
        door"."""
        bare = self.bare(text)
        first, *more = [_tidy(bare[slice(*span)]) for span in self._spans(bare)] or [bare]
        if (asked := self._about_whom.match(first)) is not None:
            more = [f"{asked[0]} {part}" if self._does(part) else part for part in more]
        return (first, *more)

    def _spans(self, bare: str) -> list[tuple[int, int]]:
        """Where they are. What is set apart but says nothing alone belongs to what comes after it:
        "in ten minutes, turn off the lights", "don't, open the door"; a time at the end, to what
        came before."""
        gaps = [m.span() for m in self._and.finditer(bare)]
        starts, ends = [0, *(end for _, end in gaps)], [*(start for start, _ in gaps), len(bare)]
        spans = [(s, e) for s, e in zip(starts, ends, strict=True) if _tidy(bare[s:e])]
        for n in range(len(spans) - 1, -1, -1):
            said, first = _tidy(bare[slice(*spans[n])]), min(n, len(spans) - 2)
            if len(spans) > 1 and (
                self._delay.search(said) or (n == first and self._unfinished.search(said))
            ):
                spans[first : first + 2] = [(spans[first][0], spans[first + 1][1])]
        return spans

    def takes_back(self, part: str) -> bool:
        """Whether a part of a request takes back what comes before it: "open the door, no"."""
        return self._takes_back.search(part) is not None

    def _does(self, part: str) -> bool:
        """Whether a part begins with what is done, or was."""
        first = next(iter(words(part)), "")
        return first in self._doing or first.endswith("ed")

    def together(self, text: str, first: int) -> Iterator[tuple[str, int]]:
        """A part of a request with more and more of those after it, and how many these are: "add
        eggs and flour to the shopping list". None when it has the word for a thing, such as
        "list", and so may well be all of one."""
        bare = self.bare(text)
        spans = self._spans(bare)
        if self._things.isdisjoint(words(bare[slice(*spans[first])])):
            for end in range(first + 1, len(spans)):
                yield _tidy(bare[spans[first][0] : spans[end][1]]), end + 1 - first

    def shared(self, parts: Sequence[str]) -> str:
        """The part after the first of these that may end with what that leaves out: "hall lights"
        of "the kitchen and hall lights", "ten minutes" of "five and ten minutes". Empty when
        another request begins before it, and for "eggs and flour to the shopping list": Home
        Assistant adds those together."""
        for part in itertools.takewhile(lambda part: not self._starts_one(part), parts[1:]):
            spoken = words(part)
            if self._is_amount(spoken) or not self._things.isdisjoint(spoken):
                return part
        return ""

    def _is_amount(self, spoken: Sequence[str]) -> bool:
        """Whether some words are a number of something, such as "ten minutes"."""
        numbers = [self._is_number(word) for word in spoken]
        return numbers[:1] == [True] and not all(numbers)

    def _is_number(self, word: str) -> bool:
        return word in self._numbers or word.isdecimal()

    def _starts_one(self, part: str) -> bool:
        """Whether a request begins with a part: with what is to be done, or a question."""
        return next(iter(words(part)), "") in self._doing or self.asks(part)

    def in_full(self, part: str, before: str | None, last: str) -> InFull:
        """What a part of a request may be short for. It leaves out what the one `before` it began
        with ("turn off the kitchen lights and the hall lights"), what the `last` ends with ("turn
        on the kitchen and hall lights"), or both, as the hall of "the kitchen, hall and study
        lights" and the ten of "a timer for five, ten and fifteen minutes".

        Home Assistant has a sentence for more than is meant: "the kitchen" alone is one where a
        speaker is called that, and so is "turn off the kitchen the hall lights"."""
        said, spoken = part.split(), words(part)
        own = {way: part for way in self.ways(part)}
        thing = not self._things.isdisjoint(spoken)
        tail, end = last.split(), last.casefold().split()
        amount = self._is_amount(end)
        shares = (not self._is_number(w) if amount else w in self._things for w in end)
        at = next((n for n, shared in enumerate(shares) if shared), 0)
        if before and not self._starts_one(part):
            head = before.split()
            cuts = range(1, len(head))
            # A part with a thing of its own lacks only what to do; "the hall", all before it.
            longer = [" ".join((*head[:n], *said)) for n in (cuts if thing else reversed(cuts))]
            whole, likely = False, " ".join((*self._doing_in(before), *said))
            if at and not thing:
                likely = " ".join((likely, *tail[at:]))
                ended = [" ".join((way, *tail[at:])) for way in longer if amount]
                longer = [likely, *ended, *longer]
        else:
            cuts = [n for n in (at, *range(len(tail) - 1, 0, -1)) if n]
            longer = [" ".join((*said, *tail[n:])) for n in dict.fromkeys(cuts)]
            whole = thing or amount or not at
            likely = part if whole else longer[0]
        more = {way: text for text in reversed(longer[:_IN_FULL]) for way in self._reworded(text)}
        more = dict(reversed(more.items()))
        return InFull(own | more if whole else more | own, likely)

    def _doing_in(self, request: str) -> list[str]:
        """The words of a request for what is to be done, such as "turn off", or for what is asked,
        such as "is". Some requests have these only in Home Assistant's words: "kill the lights"."""
        if not self._starts_one(request):
            request = self._reworded(request)[1]
        said = request.split()
        if self.asks(request):
            return said[:1]
        return said[: next((n for n, w in enumerate(words(request)) if w not in self._starts), 0)]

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
            and not self.only_a_number(text)
            and not self.passed_over(text)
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
        if self._unfinished.search(bare):
            return Doubt("")
        return Doubt("several" if self.begins(bare) else "") if self._goes_on(bare) else None

    def _goes_on(self, bare: str) -> bool:
        """Whether there is something to do after what a request begins with: "cancel open the
        door", "turn on the lights turn off the fan"."""
        if self._order.search(bare, 1):
            return True
        *spoken, last = words(bare) or [""]
        if self.asks(bare) or not self.moves(bare):
            return False
        # For a lock or a door, every word for something to do counts. It may end with one: "set
        # the garage door to open", "garage door open".
        after = spoken[1:] if self.moves(last) else [*spoken[1:], last]
        return any(word in self._doing for word in after)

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

    def of_a_place(self, text: str) -> bool:
        """Whether it is about something that each place has, such as the weather."""
        return not self._of_a_place.isdisjoint(words(text))

    def unplaced(
        self, text: str, names: frozenset[str], *, like: Collection[str] = ()
    ) -> tuple[str, ...]:
        """The words of a request that are neither known nor in these names, nor close to one of
        those that are `like`."""
        left = [w for w in words(self.bare(text)) if not (w in self._known or w.isdecimal())]
        near = [n for n in like if len(n) >= _ALIKE_LETTERS]
        return tuple(w for w in left if w not in names and not any(_alike(w, n) for n in near))

    def only_a_number(self, text: str) -> bool:
        """Whether a request has a number, but nothing that says of what: "set it to nine". "Turn it
        down to three" does, by the way that it is to go."""
        spoken = words(self.bare(text))
        rest = [w for w in spoken if not (w in self._numbers or w.isdecimal())]
        known = (self._small | self._doing) - self._ways_to
        return len(rest) < len(spoken) and known.issuperset(rest)

    def passed_over(self, text: str) -> bool:
        """Whether it asks for something of a thing that the looser matcher leaves out: to "what's
        the humidity in the kitchen" it says whether the speaker there plays."""
        return self._passed_over.search(self.bare(text)) is not None

    # What to say of it.

    def asks(self, text: str) -> bool:
        """Whether it is a question."""
        return self._question.search(_tidy(text)) is not None

    def begins(self, text: str) -> bool:
        """Whether it begins as a request does: with what is to be done to something, or a
        question. That may only be so in Home Assistant's words: "kill the lights"."""
        return any(len(words(way)) > 1 and self._starts_one(way) for way in self._reworded(text))

    def of_a_home(self, text: str) -> bool:
        """Whether it is about something in a home, whatever that is called: it has the word for a
        kind of thing, such as "lamp", or begins with "turn on" or the like."""
        spoken = words(self.bare(text))
        switches = spoken[0:1] != [] and spoken[0] in self._doing
        named = len(spoken) > 2 and spoken[1] in self._starts - self._doing
        return (switches and named) or not self._things.isdisjoint(spoken)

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
