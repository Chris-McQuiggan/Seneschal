"""What to ask Home Assistant for, when a request has something in it that its looser matcher
could pass over (`asking`).

Such a request is recognised first, which runs nothing. It is asked for when one of Home
Assistant's sentences covers all of it, however it is put, or each part of it; when none does, only
if every word is known or in the name of something in the home.

Should Home Assistant not say what it recognises, what is not asked for is a request whose words
change what is wanted, and one about a door or a lock with a word that is not known.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass

from seneschal.api import ModuleHost, Outcome
from seneschal.modules.skill_homeassistant.asking import OF_ALL, Asking, words
from seneschal.modules.skill_homeassistant.outcomes import (
    as_dict,
    as_list,
    as_text,
    doubtful,
    not_known,
)
from seneschal.modules.skill_homeassistant.understood import (
    Understood,
    covers,
    is_administrators,
    understood,
)

#: With more parts than this, it is no request.
MOST_PARTS = 6

#: The parts of a voice pipeline, named after the character or the satellite: what is asked for is
#: never one of them.
_VOICE = {"assist_satellite", "conversation", "stt", "tts", "wake_word"}

#: What is known of a request that none of Home Assistant's sentences covers.
_LOOSELY = Understood()


@dataclass(frozen=True)
class Request:
    """A request as Home Assistant is to be given it."""

    text: str
    #: What it says it is; None for an administrator's sentence, whose reply was written for it.
    found: Understood | None


def places(host: ModuleHost) -> frozenset[str]:
    """The words in the names of the rooms and floors."""
    known = (*host.places.areas(), *host.places.floors())
    return frozenset(w for p in known for name in (p.name, *p.aliases) for w in words(name))


def name_of(state: object) -> str:
    """What the entity of a state goes by."""
    return as_text(as_dict(as_dict(state).get("attributes")).get("friendly_name"))


class Deciding:
    """What to ask Home Assistant for, for one request."""

    def __init__(
        self,
        host: ModuleHost,
        how: Asking,
        recognise: Callable[[Sequence[str]], Awaitable[Sequence[object] | None]],
        stand_ins: Collection[str] = (),
    ) -> None:
        """`recognise` says what Home Assistant's own sentences make of each of some, or None. The
        `stand_ins` are words in the request that stand for whatever is said in their place."""
        self._host = host
        self._how = how
        self._recognise = recognise
        self._stand_ins = frozenset(w for given in stand_ins for w in words(given))
        self._devices: frozenset[str] | None = None

    async def decide(self, text: str, nameless: str | None = None) -> Sequence[Request | Outcome]:
        """What to ask for, in turn, for each thing that a request wants, or what to say of it
        instead. `nameless` is the text without the name of whoever it is said to, which is tried
        next: "play Isabeau" may be a song."""
        how, rest = self._how, nameless or text
        said = tuple(dict.fromkeys((text, rest)))
        ways = tuple(dict.fromkeys((*said, *how.ways(rest))))
        recognised = await self._recognise(ways)
        theirs = any(is_administrators(found) for found in (recognised or ())[: len(said)])
        if not theirs and any(how.misread(words) for words in said):
            return (doubtful("question"),)
        one = await self._covered(ways, recognised or ())
        if one is None and recognised is None and not (how.moves(rest) or how.doubt(rest)):
            # It does not say what it has sentences for: an administrator's may have any words.
            one = Request(text, None)
        if one is not None:
            return (one,)
        parts = how.parts(rest)
        if recognised and len(parts) > 1:
            return await self._several(rest, parts)
        return (await self._accounted(rest),)

    async def _covered(
        self, ways: Sequence[str], recognised: Sequence[object]
    ) -> Request | Outcome | None:
        """The first way of putting a request that one of Home Assistant's sentences covers
        whole, or None. What it is to do after a while is a request of its own, which it would
        try loosely then: what to say when that cannot be asked for."""
        how = self._how
        for way, result in zip(ways, recognised, strict=False):
            if is_administrators(result):
                return Request(way, None)
            if not covers(result, self._stand_ins):
                continue
            found = understood(result)
            if found is None or not found.command:
                return Request(way, found)
            later = found.command
            inner = how.ways(later)
            one = await self._covered(inner, await self._recognise(inner) or ())
            if one is None and len(how.parts(later)) > 1:
                return doubtful("several")
            if one is None:
                one = await self._accounted(later)
            if isinstance(one, Outcome):
                return one
            return Request(way.replace(later, one.text), found)
        return None

    async def _accounted(self, text: str) -> Request | Outcome:
        """A request that none of Home Assistant's sentences covers, when all its words are known
        or in the name of something in the home; what to say of any other. A word heard wrongly
        is taken for the name that it is like, but not for a door or a lock."""
        how = self._how
        bare = how.bare(text)
        if (doubt := how.doubt(text)) is not None:
            fits = doubt.rest is None or await self._covers(doubt.rest)
            return doubtful(doubt.kind if fits else "", how.asks(bare))
        left = how.unplaced(bare, await self._names(bare), like=not how.moves(bare))
        if not left:
            return Request(bare, _LOOSELY)
        name = how.name(bare, left)
        return doubtful("", how.asks(bare)) if name is None else not_known(name)

    async def _several(self, text: str, parts: Sequence[str]) -> Sequence[Request | Outcome]:
        """The same for the `parts` of a request, each with what it leaves to the others to say:
        "turn off the kitchen lights and the hall lights". Nothing is asked for when one of them
        is no request to Home Assistant, or takes back what comes before it."""
        how = self._how
        if how.takes_back(parts[-1]):
            return (doubtful("left_alone"),)
        if len(parts) > MOST_PARTS or any(how.takes_back(part) for part in parts[1:]):
            return (doubtful("several"),)
        each: list[Request | Outcome] = []
        before: str | None = None
        for part in parts:
            full = how.in_full(part, before, parts[-1])
            ways = tuple(full.tries)
            one = await self._covered(ways, await self._recognise(ways) or ())
            if one is None:
                one = await self._accounted(full.likely)
                if not how.begins(full.likely) and (
                    one.severity == "error" if isinstance(one, Outcome) else how.moves(text)
                ):
                    # "The kids want" is no name, but may be about what comes after it.
                    one = doubtful("", how.asks(text))
            if isinstance(one, Outcome) and one.severity != "error":
                doubt = how.doubt(text)
                if doubt is not None and doubt.kind in OF_ALL:
                    one = doubtful(doubt.kind)
                elif each:
                    one = doubtful("several")
                return (one,)
            before = full.likely
            if isinstance(one, Request):
                before = full.tries.get(one.text, before)
            each.append(one)
        return each

    async def _covers(self, text: str) -> bool:
        """Whether Home Assistant has a sentence for a request, however it is put."""
        recognised = await self._recognise(self._how.ways(text)) or ()
        return any(covers(result, self._stand_ins) for result in recognised)

    async def _names(self, text: str) -> frozenset[str]:
        """The words in the names of the rooms, the floors and, once a request has more than
        that, the devices."""
        known = places(self._host) | self._stand_ins
        if self._devices is None and self._how.unplaced(text, known):
            states = as_list(await self._host.home_assistant.command("get_states"))
            self._devices = frozenset(
                word
                for state in states
                if as_text(as_dict(state).get("entity_id")).split(".")[0] not in _VOICE
                for word in words(name_of(state))
            )
        return known | (self._devices or frozenset())


__all__ = ["MOST_PARTS", "Deciding", "Request", "name_of", "places"]
