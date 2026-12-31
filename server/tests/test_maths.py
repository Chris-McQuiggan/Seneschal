"""core.skill.maths: spoken arithmetic and conversions (design 9, module document)."""

from __future__ import annotations

import json
import time
from fractions import Fraction
from importlib import resources

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from seneschal.api import DECLINED, NumberFact, Outcome, RequestContext, Skill, TextFact
from seneschal.core.responder import plain_reply
from seneschal.modules.intent_templates import IntentTemplatesSettings, TemplateIntents
from seneschal.modules.skill_clock import ClockSkill
from seneschal.modules.skill_maths import (
    MathsSettings,
    MathsSkill,
    exact_decimal,
    fraction_words,
    significant,
    spoken,
    units,
)
from seneschal.modules.skill_maths import parser as p
from tests.fakes.host import FakeHost

CTX = RequestContext(character_id="alpha", language="en", text="")
US = CTX.model_copy(update={"language": "en-US"})


def maths(**s: str) -> MathsSkill:
    return MathsSkill(FakeHost(), MathsSettings.model_validate(s))


def result(expression: str) -> dict[str, str]:
    o = maths().calculate(expression)
    assert o.key == "core.maths.result", (expression, o.key)
    return {k: str(getattr(v, "value", "")) for k, v in o.facts.items() if k != "expression"}


# Arithmetic: spoken requests and their answers.


@pytest.mark.parametrize(
    ("expression", "answer"),
    [
        ("12 times 7", "84"),
        ("12 x 7", "84"),
        ("12x7", "84"),
        ("12 \u00d7 7", "84"),
        ("twelve times seven", "84"),
        ("15 percent of 80", "12"),
        ("15% of 80", "12"),
        ("20 percent off 60", "48"),
        ("20% off 60 plus 5", "53"),
        ("15 per cent of 80", "12"),
        ("the square root of 144", "12"),
        ("square root of a quarter", "0.5"),
        ("a third of 90", "30"),
        ("two thirds of 90", "60"),
        ("half of 80", "40"),
        ("three quarters of 200", "150"),
        ("two plus two times three", "8"),
        ("(2 + 3) * 4", "20"),
        ("2 + 3 * 4", "14"),
        ("10 minus 4 minus 3", "3"),
        ("100 divided by 10 divided by 2", "5"),
        ("2 to the power of 10", "1024"),
        ("2 ^ 3 ^ 2", "512"),
        ("5 squared", "25"),
        ("3 cubed", "27"),
        ("twenty-one plus one hundred and five", "126"),
        ("two thousand three hundred and forty five plus 5", "2350"),
        ("one point five times 2", "3"),
        ("1.5 times 2", "3"),
        ("minus 3 plus 5", "2"),
        ("negative 3 times 3", "-9"),
        ("7 - 10", "-3"),
        ("1,000,000 times 3", "3000000"),
        ("2 thousand plus 5", "2005"),
        ("a hundred plus one", "101"),
        ("a hundred and five plus two", "107"),
        ("two hundred and fifty divided by five", "50"),
        ("a thousand and one minus two", "999"),
        ("2 thousand and 5", "2005"),
        ("five and six", "11"),
        ("5 and 6", "11"),
        ("five and six times two", "17"),
        ("five and a half plus two and a half", "8"),
        ("two and a half times 4", "10"),
        ("50 percent", "0.5"),
        ("4 take away 1", "3"),
        ("add 2 and", None),
        ("2 multiplied by 3", "6"),
        ("9 over 3", "3"),
        ("cube root of 27", "3"),
        ("cube root of minus 8", "-2"),
        ("10 / 4", "2.5"),
        ("2 to the power of minus 1", "0.5"),
        ("12.", "12"),
        ("What is 6 times 7?", "42"),
    ],
)
def test_arithmetic(expression: str, answer: str | None) -> None:
    o = maths().calculate(expression)
    if answer is None:
        assert o.key == "core.maths.error.not_understood"
        return
    assert o.key == "core.maths.result", (expression, o.key)
    assert o.facts["result"] == NumberFact(value=answer)
    assert "approximate" not in o.facts


def test_inexact_results_are_rounded_and_approximate() -> None:
    assert result("square root of 2") == {"result": "1.41", "approximate": "true"}
    assert result("1 divided by 3") == {
        "result": "0.333",
        "spoken": "a third",
        "approximate": "true",
    }
    assert result("1 divided by 7") == {"result": "0.143", "approximate": "true"}
    assert result("cube root of 2")["approximate"] == "true"


