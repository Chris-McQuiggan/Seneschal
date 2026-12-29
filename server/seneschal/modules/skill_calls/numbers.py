"""Which of the numbers somebody asks to call is for the emergency services, anywhere.

Every number of two or three digits counts, rather than a list of each country's: ordinary
numbers are longer, and saying "ring from a phone" once too often does no harm.
"""

from __future__ import annotations

import re

_DIGITS = {
    "zero": "0",
    "oh": "0",
    "o": "0",
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
    "ten": "10",
    "eleven": "11",
    "twelve": "12",
}
_TIMES = {"double": 2, "triple": 3, "treble": 3}
#: The emergency numbers longer than three digits: Pakistan's and South Africa's.
_LONGER = frozenset({"1122", "10111", "10177"})


def digits(said: str) -> str | None:
    """The digits of a number as it was heard: "999", "9 9 9", "nine nine nine", "triple nine",
    "nine one one"; None when it is anything else."""
    found = ""
    times = 1
    for word in re.findall(r"[^\W_]+", said.casefold()):
        if word in _TIMES and times == 1:
            times = _TIMES[word]
            continue
        value = word if word.isascii() and word.isdigit() else _DIGITS.get(word)
        if value is None:
            return None
        found += value * times
        times = 1
    return found if found and times == 1 else None


def is_emergency(said: str) -> bool:
    number = digits(said)
    return number is not None and (2 <= len(number) <= 3 or number in _LONGER)
