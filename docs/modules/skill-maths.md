# Maths Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Answers arithmetic and converts measurements ("what's 17 percent of 240", "200 grams in
ounces", "180 Celsius in Fahrenheit") in the character's own words, from typed facts. Home
Assistant's own agent does neither, and both work offline.

## Status

Approved

## Manifest summary

| Field             | Value                                                                                                                                                                                                                                                                                                                                                   |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `core.skill.maths`                                                                                                                                                                                                                                                                                                                                      |
| Kinds             | `skill`                                                                                                                                                                                                                                                                                                                                                 |
| Module API        | 0 (internal)                                                                                                                                                                                                                                                                                                                                            |
| Isolation         | `in_process`                                                                                                                                                                                                                                                                                                                                            |
| Resources         | Negligible                                                                                                                                                                                                                                                                                                                                              |
| Tools             | `core.maths.calculate` (a spoken expression), `core.maths.convert` (an amount, a unit, a target unit and an optional ingredient)                                                                                                                                                                                                                        |
| Outcomes          | `core.maths.result` (expression, result, approximate); `core.maths.converted` (from quantity, to quantity, ingredient, approximate); `core.maths.error.not_understood`; `core.maths.error.divide_by_zero`; `core.maths.error.too_large`; `core.maths.error.incompatible_units` (from unit, to unit); `core.maths.error.unknown_ingredient` (ingredient) |
| Network           | None                                                                                                                                                                                                                                                                                                                                                    |
| Home Assistant    | None                                                                                                                                                                                                                                                                                                                                                    |
| Secrets           | None                                                                                                                                                                                                                                                                                                                                                    |
| Locales           | `en` in v1                                                                                                                                                                                                                                                                                                                                              |
| Runtime libraries | None beyond the core's: the parser and the unit table are the module's own, using the standard library's `decimal` and `fractions`                                                                                                                                                                                                                      |

## User experience

- **Arithmetic:** plus, minus, times, divided by, percent and percent of, squared, cubed, to the
  power of, square root of, and fractions said as words ("a third of 90"). "What's 12 times 7?",
  "what's 15 percent of 80?", "what's 20 percent off 60?", "what's the square root of 144?". "And" adds two numbers ("five and six");
  between two sums it makes two requests of them ("six times seven and eight times nine", design 6.6).
- **Conversions:** "how many ounces in 200 grams?", "convert 5 miles to kilometres", "what's 180
  Celsius in Fahrenheit?", "how many millilitres in a cup?". Units, by dimension:

  | Dimension   | Units                                                                                      |
  | ----------- | ------------------------------------------------------------------------------------------ |
  | Length      | millimetre, centimetre, metre, kilometre, inch, foot, yard, mile                           |
  | Mass        | milligram, gram, kilogram, tonne, ounce, pound, stone                                      |
  | Volume      | millilitre, litre, teaspoon, tablespoon, fluid ounce, cup, pint, quart, gallon             |
  | Temperature | Celsius, Fahrenheit, kelvin, and gas mark                                                  |
  | Speed       | kilometres per hour, miles per hour, metres per second                                     |
  | Area        | square metre, square foot, acre, hectare                                                   |

- **UK and US measures.** Pints, quarts, gallons and fluid ounces differ between the UK
  (imperial) and the US; cups and tablespoons differ too. They follow the locale's system (UK for
  en-GB) unless the request names one ("US pints"), and the panel can change the default.
- **Answers are rounded for speech:** three significant figures for conversions and inexact
  results, marked approximate so the character can say "about". Exact results are said exactly
  ("84", "a quarter").
- **Volume to weight and back** for a few ingredients: "how many grams in a cup of flour?",
  "300 grams of milk in millilitres". These answers are always approximate, so the character says
  "about". Without an ingredient a volume-to-weight request gives
  `core.maths.error.incompatible_units`, and with one not in the table
  `core.maths.error.unknown_ingredient`; the character says why.

## Configuration

Optional:

- `system`: `uk` or `us` for pints, quarts, gallons, fluid ounces, cups and spoons; default from
  the locale (`uk` for en-GB, `us` for en-US).