def test_exact_fractions_in_words() -> None:
    assert result("10 divided by 4")["spoken"] == "two and a half"
    assert result("1/2 plus 1/4")["spoken"] == "three quarters"
    assert result("2 divided by 3")["spoken"] == "two thirds"
    assert "spoken" not in result("81 divided by 2")


@pytest.mark.parametrize(
    ("expression", "key"),
    [
        ("10 / 0", "core.maths.error.divide_by_zero"),
        ("10 divided by (5 minus 5)", "core.maths.error.divide_by_zero"),
        ("0 to the power of minus 1", "core.maths.error.divide_by_zero"),
        ("2 ^ 200", "core.maths.error.too_large"),
        ("9 to the power of 5000", "core.maths.error.too_large"),
        ("99999999999999999 plus 1", "core.maths.error.too_large"),
        ("10 to the power of 29 times 100", "core.maths.error.too_large"),
        ("12 plus", "core.maths.error.not_understood"),
        ("(2 plus 3", "core.maths.error.not_understood"),
        ("2 to the power of a half", "core.maths.error.not_understood"),
        ("square root of minus 4", "core.maths.error.not_understood"),
        ("one point", "core.maths.error.not_understood"),
        ("1 " * 100, "core.maths.error.too_large"),
    ],
)
def test_errors(expression: str, key: str) -> None:
    assert maths().calculate(expression).key == key


def test_not_arithmetic_is_declined() -> None:
    assert maths().calculate("the temperature in the kitchen").key == DECLINED
    assert maths().calculate("a good idea").key == DECLINED


@pytest.mark.parametrize(
    ("expression", "several"),
    [
        ("six times seven and eight times nine", True),
        ("5 plus 5 and 10 plus 10", True),
        ("the square root of nine and the square root of sixteen", True),
        ("10% of 50 and 20% of 80", True),
        ("15 and 20 percent of 60", True),
        ("a hundred and five plus two", False),
        ("two and a half times 4 and 3", False),
        ("ten percent of fifty and three", False),
        ("five and six", False),
        ("five, six and seven", False),
        ("5 and", False),
        ("one point and two", False),
    ],
)
def test_two_sums_are_not_one(expression: str, several: bool) -> None:
    assert p.is_several(expression) == several
    assert (maths().calculate(expression).key == DECLINED) == several


def test_what_is_no_sum_is_told_before_it_is_run() -> None:
    """ "What is" begins every other question too."""
    skill = maths()
    for said, fits in {"five and six": True, "2 / 0": True, "the time": False, "": False}.items():
        other = skill.not_for("core.maths.calculate", {"expression": said}, CTX)
        assert (other is None) == fits, said
        assert other is None or other.key == DECLINED
    assert skill.not_for("core.maths.convert", {"amount": 3}, CTX) is None


@pytest.mark.parametrize(
    "expression",
    [
        "3 bananas",
        "5 minutes from now",
        "10 percent of the battery",
        "2 degrees warmer than outside",
        "the volume at 30",
    ],
)
def test_other_words_are_declined_not_misunderstood(expression: str) -> None:
    assert maths().calculate(expression).key == DECLINED


def is_quick(text: str) -> bool:
    """A busy computer may be slow once. A sum that is too much work is slow each time."""
    for _ in range(3):
        start = time.monotonic()
        o = maths().calculate(text)
        took = time.monotonic() - start
        assert o.key.startswith(("core.maths.", "router."))
        if took < 0.5:
            return True
    return False


@given(st.text(max_size=200))
@settings(max_examples=300, deadline=None)
def test_any_text_is_safe_and_quick(text: str) -> None:
    assert is_quick(text)


@given(
    st.lists(
        st.sampled_from(
            [
                "1",
                "99",
                "two",
                "a half",
                "plus",
                "minus",
                "times",
                "divided by",
                "squared",
                "cubed",
                "to the power of",
                "square root of",
                "percent",
                "of",
                "(",
                ")",
                "9",
                "point",
                "and",
            ]
        ),
        max_size=40,
    )
)
@settings(max_examples=500, deadline=None)
def test_any_spoken_sum_is_safe_and_quick(words: list[str]) -> None:
    assert is_quick(" ".join(words))


