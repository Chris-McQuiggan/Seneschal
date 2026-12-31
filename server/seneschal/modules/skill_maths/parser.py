"""Spoken arithmetic: numbers as digits or words, and expressions with the usual precedence.

A small recursive-descent parser over words. It never executes code, and arithmetic is exact
(`Fraction`); only square roots are inexact. Inputs and results are bounded, so no request makes
it work for long.

    expression := term (("plus" | "minus" | "and") term)*     "five and six"
    term       := factor (("times" | "divided by") factor)*
    factor     := unary (("of" | "off") factor)?  "a third of 90", "20 percent off 60"
    unary      := "minus" unary | "square root of" unary | "cube root of" unary | power
    power      := atom ("squared" | "cubed" | "percent" | "to the power of" unary)*
    atom       := number | "(" expression ")"
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, localcontext
from fractions import Fraction

MAX_TOKENS = 80
MAX_INPUT_DIGITS = 15
MAX_RESULT_DIGITS = 30
_INTERNAL_LIMIT = 10**60


class NotUnderstood(ValueError):
    """The words are not arithmetic this parser knows."""


class TooLarge(ValueError):
    """An input or result beyond the limits."""


class DivideByZero(ValueError):
    """Division by zero."""


_ONES = {
    w: i
    for i, w in enumerate(
        [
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
    )
}
_ONES["oh"] = 0
_TENS = {
    w: 10 * i
    for i, w in enumerate(
        ["_", "_", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
    )
    if w != "_"
}
_SCALES = {"thousand": 10**3, "million": 10**6, "billion": 10**9}
_DENOMINATORS = {
    "half": 2,
    "halves": 2,
    "third": 3,
    "thirds": 3,
    "quarter": 4,
    "quarters": 4,
    "fourth": 4,
    "fourths": 4,
    "fifth": 5,
    "fifths": 5,
    "sixth": 6,
    "sixths": 6,
    "seventh": 7,
    "sevenths": 7,
    "eighth": 8,
    "eighths": 8,
    "ninth": 9,
    "ninths": 9,
    "tenth": 10,
    "tenths": 10,
    "hundredth": 100,
    "hundredths": 100,
    "thousandth": 1000,
    "thousandths": 1000,
}
_PHRASES = [
    (r"\bper cent\b", " percent "),
    (r"\bmultiplied by\b", " times "),
    (r"\bdivided by\b", " divide "),
    (r"\bdivide by\b", " divide "),
    (r"\bover\b", " divide "),
    (r"\btake away\b", " minus "),
    (r"\bsubtract\b", " minus "),
    (r"\badd\b", " plus "),
    (r"\bnegative\b", " minus "),
    (r"\b(?:raised )?to the power of\b", " power "),
    (r"\b(?:raised )?to the power\b", " power "),
    (r"\bsquare root of\b", " sqrt "),
    (r"\bsquare root\b", " sqrt "),
    (r"\bcube root of\b", " cbrt "),
    (r"\bcube root\b", " cbrt "),
]
_DROP = {"the", "please", "is", "equal", "equals", "exactly", "what", "whats"}


def tokens(text: str) -> list[str]:
    """Words and symbols as parser tokens."""
    t = text.lower().replace("\u2019", "'")
    t = re.sub(r"(\d),(\d{3})", r"\1\2", t)
    t = re.sub(r"(\d),(\d{3})", r"\1\2", t)
    for symbol, word in (
        ("%", " percent "),
        ("\u00d7", " times "),
        ("*", " times "),
        ("÷", " divide "),
        ("/", " divide "),
        ("+", " plus "),
        ("^", " power "),
        ("²", " squared "),
        ("³", " cubed "),
        ("√", " sqrt "),
        ("\u2212", "-"),
        ("(", " ( "),
        (")", " ) "),
    ):
        t = t.replace(symbol, word)
    t = re.sub(r"(?<=[a-z])-(?=[a-z])", " ", t)  # twenty-one
    t = t.replace("-", " minus ")
    t = re.sub(r"(?<=\d)x(?=\s*\d)|\bx\b", " times ", t)
    t = re.sub(r"\.(?!\d)", " ", t)  # a full stop, not a decimal point
    t = re.sub(r"[?!,;:\"']", " ", t)
    for pattern, word in _PHRASES:
        t = re.sub(pattern, word, t)
    words = [w for w in t.split() if w not in _DROP]
    if len(words) > MAX_TOKENS:
        raise TooLarge("too many words")
    return words


def _digits(text: str) -> Fraction:
    significant = text.replace(".", "").lstrip("0")
    if len(significant) > MAX_INPUT_DIGITS:
        raise TooLarge("too many digits")
    return Fraction(text)


@dataclass
class _Reader:
    words: list[str]
    i: int = 0
    exact: bool = True
    _stack: list[int] = field(default_factory=list[int])

    def peek(self, ahead: int = 0) -> str | None:
        j = self.i + ahead
        return self.words[j] if j < len(self.words) else None

    def take(self) -> str:
        word = self.words[self.i]
        self.i += 1
        return word

    def at(self, *options: str) -> bool:
        return self.peek() in options


def _is_number_start(word: str | None) -> bool:
    if word is None:
        return False
    return (
        bool(re.fullmatch(r"\d+(\.\d+)?", word))
        or word in _ONES
        or word in _TENS
        or word in {"a", "an", "hundred"}
        or word in _DENOMINATORS
    )


def _whole_words(r: _Reader) -> int | None:
    """An integer said in words ("two hundred and five thousand"), or None."""
    total = 0
    current = 0
    seen = False
    scaled = False  # an "and" is in the number only after its hundreds or thousands
    while True:
        w = r.peek()
        if w in _ONES:
            current += _ONES[w]
        elif w in _TENS:
            current += _TENS[w]
        elif w == "hundred":
            current = (current or 1) * 100
        elif w in _SCALES:
            total += (current or 1) * _SCALES[w]
            current = 0
        elif w == "and" and scaled and (r.peek(1) in _ONES or r.peek(1) in _TENS):
            r.take()
            continue
        else:
            break
        seen = True
        scaled = w == "hundred" or w in _SCALES
        r.take()
    return total + current if seen else None


def _point_digits(r: _Reader) -> str:
    out = ""
    while r.peek() in _ONES and _ONES[r.peek() or ""] < 10:
        out += str(_ONES[r.take()])
    if not out and r.peek() is not None and re.fullmatch(r"\d+", r.peek() or ""):
        out = r.take()
    return out


def _fraction_after(r: _Reader, numerator: Fraction) -> Fraction | None:
    """ "two thirds", "a quarter": a numerator followed by a denominator word."""
    w = r.peek()
    if w in _DENOMINATORS:
        r.take()
        return numerator / _DENOMINATORS[w]
    return None


def number(r: _Reader) -> Fraction | None:
    """A spoken or written number at the reader's position, or None (nothing consumed)."""
    start = r.i
    w = r.peek()
    value: Fraction | None = None
    if w is None:
        return None
    if re.fullmatch(r"\d+(\.\d+)?", w):
        r.take()
        value = _digits(w)
        if r.peek() in _SCALES or r.peek() == "hundred":
            scale = r.take()
            value *= 100 if scale == "hundred" else _SCALES[scale]
    elif w in {"a", "an"}:
        r.take()
        if r.peek() == "hundred" or r.peek() in _SCALES:
            value = Fraction(_whole_words(r) or 0)
        else:
            value = Fraction(1)
    elif w in _DENOMINATORS:  # "half of 80"
        r.take()
        return Fraction(1, _DENOMINATORS[w])
    else:
        whole = _whole_words(r)
        if whole is None:
            r.i = start
            return None
        value = Fraction(whole)
        if r.peek() == "point":
            r.take()
            decimals = _point_digits(r)
            if not decimals:
                raise NotUnderstood("point without digits")
            value = _digits(f"{whole}.{decimals}")
    fraction = _fraction_after(r, value)
    if fraction is not None:
        return fraction
    if r.peek() == "and" and r.peek(1) in {"a", "an", *_ONES, *_TENS}:
        mark = r.i
        r.take()
        part = number(r)
        if part is not None and 0 < part < 1:
            return value + part
        r.i = mark
    return value


