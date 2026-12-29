# Random Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Leaves something to chance: a coin, dice, a number, or a choice between things someone names.
Home Assistant's own agent does none of these.

## Status

Approved

## Manifest summary

| Field             | Value                                                                                                                                                                                                                                                                               |
| ----------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `core.skill.random`                                                                                                                                                                                                                                                                 |
| Kinds             | `skill`                                                                                                                                                                                                                                                                             |
| Module API        | 0 (internal)                                                                                                                                                                                                                                                                        |
| Isolation         | `in_process`                                                                                                                                                                                                                                                                        |
| Resources         | Negligible                                                                                                                                                                                                                                                                          |
| Tools             | `core.random.coin`, `core.random.dice` (how many, how many sides), `core.random.number` (lowest, highest), `core.random.pick` (the choices)                                                                                                                                         |
| Outcomes          | `core.random.coin.heads`, `core.random.coin.tails`; `core.random.dice` (each die, total); `core.random.number` (number, lowest, highest); `core.random.pick` (the choice, the others); `core.random.error.range` (lowest, highest); `core.random.error.too_many` (the most allowed) |
| Network           | None                                                                                                                                                                                                                                                                                |
| Home Assistant    | None                                                                                                                                                                                                                                                                                |
| Secrets           | None                                                                                                                                                                                                                                                                                |
| Locales           | `en` in v1                                                                                                                                                                                                                                                                          |
| Runtime libraries | None beyond the core's: the standard library's `secrets`                                                                                                                                                                                                                            |

## User experience

| Said                                  | What happens                   | Isabeau might say            |
| ------------------------------------- | ------------------------------ | ---------------------------- |
| "Flip a coin", "heads or tails?"      | Heads or tails                 | "Tails. I have swept it up." |
| "Roll a dice", "roll a d20"           | One die, six-sided unless said | "Fourteen."                  |
| "Roll two dice", "roll 3 d 6"         | Each die and the total         | "A four and a two: six."     |
| "Pick a number between 8 and 20"      | 8 to 20, both included         | "Seventeen."                 |
| "A random number up to 100"           | 1 to 100, both included        | "Sixty-three."               |
| "Give me a random number"             | 1 to 10                        | "Seven. Naturally."          |
| "Pick between pizza, curry and pasta" | One of them                    | "Curry. Use a tablecloth."   |

- Every result is equally likely, and nothing about earlier ones is remembered.
- "Between 20 and 8" is taken as 8 to 20. Whole numbers only, from minus to plus a thousand
  million; anything else is refused in words. Up to 20 dice, of 2 to 1,000 sides, are rolled at once.
- The words said for a choice are said back as they were heard. A choice needs at least two. With no
  "or" and no commas in what speech-to-text wrote, only "and" separates them.
- "Pick" is matched only with choices or a number, so that "pick a song" is still left to others.
- The character's lines never hint at a result that was not drawn: the outcome holds it as a fact.

## Configuration

None.

## Privacy

None. What was drawn is kept only as the request's trace is.

## Health and fallback

| Health     | Examples               | Behaviour and fallback                       |
| ---------- | ---------------------- | -------------------------------------------- |
| `degraded` | None expected          | —                                            |
| `down`     | Module failed to start | The request goes to Home Assistant, as today |

## Future work

- Drawing a person from the household ("whose turn is it to wash up?").

## Definition of done

- [x] Each example above gives its outcome, and both ends of a range can be drawn.
- [x] Ranges the wrong way round, too wide, or not whole numbers are answered in words.
- [x] Each shipped character has lines for every outcome.
