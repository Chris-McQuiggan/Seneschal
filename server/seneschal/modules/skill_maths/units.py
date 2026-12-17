"""Units, exact factors to a base unit per dimension, and ingredient densities.

Factors are exact (`Fraction` from the published definitions): the inch is 25.4 mm, the pound
0.45359237 kg, the UK gallon 4.54609 l and the US gallon 231 cubic inches. Units that differ
between the UK and the US are listed twice; `pint`, `cup` and the like resolve to one of them by
the skill's settings unless the request names a system.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

F = Fraction


@dataclass(frozen=True)
class Unit:
    id: str
    dimension: str
    factor: Fraction  # base units per one of this unit (not used for temperatures)
    singular: str
    plural: str


# Bases: metre, gram, millilitre, square metre, metre per second.
_US_GALLON_ML = F("231") * F("16.387064")  # 231 cubic inches, exactly 3785.411784 ml
_UNITS = [
    # Length
    Unit("mm", "length", F(1, 1000), "millimetre", "millimetres"),
    Unit("cm", "length", F(1, 100), "centimetre", "centimetres"),
    Unit("m", "length", F(1), "metre", "metres"),
    Unit("km", "length", F(1000), "kilometre", "kilometres"),
    Unit("inch", "length", F("0.0254"), "inch", "inches"),
    Unit("foot", "length", F("0.3048"), "foot", "feet"),
    Unit("yard", "length", F("0.9144"), "yard", "yards"),
    Unit("mile", "length", F("1609.344"), "mile", "miles"),
    # Mass
    Unit("mg", "mass", F(1, 1000), "milligram", "milligrams"),
    Unit("g", "mass", F(1), "gram", "grams"),
    Unit("kg", "mass", F(1000), "kilogram", "kilograms"),
    Unit("tonne", "mass", F(1_000_000), "tonne", "tonnes"),
    Unit("oz", "mass", F("453.59237") / 16, "ounce", "ounces"),
    Unit("lb", "mass", F("453.59237"), "pound", "pounds"),
    Unit("stone", "mass", F("453.59237") * 14, "stone", "stone"),
    # Volume
    Unit("ml", "volume", F(1), "millilitre", "millilitres"),
    Unit("l", "volume", F(1000), "litre", "litres"),
    Unit("tsp_uk", "volume", F(5), "teaspoon", "teaspoons"),
    Unit("tsp_us", "volume", _US_GALLON_ML / 768, "US teaspoon", "US teaspoons"),
    Unit("tbsp_uk", "volume", F(15), "tablespoon", "tablespoons"),
    Unit("tbsp_us", "volume", _US_GALLON_ML / 256, "US tablespoon", "US tablespoons"),
    Unit("floz_uk", "volume", F("4546.09") / 160, "fluid ounce", "fluid ounces"),
    Unit("floz_us", "volume", _US_GALLON_ML / 128, "US fluid ounce", "US fluid ounces"),
    Unit("cup_metric", "volume", F(250), "cup", "cups"),
    Unit("cup_us", "volume", _US_GALLON_ML / 16, "US cup", "US cups"),
    Unit("pint_uk", "volume", F("4546.09") / 8, "pint", "pints"),
    Unit("pint_us", "volume", _US_GALLON_ML / 8, "US pint", "US pints"),
    Unit("quart_uk", "volume", F("4546.09") / 4, "quart", "quarts"),
    Unit("quart_us", "volume", _US_GALLON_ML / 4, "US quart", "US quarts"),
    Unit("gallon_uk", "volume", F("4546.09"), "gallon", "gallons"),
    Unit("gallon_us", "volume", _US_GALLON_ML, "US gallon", "US gallons"),
    # Temperature (converted with offsets, below)
    Unit("c", "temperature", F(1), "degree Celsius", "degrees Celsius"),
    Unit("f", "temperature", F(1), "degree Fahrenheit", "degrees Fahrenheit"),
    Unit("k", "temperature", F(1), "kelvin", "kelvin"),
    Unit("gas_mark", "temperature", F(1), "gas mark", "gas mark"),
    # Speed
    Unit("kph", "speed", F(1000, 3600), "kilometre per hour", "kilometres per hour"),
    Unit("mph", "speed", F("1609.344") / 3600, "mile per hour", "miles per hour"),
    Unit("mps", "speed", F(1), "metre per second", "metres per second"),
    # Area
    Unit("sqm", "area", F(1), "square metre", "square metres"),
    Unit("sqft", "area", F("0.3048") ** 2, "square foot", "square feet"),
    Unit("acre", "area", F("0.3048") ** 2 * 43560, "acre", "acres"),
    Unit("hectare", "area", F(10_000), "hectare", "hectares"),
]

UNITS: dict[str, Unit] = {u.id: u for u in _UNITS}

#: Unit IDs whose UK or US meaning comes from the settings: id -> (uk, us).
BY_SYSTEM: dict[str, tuple[str, str]] = {
    "tsp": ("tsp_uk", "tsp_us"),
    "tbsp": ("tbsp_uk", "tbsp_us"),
    "floz": ("floz_uk", "floz_us"),
    "pint": ("pint_uk", "pint_us"),
    "quart": ("quart_uk", "quart_us"),
    "gallon": ("gallon_uk", "gallon_us"),
}
CUP = ("cup_metric", "cup_us")

#: The usual oven temperatures of gas marks, in degrees Celsius.
GAS_MARKS: dict[Fraction, int] = {
    F(1, 4): 110,
    F(1, 2): 120,
    F(1): 140,
    F(2): 150,
    F(3): 170,
    F(4): 180,
    F(5): 190,
    F(6): 200,
    F(7): 220,
    F(8): 230,
    F(9): 240,
}

#: Grams per millilitre, each approximate.
DENSITIES: dict[str, Fraction] = {
    "water": F("1.00"),
    "milk": F("1.03"),
    "flour": F("0.53"),
    "sugar": F("0.85"),
    "butter": F("0.96"),
}
INGREDIENT_NAMES: dict[str, str] = {
    "water": "water",
    "milk": "milk",
    "whole milk": "milk",
    "semi-skimmed milk": "milk",
    "semi skimmed milk": "milk",
    "flour": "flour",
    "plain flour": "flour",
    "all-purpose flour": "flour",
    "all purpose flour": "flour",
    "sugar": "sugar",
    "caster sugar": "sugar",
    "granulated sugar": "sugar",
    "butter": "butter",
}


def resolve(unit_id: str, system: str, cup: str) -> Unit | None:
    if unit_id in UNITS:
        return UNITS[unit_id]
    if unit_id in BY_SYSTEM:
        uk, us = BY_SYSTEM[unit_id]
        return UNITS[us if system == "us" else uk]
    if unit_id == "cup":
        return UNITS[CUP[1] if cup == "us" else CUP[0]]
    return None


def to_celsius(value: Fraction, unit: str) -> Fraction | None:
    match unit:
        case "c":
            return value
        case "f":
            return (value - 32) * F(5, 9)
        case "k":
            return value - F("273.15")
        case "gas_mark":
            celsius = GAS_MARKS.get(value)
            return F(celsius) if celsius is not None else None
        case _:
            return None


def from_celsius(value: Fraction, unit: str) -> Fraction | None:
    match unit:
        case "c":
            return value
        case "f":
            return value * F(9, 5) + 32
        case "k":
            return value + F("273.15")
        case "gas_mark":
            return min(GAS_MARKS, key=lambda mark: (abs(GAS_MARKS[mark] - value), mark))
        case _:
            return None