def _check(value: Fraction) -> Fraction:
    if abs(value.numerator) > _INTERNAL_LIMIT or value.denominator > _INTERNAL_LIMIT:
        raise TooLarge("intermediate result too large")
    return value


def _root(value: Fraction, n: int, r: _Reader) -> Fraction:
    if value < 0:
        if n == 2:
            raise NotUnderstood("square root of a negative number")
        return -_root(-value, n, r)
    num = round(value.numerator ** (1 / n)) if value.numerator < 10**30 else None
    den = round(value.denominator ** (1 / n))
    if num is not None and num**n == value.numerator and den**n == value.denominator:
        return Fraction(num, den)
    r.exact = False
    with localcontext() as ctx:
        ctx.prec = 40
        d = Decimal(value.numerator) / Decimal(value.denominator)
        root = d.sqrt() if n == 2 else d ** (Decimal(1) / Decimal(n))
    return Fraction(root)


def _power(base: Fraction, exponent: Fraction) -> Fraction:
    if exponent.denominator != 1:
        raise NotUnderstood("only whole powers")
    e = exponent.numerator
    if base == 0 and e < 0:
        raise DivideByZero("zero to a negative power")
    size = max(len(str(abs(base.numerator))), len(str(base.denominator)))
    if base not in {0, 1, -1} and abs(e) * (size - 1) > MAX_RESULT_DIGITS:
        raise TooLarge("power too large")
    if abs(e) > 1000 and base not in {0, 1, -1}:
        raise TooLarge("power too large")
    return _check(base**e)