- `cup`: `metric` (250 ml) or `us` (about 237 ml); default `metric` for en-GB, `us` for en-US.

## Integration

- **Sentences.** Template intents ([core.intent.templates](intent-templates.md)):
  - conversion forms with number, unit and ingredient slots ("how many {unit} in {n} {unit}",
    "convert {n} {unit} to {unit}", "{n} {unit} of {ingredient} in {unit}");
  - free-text forms ("what is {expression}", "calculate {expression}", hassil wildcards), parsed
    by the module.

  Units are a hassil list of each locale's spoken names, singular and plural, with abbreviations
  as transcripts give them ("kg", "°F").
- **Declining.** A free-text form also catches questions that are not arithmetic ("what's the
  temperature in the kitchen", "what's 5 minutes from now"). When the words hold no number, or hold
  a word that is not a number or an operator, they are not for `core.maths.calculate`. The module says so
  before it is called, and the router passes the request to Home Assistant's agent. Only a request made wholly
  of maths words that still does not parse ("12 plus") gets `core.maths.error.not_understood`.
- **Parser.** A small recursive-descent parser over the transcript's words and digits, with the
  usual precedence; numbers as digits or words, decimals and spoken fractions. It never executes
  code. Arithmetic is exact (`Fraction`, `Decimal`) and rounded only when spoken.
- **Limits.** Inputs of at most 15 significant digits; exponents limited so that a result has at
  most 30 digits; otherwise `core.maths.error.too_large`. A request cannot make the module work for
  long.
- **Units.** A table of exact conversion factors to SI units, and offsets for temperatures, with
  the UK and US variants listed separately. Gas marks map to their usual oven temperatures.
- **Densities.** A small table, each entry approximate, used only to convert between volume and
  weight:

  | Ingredient                   | Density   | Notes                                                                           |
  | ---------------------------- | --------- | ------------------------------------------------------------------------------- |
  | Water                        | 1.00 g/ml | At room temperature                                                             |
  | Milk                         | 1.03 g/ml | Whole or semi-skimmed; the difference is under 1%                               |
  | Flour (plain or all-purpose) | 0.53 g/ml | Spooned and levelled, about 125 g per US cup; sifted is lighter, packed heavier |
  | Sugar (granulated or caster) | 0.85 g/ml | About 200 g per US cup; icing sugar is lighter, packed brown sugar heavier      |
  | Butter                       | 0.96 g/ml | Solid, pressed into the measure: about 227 g per US cup                         |

  Ingredients are a hassil list of their spoken names ("flour", "plain flour", "all-purpose
  flour", "milk", "water", "sugar", "caster sugar", "butter").
- **Facts.** `Number` (an exact value, formatted for speech by the responder in the request's
  locale) and `Quantity` (a number with a unit and its spoken name, singular or plural).

## Privacy

None. Requests are computed in memory and not kept beyond the request trace.

## Health and fallback

| Health     | Examples               | Behaviour and fallback                                          |
| ---------- | ---------------------- | --------------------------------------------------------------- |
| `degraded` | None expected          | —                                                               |
| `down`     | Module failed to start | Requests go to Home Assistant's agent, which says it can't help |

## Future work

- More ingredients in the density table (icing sugar, brown sugar, rice, oats), each marked
  approximate.
- Date arithmetic ("what's the date in three weeks?"), with `core.skill.clock`.
- More dimensions on request (pressure, energy, data sizes).

## Definition of done

- [x] Arithmetic follows the usual precedence, is exact, and rounds only for speech; tested
      against a table of spoken requests and answers.
- [x] Every unit converts to every other of its dimension, both ways, against published factors;
      UK and US measures differ where they should; temperatures convert with their offsets.
- [x] Volume and weight convert both ways for each ingredient in the table, always marked
      approximate; a volume-to-weight request without an ingredient, or with one not in the
      table, gives its error outcome.
- [x] Division by zero and inputs over the limits give their error outcomes; no input makes the
      parser run long or execute anything (property-based tests).
- [x] Spoken requests, as faster-whisper transcribes them (digits, words, symbols such as "%"
      and "°F"), parse to the intended expression or conversion.
- [x] The default character has lines for each outcome.
