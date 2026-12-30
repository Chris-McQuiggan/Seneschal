"""Amounts as recipes write them, in words that can be read out, for English: "1 ¹/₂ tbsp" is "1 and
a half tablespoons"."""

from __future__ import annotations

import re
import unicodedata

from seneschal.api import formatting

#: A whole number directly before a small fraction: "1½", "2 ¹/₂".
_JOINED = re.compile(r"(\d)\s*(?=[¼-¾⅐-⅞⁰¹²³⁴-⁹])")
_FRACTION = re.compile(r"(?<![\d/])(?:(\d+) )?([1-9]\d*)/([1-9]\d*)(?![\w/])( \w+)?")
_FRACTIONS = {
    ("1", "2"): "half",
    ("1", "4"): "a quarter",
    ("3", "4"): "three quarters",
    ("1", "3"): "a third",
    ("2", "3"): "two thirds",
}
#: Units as recipes shorten them.
_UNITS = {
    "g": "gram",
    "kg": "kilogram",
    "mg": "milligram",
    "ml": "millilitre",
    "cl": "centilitre",
    "dl": "decilitre",
    "l": "litre",
    "oz": "ounce",
    "fl oz": "fluid ounce",
    "lb": "pound",
    "lbs": "pound",
    "pt": "pint",
    "tsp": "teaspoon",
    "tbs": "tablespoon",
    "tbsp": "tablespoon",
    "mm": "millimetre",
    "cm": "centimetre",
    "sec": "second",
    "secs": "second",
    "min": "minute",
    "mins": "minute",
    "hr": "hour",
    "hrs": "hour",
}
#: What an amount describes, and is not counted before: a "400 gram tin".
_HOLDERS = (
    *("bag", "bar", "block", "bottle", "can", "carton", "jar", "pack", "packet", "pot", "tin"),
    *("tub", "cube", "knob", "piece", "slice", "stick"),
)
#: An amount and its unit, and what holds it: "1 1/2 tbsp", "400g tin". A full stop after a unit is
#: part of it, unless a sentence ends there.
_AMOUNT = re.compile(
    r"(?<![\w./])((?:\d+ )?\d+/\d+|\d+(?:[.,]\d+)?)\s?"
    rf"({'|'.join(sorted(_UNITS, key=len, reverse=True))})\b(?:\.(?=\s?(?-i:[a-z,(])))?"
    rf"(?=(\)?\s+(?:{'|'.join(_HOLDERS)})s?\b)?)",
    re.IGNORECASE,
)
#: An ingredient's unit in full, but of one: "500 gram beef mince". Within a step it may be meant
#: so, as in "a 2 litre dish".
_OF_ONE = re.compile(
    r"^((?:\d+ )?\d+/\d+|\d+(?:[.,]\d+)?) (cup|clove|gram|kilogram|kilo|litre|liter|millilitre"
    rf"|milliliter|ounce|pint|pound|tablespoon|teaspoon)\b(?=(\)?\s+(?:{'|'.join(_HOLDERS)})s?\b)?)",
    re.IGNORECASE,
)
#: "200°C", "180 °", "200C", but "2 C" are cups.
_HEAT = re.compile(r"(?<![\w.])(\d+)(?:\s?°\s?([CcFf])?|(?<=\d\d)\s?([CF]))(?!\w)")
#: "a 9in tin", but "2 in a bowl".
_INCHES = re.compile(r"(?<=\d)in\b")
#: "2 x 400g tins", "1-2", "400 grams/14 ounces", "180 degrees fan/gas 6".
_TIMES = re.compile(r"\b(\d+)\s?[x\u00d7]\s?(?=\d)")
#: "1-1/2" is one and a half.
_HYPHENED = re.compile(r"(?<![\d/])(\d+)-(?=[1-9]/[1-9])")
_RANGE = re.compile(r"(?<=\d)\s?[-\u2013]\s?(?=\d)")
_OTHERWISE = re.compile(r"(?<=[a-z])\s?/\s?(?=\d|gas\b)")


def _in_full(match: re.Match[str]) -> str:
    """An amount with its unit in full: "2 tablespoons", "400 gram" of a tin."""
    amount, unit, holder = match.groups()
    whole, _, rest = amount.replace(",", ".").rpartition(" ")
    one = not whole and ("/" in rest or float(rest) <= 1)
    return f"{amount} {_UNITS.get(unit.casefold(), unit)}{'' if one or holder else 's'}"


def _degrees(match: re.Match[str]) -> str:
    amount, *scale = match.groups(default="")
    return f"{amount} degrees{' Fahrenheit' if 'F' in map(str.upper, scale) else ''}"


def _fraction(match: re.Match[str]) -> str:
    whole, top, bottom, word = match.groups()
    part, after = _FRACTIONS.get((top, bottom)), word or ""
    if part is None:
        return match.group(0)
    if whole is not None:
        return f"{whole} and {'a half' if part == 'half' else part}{after}"
    many = after.endswith("s") and not after.endswith(("ss", "us"))
    if not word or many or after in (" a", " an", " and", " inch", " of", " or", " the", " to"):
        return f"{part}{after}"
    article = "an" if after[1] in "aeiou" else "a"
    return f"{part}{'' if part == 'half' else ' of'} {article}{after}"


def in_full(line: str) -> str:
    """An ingredient or a step with its amounts, times and temperatures in words."""
    line = unicodedata.normalize("NFKC", _JOINED.sub(r"\1 ", line)).replace("\u2044", "/")
    line = _INCHES.sub(" inch", _HYPHENED.sub(r"\1 ", " ".join(line.split())))
    line = _HEAT.sub(_degrees, _RANGE.sub(" to ", line))
    line = _TIMES.sub(lambda n: f"{formatting.number_words(int(n.group(1)))} ", line)
    line = _AMOUNT.sub(_in_full, _OF_ONE.sub(_in_full, _OTHERWISE.sub(" or ", line)))
    return _FRACTION.sub(_fraction, line)


__all__ = ["in_full"]