def _atom(r: _Reader) -> Fraction:
    if r.at("("):
        r.take()
        value = _expression(r)
        if not r.at(")"):
            raise NotUnderstood("unclosed bracket")
        r.take()
        return value
    value = number(r)
    if value is None:
        raise NotUnderstood(f"expected a number at {r.peek()!r}")
    return value


def _power_chain(r: _Reader) -> Fraction:
    value = _atom(r)
    while True:
        if r.at("squared"):
            r.take()
            value = _power(value, Fraction(2))
        elif r.at("cubed"):
            r.take()
            value = _power(value, Fraction(3))
        elif r.at("percent"):
            r.take()
            value = value / 100
        elif r.at("power"):
            r.take()
            value = _power(value, _unary(r))
        else:
            return value


def _unary(r: _Reader) -> Fraction:
    if r.at("minus"):
        r.take()
        return -_unary(r)
    for word, n in (("sqrt", 2), ("cbrt", 3)):
        if r.at(word):
            r.take()
            if r.at("of"):
                r.take()
            return _root(_unary(r), n, r)
    return _power_chain(r)


def _factor(r: _Reader) -> Fraction:
    value = _unary(r)
    if r.at("of"):
        r.take()
        value = _check(value * _factor(r))
    elif r.at("off") and r.peek(-1) == "percent":  # "20 percent off 60"
        r.take()
        value = _check((1 - value) * _factor(r))
    return value


def _term(r: _Reader) -> Fraction:
    value = _factor(r)
    while r.at("times", "divide"):
        op = r.take()
        right = _factor(r)
        if op == "times":
            value = _check(value * right)
        else:
            if right == 0:
                raise DivideByZero("division by zero")
            value = _check(value / right)
    return value


def _expression(r: _Reader) -> Fraction:
    value = _term(r)
    while r.at("plus", "minus", "and"):
        op = r.take()
        right = _term(r)
        value = _check(value - right if op == "minus" else value + right)
    return value


@dataclass(frozen=True)
class Result:
    value: Fraction
    exact: bool


def has_number(text: str) -> bool:
    """Whether the words hold any number at all: if not, they are not arithmetic."""
    try:
        words = tokens(text)
    except TooLarge:
        return True
    return any(_is_number_start(w) and w not in {"a", "an"} for w in words)


_OPERATORS = {
    "and", "point", "of", "plus", "minus", "times", "divide", "power",
    "sqrt", "cbrt", "squared", "cubed", "percent", "off", "(", ")", "a", "an", "hundred",
}  # fmt: skip


def is_arithmetic(text: str) -> bool:
    """Whether every word is one the parser knows.

    A request with other words ("5 minutes from now", "10 percent of the battery") is a question
    for someone else, not a sum said badly.
    """
    try:
        words = tokens(text)
    except TooLarge:
        return True
    return all(
        re.fullmatch(r"\d+(\.\d+)?", w)
        or w in _ONES
        or w in _TENS
        or w in _SCALES
        or w in _DENOMINATORS
        or w in _OPERATORS
        for w in words
    )


def is_several(text: str) -> bool:
    """Whether the words are more than one sum. "And" is in a number ("a hundred and five") or adds
    one ("five and six"). It is between two sums when each of them is more than a number ("six
    times seven and eight times nine"), or is a percentage of the same ("15 and 20 percent of
    60")."""
    parts: list[list[str]] = [[]]
    try:
        r = _Reader(tokens(text))
        while (word := r.peek()) is not None:
            if _is_number_start(word):
                number(r)
                parts[-1].append("number")
            elif r.take() == "and":
                parts.append([])
            else:
                parts[-1].append(word)
    except (NotUnderstood, TooLarge):
        return False
    sums = [part for part in parts if part and part != ["number"]]
    shares = parts[0] == ["number"] and any(part[1:2] == ["percent"] for part in parts)
    return len(sums) > 1 or shares


def evaluate(text: str) -> Result:
    words = tokens(text)
    if not words:
        raise NotUnderstood("nothing to calculate")
    r = _Reader(words)
    value = _expression(r)
    if r.peek() is not None:
        raise NotUnderstood(f"unexpected {r.peek()!r}")
    if abs(value) >= 10**MAX_RESULT_DIGITS:
        raise TooLarge("result too large")
    return Result(value, r.exact)


def amount(text: str) -> Fraction:
    """A quantity's amount ("two and a half", "a", "1.5")."""
    words = tokens(text)
    r = _Reader(words)
    value = number(r)
    if value is None or r.peek() is not None:
        raise NotUnderstood("not an amount")
    return value
