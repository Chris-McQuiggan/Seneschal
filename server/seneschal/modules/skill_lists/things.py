"""What people put on a list, as they say it and as it stands there: "two pints of milk, some eggs
and a loaf of bread" is three things, "the eggs" are the "Free-range eggs", and "salt and pepper"
is one thing (docs/modules/skill-lists.md)."""

from __future__ import annotations

import itertools
import json
import re
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import IntEnum
from functools import cache, cached_property
from importlib import resources
from typing import Any, cast

from seneschal.api.amounts import in_full
from seneschal.api.formatting import number_words
from seneschal.api.names import alike, forms, joined, same, words

#: The most words of a thing that somebody needs, without saying that it is for a list.
LONGEST = 5

#: What stands between two things.
_BETWEEN = re.compile(
    r"\s*[,;]\s*(?:(?:and|plus|also|then)\s+)*|\s+(?:and also|and then|as well as|and|plus)\s+"
    r"|(?<=\w\w)\.\s+(?:(?:and|also|then)\s+)*",
    re.IGNORECASE,
)
#: In a question: "do we need milk or eggs?" is about both.
_EITHER = re.compile(r"\s+or\s+", re.IGNORECASE)
#: Where what a thing is, is said: after that comes what it is for, or how it is to be.
_ABOUT = re.compile(
    "\\s*[,;(\u2013\u2014]|\\s-\\s|\\s(?:for|from|with|without|in|to|at|on|by)\\s", re.IGNORECASE
)
_FRACTION = "[\u00bc-\u00be\u2150-\u215e]"
_DIGITS = rf"(?:\d+(?:[.,]\d+)?(?:\s?(?:{_FRACTION}|\d/\d))?|{_FRACTION}|\d/\d)"
#: Numbers in words, once the small words between their parts are gone: "hundred five".
_IN_WORDS = {
    "dozen": 12,
    **{number_words(n).replace("-", " ").replace(" and ", " "): n for n in range(1, 200)},
    **{number_words(n).replace("-", " ").replace(" and ", " ")[4:]: n for n in range(100, 200)},
}
_NUMBERS = re.compile(rf"\b(?:{'|'.join(sorted(_IN_WORDS, key=len, reverse=True))})\b")
#: What an amount is, before what it is of: "a", "half a", "a quarter of a".
_SOME = r"half(?:\s+an?)?|an?(?:\s+half)?|(?:a\s+)?quarter(?:\s+of\s+an?)?|a\s+hundred"


class Fit(IntEnum):
    """How well a thing fits what was said, the best first."""

    #: It has the same name.
    SAME = 0
    #: It is one of that kind: "Free-range eggs", said as "eggs".
    KIND = 1
    #: Its name only has that in it: "Milk chocolate", said as "milk".
    PART = 2
    #: Its name sounds like that.
    MISHEARD = 3


@dataclass(frozen=True)
class Thing:
    """Something to buy, to do or to pack."""

    #: All of it, as somebody said or wrote it.
    text: str
    #: What it is, without how much of it.
    name: str
    #: How much of it: "two pints", or "" when that was not said.
    amount: str = ""
    #: The "a" or "an" that was said before it.
    article: str = ""

    @cached_property
    def words(self) -> tuple[str, ...]:
        return words(self.name)

    @cached_property
    def what(self) -> tuple[str, ...]:
        """The words that say what it is, without what it is for: "milk" of "milk for the cat"."""
        start = _ABOUT.split(self.name, maxsplit=1)[0]
        return words(start) or self.words

    @cached_property
    def measure(self) -> tuple[str, ...]:
        """Its amount, however that is written: "two pints" is "2 pints", and "a loaf" one."""
        said = _NUMBERS.sub(_digits, " ".join(words(in_full(self.amount))))
        each = [min(forms(word), key=len) for word in said.split()]
        return tuple(word for word in each if word != "1" or len(each) == 1)

    def is_as_much(self, other: Thing) -> bool:
        return self.measure == other.measure

    def fits(self, said: Thing) -> Fit | None:
        """How well this fits what somebody said; None when it does not."""
        asked, have = said.words, self.words
        if "".join(asked) == "".join(have):
            return Fit.SAME
        if len(asked) == len(have) and all(map(same, asked, have)):
            return Fit.SAME
        if all(any(same(a, h) for h in have) for a in asked) or joined(asked, have):
            last, kind = asked[-1], self.what[-1]
            return Fit.KIND if same(last, kind) or last.endswith(kind) else Fit.PART
        return Fit.MISHEARD if all(any(alike(a, h) for h in have) for a in asked) else None


