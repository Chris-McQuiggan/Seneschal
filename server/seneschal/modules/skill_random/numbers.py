"""Whole numbers as people say them and as speech-to-text writes them."""

from __future__ import annotations

import re

_SMALL = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
_ONES = {word: value for value, word in enumerate(_SMALL)}
_TENS = {
    word: value * 10
    for value, word in enumerate(
        ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"], start=2
    )
}
_SCALES = {"thousand": 10**3, "million": 10**6, "billion": 10**9}
_MINUS = re.compile(r"^(?:minus|negative)\s+|^[-\u2212]\s*(?=\d)")
#: More digits than any number that is drawn: longer ones are not worth reading.
_MAX_DIGITS = 15


def _join_thousands(text: str) -> str:
    return re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)


def whole(text: str) -> int | None:
    """The whole number a text is, such as "8", "1,000", "minus five" or "a hundred and
    twenty", or None."""
    said = _join_thousands(text.casefold()).strip(" .,!?")
    unsigned = _MINUS.sub("", said)
    words = re.sub(r"(?<=[a-z])-(?=[a-z])", " ", unsigned).split()
    value = _value(words)
    return None if value is None else -value if unsigned != said else value


def _value(words: list[str]) -> int | None:
    if not words or words[-1] == "and" or words[0] == "and":
        return None
    total = current = 0
    previous = ""
    for word in words:
        if re.fullmatch(rf"[0-9]{{1,{_MAX_DIGITS}}}", word):
            if previous:
                return None
            current = int(word)
        elif word in {"a", "an"}:
            if previous or len(words) == 1:
                return None
        elif word in _ONES or word in _TENS:
            value = _ONES[word] if word in _ONES else _TENS[word]
            # "twenty one" and "hundred one", but not "one two" or "one twenty".
            room = 100 if previous not in _TENS else 10
            if current % room or value >= room or (previous in _ONES or previous.isdigit()):
                return None
            current += value
        elif word == "hundred":
            if current > 99:
                return None
            current = (current or 1) * 100
        elif word in _SCALES:
            total += (current or 1) * _SCALES[word]
            current = 0
        elif word != "and" or previous not in {"hundred", *_SCALES}:
            return None
        previous = word
    return None if previous in {"a", "an"} else total + current
