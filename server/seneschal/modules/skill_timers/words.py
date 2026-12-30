"""What to say to Home Assistant about timers, and how long somebody says, by language
(`words.json`).

Its voice intents find a timer by its name, by how long it was started for, by its room, or as the
only one near the satellite asked. `Words.calling` gives the ways to call a timer that find that
very one, so that none is changed that nobody meant.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from functools import cache
from importlib import resources
from typing import Any, Literal

from hassil import Intents, recognize_best
from hassil.util import remove_punctuation

from seneschal.api import AreaRef, without_politeness
from seneschal.modules.skill_timers.lists import Here, Status, Timer

type Way = Literal["cancel", "pause", "resume", "add", "take", "left"]

#: Where Home Assistant looks first for a timer to do this to.
STATUS: Mapping[Way, Status] = {"pause": "active", "resume": "paused"}
#: The seconds in each unit.
UNITS = {"hours": 3600, "minutes": 60, "seconds": 1}
#: The most of one unit that Home Assistant's sentences take.
MOST = 100

_FILES = resources.files("seneschal.modules.skill_timers")
_KNOWN: Mapping[str, Mapping[str, Any]] = json.loads((_FILES / "words.json").read_text("utf-8"))


def in_one_unit(seconds: int) -> tuple[int, str] | None:
    """A length in the largest unit that holds it whole, such as 90 minutes; None when that is
    more than Home Assistant's sentences take."""
    for unit, size in UNITS.items():
        n, rest = divmod(seconds, size)
        if n and not rest:
            return (n, unit) if n <= MOST else None
    return None


class Words:
    """Home Assistant's sentences about timers in one language."""

    def __init__(self, language: str, known: Mapping[str, Any]) -> None:
        self._language = language
        self._known = known

    def _amount(self, n: int, unit: str, *, before: bool = False) -> str:
        """ "5 minutes"; `before` a noun, "5 minute"."""
        one, several = self._known["units"][unit]
        return str(one if n == 1 or before else several).format(n=n)

    def _split(self, seconds: int) -> list[tuple[int, str]]:
        parts: list[tuple[int, str]] = []
        for unit, size in UNITS.items():
            n, seconds = divmod(seconds, size)
            if n:
                parts.append((n, unit))
        return parts

    def start(self, seconds: int, name: str | None) -> str:
        length = " ".join(self._amount(n, unit) for n, unit in self._split(seconds))
        return str(self._known["start_named" if name else "start"]).format(length=length, name=name)

    def cancel_all(self, room: str | None) -> str:
        return str(self._known["cancel_room" if room else "cancel_all"]).format(room=room)

    def about(self, way: Way, timer: str, length: str = "") -> str:
        """A sentence about a timer, as `calling` calls it; to add or take, with one of
        `amounts`."""
        return str(self._known[way]).format(timer=timer, length=length)

    def amounts(self, seconds: int) -> list[str]:
        """A length to add or take, in one unit if there is one: Home Assistant takes a single one
        beside a timer's name. Otherwise as several, to be added one after another."""
        whole = in_one_unit(seconds)
        parts = self._split(seconds) if whole is None else [whole]
        return [self._amount(n, unit) for n, unit in parts]

    def calling(
        self,
        way: Way,
        timer: Timer,
        timers: Sequence[Timer],
        here: Here,
        areas: Sequence[AreaRef],
    ) -> list[str]:
        """The ways to call a timer, of all that there are, by which Home Assistant finds it and no
        other for something to be done to it."""
        heard, asks = _heard(timer.name or ""), way == "left"

        def same_name(other: Timer) -> bool:
            return (other.name or "").casefold() == heard

        def same_length(other: Timer) -> bool:
            return round(other.length) == round(timer.length)

        def same_room(other: Timer) -> bool:
            return other.area_id == timer.area_id

        ways: list[tuple[str, Callable[[Timer], bool] | None]] = []
        if heard and not (asks and self._other_than_a_name(heard, areas)):
            named = str(self._known["the_named" if asks else "the_called"])
            ways.append((named.format(name=timer.name), same_name))
        ways.append((str(self._known["the"]), None))
        if (whole := in_one_unit(round(timer.length))) is not None:
            length = self._amount(*whole, before=True)
            ways.append((str(self._known["the_long"]).format(length=length), same_length))
        if (room := next((a.name for a in areas if a.id == timer.area_id), None)) is not None:
            ways.append((str(self._known["the_in"]).format(room=room), same_room))
        # Asked how long is left, it tells of all that fit, near or not.
        near = None if asks else here
        return [
            said
            for said, fits in ways
            if timer == _taken([t for t in timers if not fits or fits(t)], near, way, not fits)
        ]

    def _other_than_a_name(self, name: str, areas: Sequence[AreaRef]) -> bool:
        """Whether "the {name} timer" is, for Home Assistant, the one in a room or of a length that
        is called so, rather than the one with that name."""
        units = {way.split()[-1] for ways in self._known["units"].values() for way in ways}
        rooms = {_heard(called) for a in areas for called in (a.name, *a.aliases)}
        return name in rooms or name.rsplit(maxsplit=1)[-1] in units

    def unlisted(self, name: str | None, length: int) -> str:
        """What to call a timer that no list has, as it was said."""
        if name is not None:
            return str(self._known["the_named"]).format(name=name)
        if (whole := in_one_unit(length)) is not None:
            return str(self._known["the_long"]).format(length=self._amount(*whole, before=True))
        return str(self._known["the"])

    # What an answer may be.

    @property
    def all(self) -> Sequence[str]:
        """Ways to say every one of those asked about."""
        return self._known["all"]

    @property
    def order(self) -> Sequence[str]:
        """Which of those asked about, by its place."""
        return self._known["order"]

    def each(self, name: str) -> list[str]:
        """The names in one that may be of several timers: "pasta and the rice"."""
        return [one for one in re.split(self._known["and"], name, flags=re.IGNORECASE) if one]

    def called(self, way: str) -> list[str]:
        """What a timer that goes by a name or a length is also called."""
        return [way, *(str(said).format(way=way) for said in self._known["called"])]

    def heard(self, text: str) -> dict[str, object] | None:
        """How long somebody says, as an answer: "ten minutes", "an hour and a half for the eggs",
        or "ten", which is minutes. The hours, minutes, seconds and name; None for anything else."""
        said = without_politeness(text, self._language)
        found = recognize_best(said, _answers(self._language))
        if found is None:
            return None
        return {
            name: entity.text.strip() if entity.is_wildcard else entity.value
            for name, entity in found.entities.items()
        }