def _digits(number: re.Match[str]) -> str:
    return str(_IN_WORDS[number[0]])


@dataclass(frozen=True)
class Words:
    """What there is to know of a language's things (`words.json`)."""

    data: Mapping[str, Any]
    #: More things with an "and" in them, which the administrator has.
    more: Collection[str] = ()
    _numbers: str = field(init=False)

    def __post_init__(self) -> None:
        numbers = "|".join(self._of("numbers"))
        whole = rf"(?:{numbers})(?:[\s-](?:and\s+)?(?:{numbers}))*"
        half = r"(?:\s+and\s+(?:an?|one|three)\s+(?:half|quarters?|thirds?))?"
        object.__setattr__(self, "_numbers", rf"(?:{_DIGITS}|(?:a\s+(?=hundred\b))?{whole}{half})")

    def _of(self, name: str) -> list[str]:
        """Some of the words, the longest first, for a pattern."""
        found = cast("list[str]", self.data[name])
        return [re.escape(word) for word in sorted(found, key=len, reverse=True)]

    def _is(self, name: str, word: str) -> bool:
        return not forms(word).isdisjoint(cast("list[str]", self.data[name]))

    @cached_property
    def _about(self) -> str:
        """What stands for a number, without the "a" that it may have: "couple of"."""
        return "|".join(word.removeprefix("a\\ ") for word in self._of("about"))

    @cached_property
    def _amounts(self) -> str:
        """What an amount is of, after a number or "a": "pints of", "400g tins of"."""
        sizes, units = "|".join(self._of("sizes")), "|".join(self._of("units"))
        unit = rf"(?:(?:{sizes})[\s-]+)*(?:{units})\b"
        return rf"{unit}(?:\s+{unit})?(?!\s+(?:for|with|from|to)\b)"

    @cached_property
    def _before(self) -> re.Pattern[str]:
        """The small words before a thing: "some", or the "a" of "a cake", but neither that of "a
        loaf of bread" nor that of "a couple of onions"."""
        small = "|".join(self._of("before"))
        kept = rf"(?:{self._about}|hundred|half|quarter|{self._amounts})\b"
        return re.compile(rf"(?:(?:{small})\s+|an?\s+(?!{kept}))+", re.IGNORECASE)

    @cached_property
    def _after(self) -> re.Pattern[str]:
        return re.compile(rf"(?:[\s,]+(?:{'|'.join(self._of('after'))}))+$", re.IGNORECASE)

    @cached_property
    def _amount(self) -> re.Pattern[str]:
        """How much of a thing there is, at its start."""
        times = rf"(?:{self._numbers}\s*[x\u00d7]\s*)?"
        return re.compile(
            rf"(?P<amount>{times}(?:{self._numbers}|{_SOME})\s*{self._amounts}"
            rf"|(?:a\s+)?(?:{self._about})(?:\s+{self._amounts})?|{times}{self._numbers})"
            r"(?:\s+of)?\s+(?P<name>\S.*)$",
            re.IGNORECASE,
        )

    @cached_property
    def _pairs(self) -> re.Pattern[str]:
        """The things with an "and" in them, in the singular or the plural."""
        pairs = {" ".join(p.casefold().split()) for p in (*self.data["one_thing"], *self.more)}
        some = "|".join(map(re.escape, sorted(filter(None, pairs), key=len, reverse=True)))
        return re.compile(rf"\b(?:{some})(?:e?s|['\u2019]s)?\b(?!-)", re.IGNORECASE)

    @cached_property
    def _one_number(self) -> re.Pattern[str]:
        """An "and" within a number: "two and a half", "a hundred and five"."""
        numbers = "|".join(self._of("numbers"))
        return re.compile(
            rf"\bhundred\s+and\s+(?:{numbers})\b"
            rf"|\b(?:{numbers}|\d+)\s+and\s+(?:an?|one|three)\s+(?:half|quarters?|thirds?)\b",
            re.IGNORECASE,
        )

    @cached_property
    def _others(self) -> Mapping[tuple[str, ...], int]:
        """Which of the things with several names each of these is."""
        groups = cast("list[list[str]]", self.data["alike"])
        return {self._one(words(name)): n for n, group in enumerate(groups) for name in group}

    @staticmethod
    def _one(name: Sequence[str]) -> tuple[str, ...]:
        """A name's words with its last one in the singular."""
        return (*name[:-1], min(forms(name[-1]), key=len)) if name else ()

    # What was said.

    def thing(self, text: str) -> Thing:
        """A thing as it is said or written, with how much of it there is told apart."""
        text = " ".join(text.split())
        if (found := self._amount.match(text)) is None or not words(found["name"]):
            return Thing(text, text)
        return Thing(text, found["name"], found["amount"])

    def fit(self, said: Thing, on: Thing) -> Fit | None:
        """How well a thing on a list fits what somebody said, which may have another name."""
        whole = Thing(on.text, on.text) if on.amount else on  # "two letters to post" is a task
        fit = min((f for one in (on, whole) if (f := one.fits(said)) is not None), default=None)
        if fit is None or fit > Fit.KIND:
            known = self._others.get(self._one(said.words))
            if known is not None and known == self._others.get(self._one(on.what)):
                return Fit.KIND
        return fit

    def is_enough(self, said: Thing, on: Thing) -> bool:
        """Whether what is on a list is what somebody wants there: the same thing, by whatever name,
        or one that only says more closely which, as "free-range eggs" do for "eggs"."""
        fit = self.fit(said, on)
        if fit is not Fit.KIND:
            return fit is Fit.SAME
        if (known := self._others.get(self._one(said.words))) is not None:
            return known == self._others.get(self._one(on.words))
        more = [word for word in on.words if not any(same(one, word) for one in said.words)]
        return bool(more) and all(word in self.data["usual"] for word in more)

    def bare(self, text: str) -> str:
        """A thing without the small words around it: "some eggs too" are "eggs". Empty when it is
        nothing but those."""
        text = self._after.sub("", " ".join(text.split()).strip(" ,.;:!?"))
        if (small := self._before.match(text)) is not None:
            another = re.search(r"\banother\s+$", small[0], re.IGNORECASE)
            text = text[small.end() :]
            if another is not None and re.match(self._amounts, text, re.IGNORECASE):
                text = f"a {text}"
        small_ones = {*self.data["before"], *self.data["after"], "a", "an"}
        return "" if text.casefold() in small_ones else text

    def _to_get(self, text: str) -> Thing:
        """A thing without the small words before it, and without that it is to be bought: "buy a
        cake"."""
        whole = self.bare(text)
        buying = rf"^(?:{'|'.join(self._of('buying'))})\s+(?=\S)"
        rest = re.sub(buying, "", whole, flags=re.IGNORECASE)
        part = self.bare(rest) or whole
        before = re.search(rf"(?<!\S)(an?)\s+{re.escape(part)}\b", text, re.IGNORECASE)
        thing = self.thing(part)
        return replace(thing, article=before[1].lower()) if before is not None else thing

    def _spans(self, text: str) -> Iterator[tuple[int, int]]:
        """Where the things in a text may be, with what is one kept together."""
        whole = [m.span() for some in (self._pairs, self._one_number) for m in some.finditer(text)]
        at = 0
        for gap in _BETWEEN.finditer(text):
            if any(start < gap.start() and gap.end() < end for start, end in whole):
                continue
            yield at, gap.start()
            at = gap.end()
        yield at, len(text)

    def either(self, text: str) -> list[Thing]:
        """The things in a question about them, or that there is none of: "milk or eggs" are two."""
        return self.each(_EITHER.sub(", ", text))

    def each(self, text: str) -> list[Thing]:
        """The things in what somebody said, to buy or to pack."""
        parts = [self._to_get(text[start:end]) for start, end in self._spans(text)]
        parts = [part for part in parts if words(part.text)]
        for at in range(len(parts) - 2, -1, -1):  # "red and white onions"
            first, *others = parts[at].text.split()
            if others or not self._is("describing", first.casefold()):
                continue
            after = parts[at + 1].name.split()
            rest = [w for n, w in enumerate(after) if n or not self._is("describing", w.casefold())]
            if rest and len(rest) < len(after):
                parts[at] = self.thing(f"{first} {' '.join(rest)}")
        return list({(thing.words, thing.measure): thing for thing in parts}.values())

    def tasks(self, text: str) -> list[Thing]:
        """The tasks in it: one goes on until another begins with what is to be done, as in "ring
        the plumber and book the dentist". "Buy milk and eggs" is one, and so is "wash and iron the
        shirts"; but mere "milk and eggs" are two, as they are on a shopping list."""
        things = self.each(text)
        if all(map(self.is_goods, things)) and not self._is_doing(self.bare(text).split(" ")[0]):
            return [replace(thing, name=thing.text, amount="") for thing in things]
        having = re.compile(rf"^(?:{'|'.join(self._of('having'))})\s+(?=\S)", re.IGNORECASE)
        parts: list[str] = []
        spans, begun = [*self._spans(text)], 0
        for (_, end), (start, _) in itertools.pairwise(spans):
            rest = having.sub("", text[start:]).split()
            if len(rest) > 1 and self._is_doing(rest[0]) and len(words(text[begun:end])) > 1:
                parts.append(text[begun:end])
                begun = start
        parts.append(text[begun:])
        found = [having.sub("", self.bare(each)) for each in parts]
        if len(found) == 1 and found[0] and not self._is_doing(found[0].split()[0]):  # "a haircut"
            thing = self._to_get(text)
            return [replace(thing, name=thing.text, amount="")]
        return [Thing(part, part) for part in dict.fromkeys(found) if words(part)]

    def _is_doing(self, word: str) -> bool:
        return word.casefold() in self.data["tasks"]

    # What stands on a list.

    def as_written(self, text: str) -> str:
        """A thing as it is to stand on a list: with a capital, unless it has one of its own, as
        "iPhone charger" does."""
        first = text.split(maxsplit=1)[0] if text else ""
        return text if first[1:] != first[1:].lower() else text[:1].upper() + text[1:]

    def as_said(self, text: str, *, title: bool = False) -> str:
        """A thing as it is said within a sentence: with its amount in full, and without the
        capital that a list gives to everything. A name keeps its own: "Heinz ketchup", "Rice
        Krispies", and with `title` also "Mealie weekly Shop"; but "ring Sam"."""
        text = in_full(text)
        first, *rest = text.split() or [""]
        own = first.casefold().replace("\u2019", "'")
        capitals = [word for word in (rest if title else rest[:1]) if word[:1].isupper()]
        if (
            own in self.data["names"]
            or own.endswith("'s")
            or first[1:] != first[1:].lower()
            or (capitals and (title or not self._is_doing(first)))
        ):
            return text
        return text[:1].lower() + text[1:]

    def named(self, things: Iterable[Thing], text: str = "") -> tuple[str, ...]:
        """What somebody said, as it is said back to them: "an apple pie", with its "an", and "the
        tent" where the `text` has it so."""

        def article(thing: Thing) -> str:
            pointed = re.search(rf"\bthe\s+{re.escape(thing.text)}(?!\w)", text, re.IGNORECASE)
            return thing.article or ("the" if pointed else "")

        said = (f"{article(thing)} {self.as_said(thing.text)}" for thing in things)
        return tuple(dict.fromkeys(name.lstrip() for name in said))

    def did(self, text: str) -> list[Thing]:
        """What somebody says that they have done, as it may stand on a list: "paid the rent" is
        "pay the rent"."""
        when = rf"(?:[\s,]+(?:{'|'.join(self._of('when'))}))+$"
        first, _, rest = re.sub(when, "", self.bare(text), flags=re.IGNORECASE).partition(" ")
        first = first.casefold()
        ways = [first]
        if (irregular := self.data["did"].get(first)) is not None:
            ways.append(irregular)
        if first.endswith("ed") and len(first) > 4:
            stem = first[:-2]
            ways += [stem, f"{stem}e"]
            if stem.endswith("i"):
                ways.append(f"{stem[:-1]}y")
            if stem[-1:] == stem[-2:-1]:
                ways.append(stem[:-1])
        ways.sort(key=lambda way: not self._is_doing(way))
        return [Thing(way, way) for one in ways if (way := f"{one} {rest}".strip())]

    # What is to be bought, though nobody said that it is for a list.

    def may_be_bought(self, things: Sequence[Thing]) -> bool:
        """Whether what somebody says they need can be for a list at all: "bread", but not "help",
        "you" or "more light"."""
        danger, little = {*self.data["danger"]}, {*self.data["little"]}
        for thing in things:
            said = [word.casefold().strip(".,!?'") for word in thing.name.split()]
            if len(said) > LONGEST or not danger.isdisjoint(said):
                return False
            if not little.isdisjoint((said[0], said[-1])):  # but "washing up liquid"
                return False
            kinds = (thing.what[-1], " ".join(thing.what[-2:]))
            named = self._is("goods", "-".join(thing.what[-2:]))  # "sticky notes", but not "notes"
            if not named and any(kind in self.data["never"] for kind in kinds):
                return False
            if not re.search(r"[^\W\d_]{2}", thing.name):
                return False
        return bool(things)

    def put_right(self, text: str, was: Iterable[Thing]) -> tuple[str, str] | None:
        """What is wrong and what is right in "not flour, flowers"; None when it says neither. What
        was said before tells where the one ends, as nobody hears a comma."""
        first, *said = text.split()
        if first.casefold() not in self.data["not"]:
            return None
        before = [*was]
        for n in range(1, len(said)):
            wrong = " ".join(said[:n]).strip(" ,")
            if any(self.fit(t, one) is Fit.SAME for t in self.each(wrong) for one in before):
                return wrong, " ".join(said[n:])
        return None

    def holds_another(self, text: str, *, off: bool) -> bool:
        """Whether another request begins within what is to go on a list, or to come `off` it:
        "the eggs and add milk", "milk and I've bought the eggs"."""
        begins: Mapping[str, Sequence[str]] = self.data["another"]
        parts = [text[start:end] for start, end in self._spans(text)]
        for n, part in enumerate(parts):
            some = [*begins["off" if off else "on"]]
            if n and self.is_goods(self._to_get(parts[n - 1])):
                some += begins["goods"]
            if re.match(rf"(?:{'|'.join(map(re.escape, some))})\b\s*\S", part, re.IGNORECASE):
                return True
        return False

    def is_question(self, text: str) -> bool:
        """Whether it begins as a question does: "what time is it" and "do we have milk", but
        neither "do the washing" nor "can of beans"."""
        first, second, *_ = *text.casefold().replace("\u2019", "'").split(), "", ""
        begins: Mapping[str, Collection[str]] = self.data["questions"]
        return first in begins["ask"] or (first in begins["help"] and second in begins["whom"])

    def is_said_alone(self, things: Sequence[Thing], *, tasks: bool) -> bool:
        """Whether somebody who says only this, just after something was put on a list, wants it
        there too: "eggs", but not "boil the eggs"; and on a list with tasks "book the dentist",
        but not "open the window"."""
        if tasks and things and self.is_task(things[0]):
            return things[0].name.split()[0].casefold() not in self.data["commands"]
        within = {*self.data["within"]}
        return self.may_be_bought(things) and all(
            self.is_goods(thing)
            and within.isdisjoint(_ABOUT.split(thing.name.casefold(), maxsplit=1)[0].split())
            for thing in things
        )

    def is_task(self, thing: Thing) -> bool:
        """Whether it begins with what is to be done, and is nothing to buy: "ring the plumber",
        "water the plants" and "wrap presents", but not "paint brushes" and "book tokens"."""
        first, *rest = thing.name.casefold().split()
        if not rest or rest[0] == "of" or not self._is_doing(first):  # "a load of washing"
            return False
        if not self.is_goods(thing):
            return True
        if first in self.data["buying"]:
            return False
        named = self._is("goods", "-".join(thing.what[:2])) or first in self.data["either_way"]
        return rest[0] in self.data["pointing"] or not named

    def is_past(self, text: str) -> bool:
        """Whether somebody says with it that they have done something: "paid the rent"."""
        first = self.bare(text).partition(" ")[0].casefold()
        return first in self.data["did"] or (first.endswith("ed") and len(first) > 4)

    def is_used_up(self, thing: Thing) -> bool:
        """Whether more of it is wanted when it is finished, empty or low, unlike a kettle."""
        return self.is_goods(thing) and not self._is("lasts", thing.what[-1])

    def is_container(self, thing: Thing) -> bool:
        """Whether others are in it, which are wanted when it is empty: a biscuit tin."""
        return self._is("containers", thing.what[-1])

    def is_goods(self, thing: Thing) -> bool:
        """Whether it is something that people commonly buy or pack."""
        kinds = thing.what[-2:]
        return self._is("goods", kinds[-1]) or self._is("goods", "-".join(kinds))


def ends_with(name: str, some: Iterable[str]) -> bool:
    """Whether a name ends with one of some words or phrases."""
    said = words(name)
    return any(said[-len(end) :] == end for end in map(words, some) if end)


@cache
def load(language: str, more: tuple[str, ...] = ()) -> Words | None:
    """The words of a language; None for one that there are none of."""
    if language.replace("_", "-").split("-")[0].casefold() != "en":
        return None
    file = resources.files("seneschal.modules.skill_lists") / "words.json"
    return Words(json.loads(file.read_text()), more)


__all__ = ["Fit", "Thing", "Words", "ends_with", "load"]