def test_speech_helpers() -> None:
    assert significant(Fraction(0)) == "0"
    assert significant(Fraction(123456)) == "123000"
    assert significant(Fraction(2, 3)) == "0.667"
    assert significant(Fraction(-1, 7)) == "-0.143"
    assert exact_decimal(Fraction(1, 8)) == "0.125"
    assert exact_decimal(Fraction(1, 3)) is None
    assert exact_decimal(Fraction(10)) == "10"
    assert fraction_words(Fraction(1, 2)) == "a half"
    assert fraction_words(Fraction(7, 4)) == "one and three quarters"
    assert fraction_words(Fraction(85, 4)) is None
    assert fraction_words(Fraction(-1, 2)) is None
    assert fraction_words(Fraction(1, 5)) is None
    assert spoken(Fraction(1, 1024), True) == ("0.000977", True)
    assert p.amount("two and a half") == Fraction(5, 2)
    assert p.amount("a") == 1
    with pytest.raises(p.NotUnderstood):
        p.amount("lots")
    assert not p.has_number("")


# Conversions


async def convert(
    amount: str,
    source: str,
    target: str,
    ingredient: str | None = None,
    *,
    ctx: RequestContext = CTX,
    skill: MathsSkill | None = None,
) -> Outcome:
    args: dict[str, object] = {"amount": amount, "from_unit": source, "to_unit": target}
    if ingredient is not None:
        args["ingredient"] = ingredient
    return await (skill or maths()).run("core.maths.convert", args, ctx)


def to(o: Outcome) -> tuple[str, str | None]:
    fact = o.facts["to"]
    assert isinstance(fact, NumberFact)
    return fact.value, fact.unit


@pytest.mark.parametrize(
    ("amount", "source", "target", "expected", "approximate"),
    [
        ("200", "g", "oz", ("7.05", "ounces"), True),
        ("1", "kg", "g", ("1000", "grams"), False),
        ("5", "mile", "km", ("8.05", "kilometres"), True),
        ("1", "inch", "cm", ("2.54", "centimetres"), False),
        ("1", "foot", "inch", ("12", "inches"), False),
        ("1", "yard", "foot", ("3", "feet"), False),
        ("1", "lb", "oz", ("16", "ounces"), False),
        ("1", "stone", "lb", ("14", "pounds"), False),
        ("1", "tonne", "kg", ("1000", "kilograms"), False),
        ("500", "mg", "g", ("0.5", "grams"), False),
        ("2", "l", "ml", ("2000", "millilitres"), False),
        ("a", "cup", "ml", ("250", "millilitres"), False),
        ("1", "cup_us", "ml", ("237", "millilitres"), True),
        ("1", "pint", "ml", ("568", "millilitres"), True),
        ("1", "pint_us", "ml", ("473", "millilitres"), True),
        ("1", "gallon", "l", ("4.55", "litres"), True),
        ("1", "gallon_us", "l", ("3.79", "litres"), True),
        ("1", "gallon", "pint", ("8", "pints"), False),
        ("1", "quart", "pint", ("2", "pints"), False),
        ("1", "tbsp", "tsp", ("3", "teaspoons"), False),
        ("1", "floz", "ml", ("28.4", "millilitres"), True),
        ("1", "floz_us", "ml", ("29.6", "millilitres"), True),
        ("180", "c", "f", ("356", "degrees Fahrenheit"), False),
        ("212", "f", "c", ("100", "degrees Celsius"), False),
        ("180", "f", "c", ("82.2", "degrees Celsius"), True),
        ("0", "c", "k", ("273", "kelvin"), True),
        ("4", "gas_mark", "c", ("180", "degrees Celsius"), True),
        ("180", "c", "gas_mark", ("4", "gas mark"), True),
        ("120", "c", "gas_mark", ("half", "gas mark"), True),
        ("350", "f", "gas_mark", ("4", "gas mark"), True),
        ("70", "mph", "kph", ("113", "kilometres per hour"), True),
        ("10", "mps", "kph", ("36", "kilometres per hour"), False),
        ("1", "acre", "sqm", ("4050", "square metres"), True),
        ("1", "hectare", "sqm", ("10000", "square metres"), False),
        ("1", "sqm", "sqft", ("10.8", "square feet"), True),
        ("one", "stone", "kg", ("6.35", "kilograms"), True),
        ("1", "kg", "lb", ("2.2", "pounds"), True),
        ("0.5", "km", "m", ("500", "metres"), False),
        ("1", "km", "m", ("1000", "metres"), False),
        ("1", "mile", "km", ("1.61", "kilometres"), True),
        ("3.28", "foot", "m", ("1", "metre"), True),
    ],
)
async def test_conversions(
    amount: str,
    source: str,
    target: str,
    expected: tuple[str, str],
    approximate: bool,
) -> None:
    o = await convert(amount, source, target)
    assert o.key == "core.maths.converted", o
    assert to(o) == expected
    assert ("approximate" in o.facts) is approximate


