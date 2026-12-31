"""The times of other places: which time zone a city or a country has."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from functools import cache
from importlib import resources
from typing import Final, TypedDict

from whenever import available_timezones

#: The parts of the world that time zones are named by, as "Europe/Paris" is.
_REGIONS: Final = frozenset(
    {
        "Africa",
        "America",
        "Antarctica",
        "Asia",
        "Atlantic",
        "Australia",
        "Europe",
        "Indian",
        "Pacific",
    }
)
_ASIDE: Final = re.compile(r"^(?:in |over in )|(?: please| today| now| right now)$")


class _File(TypedDict):
    zones: dict[str, list[str]]
    several: list[str]


@dataclass(frozen=True)
class Place:
    name: str
    #: None where it has several, as Canada does.
    zone: str | None


def _key(name: str) -> str:
    """A name without what is heard and written in more ways than one."""
    plain = unicodedata.normalize("NFKD", name.casefold())
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    words = re.sub(r"[^a-z0-9]+", " ", plain.replace("'", "").replace(".", "")).strip()
    return re.sub(r"\bst\b", "saint", words.removeprefix("the "))


@cache
def _places() -> dict[str, Place]:
    """Every place that is known: the cities that time zones are named after, and those of
    `places.json`, which come first."""
    text = (resources.files(__package__ or "") / "places.json").read_text("utf-8")
    file: _File = json.loads(text)
    zones = available_timezones()
    found: dict[str, Place] = {}
    for zone in sorted(zones):
        if zone.partition("/")[0] in _REGIONS:
            name = zone.rpartition("/")[2].replace("_", " ")
            found[_key(name)] = Place(name, zone)
    for zone, names in file["zones"].items():
        if zone in zones:
            found |= {_key(name): Place(name, zone) for name in names}
    return found | {_key(name): Place(name, None) for name in file["several"]}


def place(said: str) -> Place | None:
    """The city or the country of a name; None for any other."""
    return _places().get(_key(_ASIDE.sub("", said.strip(" ?!.,"))))


__all__ = ["Place", "place"]