def _heard(name: str) -> str:
    """What is left of a name that Home Assistant hears, by which it looks for a timer."""
    return remove_punctuation(name).strip().casefold()


def _taken(fitting: list[Timer], here: Here | None, way: Way, anything: bool) -> Timer | None:
    """The timer that Home Assistant takes of those that fit what was said: the only one, else the
    only one on the satellite asked, in its room or on its floor. It looks for one to pause among
    those that run first, and for one to go on among those that are paused; with `anything` said,
    which is nothing that tells one from another, only there."""
    if (status := STATUS.get(way)) is not None:
        now = [t for t in fitting if t.status == status]
        if now or anything:
            fitting = now
    steps = [fitting]
    if here is not None and (own := here.satellite) is not None:
        steps.append([t for t in fitting if t.satellite.device_id == own.device_id])
        if (area := here.area_id) is not None:
            floor = here.floors.get(area)
            steps.append([t for t in fitting if t.area_id == area])
            steps.append([t for t in fitting if here.floors.get(t.area_id or "") == floor])
    return next((step[0] for step in steps if len(step) == 1), None)


@cache
def _answers(language: str) -> Intents:
    """The answers to "for how long?", which say a length as the sentences do."""
    said = json.loads((_FILES / "sentences" / f"{language}.json").read_text("utf-8"))
    return Intents.from_dict(
        {
            "language": language,
            "intents": {"length": {"data": [{"sentences": _KNOWN[language]["answers"]}]}},
            "lists": said["lists"],
            "expansion_rules": said["expansion_rules"],
        }
    )


@cache
def words_for(language: str) -> Words | None:
    """The words of a language or of the one it is a kind of; None when there are none."""
    base = language.replace("_", "-").split("-")[0]
    return Words(base, _KNOWN[base]) if base in _KNOWN else None