@pytest.mark.parametrize("dimension", ["length", "mass", "volume", "speed", "area"])
def test_every_unit_round_trips_exactly(dimension: str) -> None:
    group = [u for u in units.UNITS.values() if u.dimension == dimension]
    for a in group:
        for b in group:
            there = Fraction(3) * a.factor / b.factor
            back = there * b.factor / a.factor
            assert back == 3, (a.id, b.id)


def test_published_factors() -> None:
    u = units.UNITS
    assert u["inch"].factor == Fraction("0.0254")
    assert u["lb"].factor == Fraction("453.59237")
    assert u["gallon_uk"].factor == Fraction("4546.09")
    assert u["gallon_us"].factor == Fraction("3785.411784")
    assert u["pint_us"].factor == Fraction("473.176473")
    assert u["cup_us"].factor == Fraction("236.5882365")
    assert u["floz_us"].factor == Fraction("29.5735295625")
    assert u["tbsp_us"].factor == Fraction("14.78676478125")
    assert u["tsp_us"].factor == Fraction("4.92892159375")
    assert u["acre"].factor == Fraction("4046.8564224")
    assert u["sqft"].factor == Fraction("0.09290304")
    for c in (Fraction(-40), Fraction(0), Fraction(100), Fraction("36.6")):
        for unit in ("c", "f", "k"):
            celsius = units.to_celsius(units.from_celsius(c, unit) or Fraction(0), unit)
            assert celsius == c


async def test_uk_and_us_measures_follow_locale_and_settings() -> None:
    assert to(await convert("1", "pint", "ml")) == ("568", "millilitres")
    assert to(await convert("1", "pint", "ml", ctx=US)) == ("473", "millilitres")
    assert to(await convert("1", "cup", "ml", ctx=US)) == ("237", "millilitres")
    us = maths(system="us", cup="us")
    assert to(await convert("1", "pint", "ml", skill=us)) == ("473", "millilitres")
    assert to(await convert("1", "cup", "ml", skill=us)) == ("237", "millilitres")
    assert to(await convert("1", "tbsp", "ml", skill=us)) == ("14.8", "millilitres")
    o = await convert("2", "pint_us", "ml")
    assert o.facts["from"] == NumberFact(value="2", unit="US pints")


@pytest.mark.parametrize(
    ("ingredient", "grams_per_cup"),
    [
        ("flour", "132"),
        ("plain flour", "132"),
        ("sugar", "212"),
        ("butter", "240"),
        ("milk", "258"),
        ("water", "250"),
    ],
)
async def test_ingredients_both_ways(ingredient: str, grams_per_cup: str) -> None:
    there = await convert("a", "cup", "g", ingredient)
    assert there.key == "core.maths.converted"
    assert to(there) == (grams_per_cup, "grams")
    assert there.facts["approximate"] == TextFact(value="true")
    assert there.facts["ingredient"] == TextFact(value=ingredient)
    back = await convert(grams_per_cup, "g", "cup", ingredient)
    assert back.key == "core.maths.converted"
    assert back.facts["approximate"] == TextFact(value="true")
    value, unit = to(back)
    assert abs(float(value) - 1) < 0.01
    assert unit in {"cup", "cups"}


async def test_conversion_errors() -> None:
    o = await convert("1", "cup", "g")
    assert o.key == "core.maths.error.incompatible_units"
    assert o.facts == {"from_unit": TextFact(value="cups"), "to_unit": TextFact(value="grams")}
    o = await convert("1", "cup", "g", "rice")
    assert o.key == "core.maths.error.unknown_ingredient"
    assert o.facts["ingredient"] == TextFact(value="rice")
    assert (await convert("100", "g", "km")).key == "core.maths.error.incompatible_units"
    assert (await convert("lots", "g", "oz")).key == "core.maths.error.not_understood"
    assert (await convert("1", "parsec", "km")).key == "core.maths.error.not_understood"
    assert (await convert("7.5", "gas_mark", "c")).key == "core.maths.error.not_understood"
    assert (await convert("9" * 20, "g", "oz")).key == "core.maths.error.too_large"
    big = "999999999999999 billion"
    assert (await convert(big, "mile", "mm")).key == "core.maths.error.too_large"
    o = await maths().run("maths.nothing", {}, CTX)
    assert o.key == "core.maths.error.not_understood"


