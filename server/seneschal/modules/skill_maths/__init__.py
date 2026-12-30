"""`core.skill.maths`: spoken arithmetic and measurement conversions, as typed facts (design 9).

Arithmetic is exact and rounded only for speech: exact results are said exactly ("84", "a
quarter"); inexact ones, and every conversion, to three significant figures and marked
approximate so the character can say "about".
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction
from typing import Literal

from pydantic import BaseModel, ConfigDict

from seneschal.api import (
    DECLINED,
    MODULE_API_VERSION,
    Fact,
    FactSpec,
    Health,
    Manifest,
    Module,
    ModuleHost,
    NumberFact,
    Outcome,
    OutcomeSpec,
    RequestContext,
    TextFact,
    ToolSpec,
)
from seneschal.modules.skill_maths import parser, units

_FRACTION_WORDS = {2: ("half", "halves"), 3: ("third", "thirds"), 4: ("quarter", "quarters")}
_GAS_MARK_WORDS = {Fraction(1, 2): "half", Fraction(1, 4): "a quarter"}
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
    "twenty",
]


class MathsSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    #: UK or US pints, quarts, gallons, fluid ounces and spoons; None follows the locale.
    system: Literal["uk", "us"] | None = None
    #: Metric (250 ml) or US cups; None follows the locale.
    cup: Literal["metric", "us"] | None = None


def significant(value: Fraction, figures: int = 3) -> str:
    """The value rounded to `figures` significant figures, as plain decimal text."""
    if value == 0:
        return "0"
    with localcontext() as ctx:
        ctx.prec = 50
        d = Decimal(value.numerator) / Decimal(value.denominator)
        q = Decimal(1).scaleb(d.adjusted() - figures + 1)
        rounded = d.quantize(q, rounding=ROUND_HALF_EVEN)
    text = format(rounded, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def exact_decimal(value: Fraction, max_places: int = 4) -> str | None:
    """The value as an exact decimal with at most `max_places` places, or None."""
    scaled = value * 10**max_places
    if scaled.denominator != 1:
        return None
    text = format(Decimal(scaled.numerator).scaleb(-max_places), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def fraction_words(value: Fraction) -> str | None:
    """ "a quarter", "two thirds", "three and a half" for halves, thirds and quarters."""
    if value.denominator not in _FRACTION_WORDS or value <= 0:
        return None
    whole, part = divmod(value.numerator, value.denominator)
    if whole > 20:
        return None
    singular, plural = _FRACTION_WORDS[value.denominator]
    piece = f"a {singular}" if part == 1 else f"{_SMALL[part]} {plural}"
    return piece if whole == 0 else f"{_SMALL[whole]} and {piece}"


def spoken(value: Fraction, exact: bool) -> tuple[str, bool]:
    """Text for a result and whether it is approximate."""
    if exact:
        if value.denominator == 1:
            return str(value.numerator), False
        decimal = exact_decimal(value)
        if decimal is not None:
            return decimal, False
    return significant(value), True


class MathsSkill(Module[MathsSettings]):
    settings_model = MathsSettings

    def __init__(self, host: ModuleHost, settings: MathsSettings) -> None:
        super().__init__(host, settings)

    @classmethod
    def manifest(cls) -> Manifest:
        return Manifest(
            id="core.skill.maths",
            version="0.1.0",
            api=MODULE_API_VERSION,
            kinds=("skill",),
            tools=(
                ToolSpec(
                    id="core.maths.calculate",
                    arguments={"expression": "string"},
                    verbatim=("expression",),
                    read_only=True,
                    description="Work out a sum",
                    outcomes=(
                        "core.maths.result",
                        "core.maths.error.not_understood",
                        "core.maths.error.divide_by_zero",
                        "core.maths.error.too_large",
                    ),
                ),
                ToolSpec(
                    id="core.maths.convert",
                    arguments={
                        "amount": "string",
                        "from_unit": "string",
                        "to_unit": "string",
                        "ingredient": "string?",
                    },
                    read_only=True,
                    description="Convert between units, such as cups to grams",
                    outcomes=(
                        "core.maths.converted",
                        "core.maths.error.not_understood",
                        "core.maths.error.too_large",
                        "core.maths.error.incompatible_units",
                        "core.maths.error.unknown_ingredient",
                    ),
                ),
            ),
            outcomes=(
                OutcomeSpec(
                    key="core.maths.result",
                    facts={
                        "expression": FactSpec(
                            type="text", example=TextFact(value="twelve times seven")
                        ),
                        "result": FactSpec(type="number", example=NumberFact(value="84")),
                        "spoken": FactSpec(
                            type="text",
                            optional=True,
                            example=TextFact(value="eighty-four"),
                            description="The result in words, for an exact fraction",
                        ),
                        "approximate": FactSpec(
                            type="text",
                            optional=True,
                            example=TextFact(value="true"),
                            description="Present when the result is rounded",
                        ),
                    },
                ),
                OutcomeSpec(
                    key="core.maths.converted",
                    facts={
                        "from": FactSpec(type="number", example=NumberFact(value="2", unit="cups")),
                        "to": FactSpec(
                            type="number", example=NumberFact(value="250", unit="grams")
                        ),
                        "ingredient": FactSpec(
                            type="text", optional=True, example=TextFact(value="flour")
                        ),
                        "approximate": FactSpec(
                            type="text",
                            optional=True,
                            example=TextFact(value="true"),
                            description="Present when the result is rounded",
                        ),
                    },
                ),
                OutcomeSpec(key="core.maths.error.not_understood"),
                OutcomeSpec(key="core.maths.error.divide_by_zero"),
                OutcomeSpec(key="core.maths.error.too_large"),
                OutcomeSpec(
                    key="core.maths.error.incompatible_units",
                    facts={
                        "from_unit": FactSpec(type="text", example=TextFact(value="litres")),
                        "to_unit": FactSpec(type="text", example=TextFact(value="metres")),
                    },
                ),
                OutcomeSpec(
                    key="core.maths.error.unknown_ingredient",
                    facts={"ingredient": FactSpec(type="text", example=TextFact(value="saffron"))},
                ),
            ),
        )

    def health(self) -> Health:
        return Health.ok()

    def _system(self, context: RequestContext) -> tuple[str, str]:
        us = context.language.replace("_", "-").lower() == "en-us"
        system = self.settings.system or ("us" if us else "uk")
        cup = self.settings.cup or ("us" if us else "metric")
        return system, cup

    def not_for(
        self, tool_id: str, arguments: Mapping[str, object], context: RequestContext
    ) -> Outcome | None:
        """Anything that is no sum: "what is" begins every other question too."""
        if tool_id != "core.maths.calculate" or _is_sum(str(arguments.get("expression", ""))):
            return None
        return Outcome(key=DECLINED)

    async def run(
        self, tool_id: str, arguments: Mapping[str, object], context: RequestContext
    ) -> Outcome:
        if tool_id == "core.maths.calculate":
            return self.calculate(str(arguments.get("expression", "")))
        if tool_id == "core.maths.convert":
            return self.convert(
                str(arguments.get("amount", "")),
                str(arguments.get("from_unit", "")),
                str(arguments.get("to_unit", "")),
                str(arguments["ingredient"]) if "ingredient" in arguments else None,
                context,
            )
        return Outcome(key="core.maths.error.not_understood", severity="error")

    def calculate(self, expression: str) -> Outcome:
        if not _is_sum(expression):
            return Outcome(key=DECLINED)
        try:
            result = parser.evaluate(expression)
        except parser.DivideByZero:
            return Outcome(key="core.maths.error.divide_by_zero", severity="warning")
        except parser.TooLarge:
            return Outcome(key="core.maths.error.too_large", severity="warning")
        except parser.NotUnderstood:
            return Outcome(key="core.maths.error.not_understood", severity="warning")
        text, approximate = spoken(result.value, result.exact)
        facts: dict[str, Fact] = {
            "expression": TextFact(value=expression.strip()),
            "result": NumberFact(value=text),
        }
        words = fraction_words(result.value) if result.exact else None
        if words:
            facts["spoken"] = TextFact(value=words)
        if approximate:
            facts["approximate"] = TextFact(value="true")
        return Outcome(key="core.maths.result", facts=facts)

    def convert(
        self,
        amount_text: str,
        from_id: str,
        to_id: str,
        ingredient_text: str | None,
        context: RequestContext,
    ) -> Outcome:
        system, cup = self._system(context)
        source = units.resolve(from_id, system, cup)
        target = units.resolve(to_id, system, cup)
        if source is None or target is None:
            return Outcome(key="core.maths.error.not_understood", severity="warning")
        try:
            amount = parser.amount(amount_text)
        except parser.TooLarge:
            return Outcome(key="core.maths.error.too_large", severity="warning")
        except parser.NotUnderstood:
            return Outcome(key="core.maths.error.not_understood", severity="warning")
        approximate = False
        ingredient: str | None = None
        if ingredient_text is not None:
            ingredient = units.INGREDIENT_NAMES.get(ingredient_text.strip().lower())
            if ingredient is None:
                return Outcome(
                    key="core.maths.error.unknown_ingredient",
                    severity="warning",
                    facts={"ingredient": TextFact(value=ingredient_text.strip())},
                )
        value: Fraction | None
        if source.dimension == target.dimension == "temperature":
            celsius = units.to_celsius(amount, source.id)
            value = units.from_celsius(celsius, target.id) if celsius is not None else None
            if value is None:
                return Outcome(key="core.maths.error.not_understood", severity="warning")
            approximate = "gas_mark" in {source.id, target.id}
        elif source.dimension == target.dimension:
            value = amount * source.factor / target.factor
        elif {source.dimension, target.dimension} == {"mass", "volume"} and ingredient:
            density = units.DENSITIES[ingredient]
            grams_or_ml = amount * source.factor
            value = (
                grams_or_ml * density / target.factor
                if source.dimension == "volume"
                else grams_or_ml / density / target.factor
            )
            approximate = True
        else:
            return Outcome(
                key="core.maths.error.incompatible_units",
                severity="warning",
                facts={
                    "from_unit": TextFact(value=source.plural),
                    "to_unit": TextFact(value=target.plural),
                },
            )
        if abs(value) >= 10**parser.MAX_RESULT_DIGITS:
            return Outcome(key="core.maths.error.too_large", severity="warning")
        if target.id == "gas_mark":
            to_text = _GAS_MARK_WORDS.get(value, str(value.numerator))
        else:
            to_text = significant(value)
            approximate = approximate or Fraction(Decimal(to_text)) != value
        from_text, _ = spoken(amount, exact=True)
        facts: dict[str, Fact] = {
            "from": NumberFact(value=from_text, unit=_name(source, from_text)),
            "to": NumberFact(value=to_text, unit=_name(target, to_text)),
        }
        if ingredient_text is not None:
            facts["ingredient"] = TextFact(value=ingredient_text.strip())
        if approximate:
            facts["approximate"] = TextFact(value="true")
        return Outcome(key="core.maths.converted", facts=facts)


def _is_sum(text: str) -> bool:
    """Whether some words are a sum, and only one."""
    fits = parser.has_number(text) and parser.is_arithmetic(text)
    return fits and not parser.is_several(text)


def _name(unit: units.Unit, said: str) -> str:
    """The unit's name after a number as it is said: about "1 metre", though it is 0.9997."""
    return unit.singular if said == "1" else unit.plural