async def test_is_a_skill() -> None:
    skill = maths()
    assert isinstance(skill, Skill)
    assert skill.health().state == "ok"
    o = await skill.run("core.maths.calculate", {"expression": "6 times 7"}, CTX)
    assert o.facts["result"] == NumberFact(value="42")


def test_plain_lines() -> None:
    o = maths().calculate("12 times 7")
    assert plain_reply(o) == "That's 84."
    converted = Outcome(
        key="core.maths.converted",
        facts={
            "from": NumberFact(value="200", unit="grams"),
            "to": NumberFact(value="7.05", unit="ounces"),
        },
    )
    assert plain_reply(converted) == "200 grams is 7.05 ounces."


# Sentences, with the clock's, as transcripts give them.

SENTENCES = {
    "maths": {
        "en": (
            resources.files("seneschal.modules.skill_maths") / "sentences" / "en.json"
        ).read_text(encoding="utf-8")
    },
    "clock": {
        "en": (
            resources.files("seneschal.modules.skill_clock") / "sentences" / "en.json"
        ).read_text(encoding="utf-8")
    },
}
TOOLS = {s.id: s for s in (*MathsSkill.manifest().tools, *ClockSkill.manifest().tools)}


def test_sentence_file_is_valid_json() -> None:
    data = json.loads(SENTENCES["maths"]["en"])
    assert set(data) == {"intents", "lists"}


@pytest.mark.parametrize(
    ("text", "tool", "arguments"),
    [
        ("What's 12 times 7?", "core.maths.calculate", {"expression": "12 times 7"}),
        ("What is 15% of 80?", "core.maths.calculate", {"expression": "15% of 80"}),
        ("Calculate the square root of 144.", "core.maths.calculate", None),
        (
            "How many ounces in 200 grams?",
            "core.maths.convert",
            {"to_unit": "oz", "amount": "200", "from_unit": "g"},
        ),
        (
            "Convert 5 miles to kilometres.",
            "core.maths.convert",
            {"amount": "5", "from_unit": "mile", "to_unit": "km"},
        ),
        (
            "What's 180 Celsius in Fahrenheit?",
            "core.maths.convert",
            {"amount": "180", "from_unit": "c", "to_unit": "f"},
        ),
        (
            "180°F in Celsius",
            "core.maths.convert",
            {"amount": "180", "from_unit": "f", "to_unit": "c"},
        ),
        (
            "How many millilitres in a cup?",
            "core.maths.convert",
            {"to_unit": "ml", "amount": "a", "from_unit": "cup"},
        ),
        (
            "How many grams in a cup of flour?",
            "core.maths.convert",
            {"to_unit": "g", "amount": "a", "from_unit": "cup", "ingredient": "flour"},
        ),
        (
            "300 grams of milk in millilitres",
            "core.maths.convert",
            {"amount": "300", "from_unit": "g", "ingredient": "milk", "to_unit": "ml"},
        ),
        (
            "How many pints in 2 US pints?",
            "core.maths.convert",
            {"to_unit": "pint", "amount": "2", "from_unit": "pint_us"},
        ),
        ("What's the time?", "core.clock.time", {}),
        ("What is the date today?", "core.clock.date", {}),
    ],
)
def test_spoken_requests_match(text: str, tool: str, arguments: dict[str, str] | None) -> None:
    r = TemplateIntents(FakeHost(), IntentTemplatesSettings())
    assert r.load_sentences(SENTENCES, TOOLS) == ()
    match, *_ = r.recognize(text, CTX)
    assert match.tool_id == tool
    if arguments is not None:
        assert match.arguments == arguments


async def test_spoken_requests_answer() -> None:
    r = TemplateIntents(FakeHost(), IntentTemplatesSettings())
    r.load_sentences(SENTENCES, TOOLS)
    skill = maths()
    cases = {
        "What's 12 times 7?": ("result", "84"),
        "How many ounces in 200 grams?": ("to", "7.05"),
        "180°F in Celsius": ("to", "82.2"),
        "What is two and a half cups in millilitres?": ("to", "625"),
    }
    for text, (fact, value) in cases.items():
        match, *_ = r.recognize(text, CTX)
        o = await skill.run(match.tool_id, match.arguments, CTX)
        got = o.facts[fact]
        assert isinstance(got, NumberFact)
        assert got.value == value, text
