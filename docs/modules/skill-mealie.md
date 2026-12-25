# Mealie Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Meals and recipes by voice, for homes with [Mealie](https://mealie.io/) (design 9.3): what is
planned, finding a recipe, planning a meal, and putting a recipe's ingredients on the shopping list.

"Add milk to the shopping list" stays with Home Assistant, whose own command works with Mealie's
lists. It needs nothing from this module.

## Status

Draft, awaiting approval

## Manifest summary

| Field             | Value                                                                                                                                                                                                                                             |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `skill.mealie`                                                                                                                                                                                                                                    |
| Kinds             | `skill`                                                                                                                                                                                                                                           |
| Module API        | 0 (internal)                                                                                                                                                                                                                                      |
| Isolation         | `in_process`                                                                                                                                                                                                                                      |
| Resources         | Negligible                                                                                                                                                                                                                                        |
| Tools             | `meals.planned`, `meals.plan`, `recipes.find`, `recipes.ingredients`, `recipes.add_to_list`                                                                                                                                                       |
| Outcomes          | `meals.planned`, `meals.nothing_planned`, `meals.added`, `recipes.found`, `recipes.not_found`, `recipes.which`, `recipes.ingredients`, `recipes.no_ingredients`, `recipes.on_list`, `recipes.partly_on_list`, `recipes.no_list`, `recipes.failed` |
| Network           | None of its own (Home Assistant through the core)                                                                                                                                                                                                 |
| Home Assistant    | Actions `mealie.get_mealplan`, `set_mealplan`, `get_recipes`, `get_recipe` and `add_ingredient`; the entity registry's display list, and the entry of one Mealie entity                                                                           |
| Secrets           | None                                                                                                                                                                                                                                              |
| Locales           | `en` at first                                                                                                                                                                                                                                     |
| Runtime libraries | None beyond the core's                                                                                                                                                                                                                            |

## User experience

| Said                                                   | Tool                  | What happens                                                     |
| ------------------------------------------------------ | --------------------- | ---------------------------------------------------------------- |
| "What's for dinner?", "what's for lunch tomorrow?"     | `meals.planned`       | Says what is planned for that meal                               |
| "What are we eating on Friday?"                        | `meals.planned`       | Says every meal planned that day                                 |
| "Plan the lasagne for Friday"                          | `meals.plan`          | Adds it to Friday's plan as dinner, unless another meal is named |
| "Do we have a recipe for lasagne?"                     | `recipes.find`        | Names up to three that match, and says how many more there are   |
| "What do I need for the lasagne?"                      | `recipes.ingredients` | Reads out the ingredients                                        |
| "Add the ingredients for lasagne to the shopping list" | `recipes.add_to_list` | Adds each ingredient, and says how many                          |

- When several recipes match and one is needed, the character asks which (design 6.5).
- The reply names the recipe that was used, so that a mishearing is obvious.
- Planning adds to a day and never replaces what is there. Changing or removing a planned meal is
  done in Mealie.
- "The shopping list" is the only Mealie list, or the one chosen in the settings. If there are
  several and none is chosen, the character says so.
- Recipe names are free speech, so they need a free-speech upstream STT (design 7.1).

**On a display.** Opening a recipe on a screen is the display client's own command (ADR-009,
[`skill.display`](skill-display.md)), so it works only where a client offers one. This module has no
sentence for it and never tells a display what to show.

## Configuration

Optional:

- `shopping_list`: the Mealie list that ingredients go on. Default: the only one.

The module is off until the administrator switches it on. It then reports whether Home Assistant has
Mealie.

## Integration

Home Assistant's [Mealie integration](https://www.home-assistant.io/integrations/mealie/), through
its actions, as the non-administrator user. It supports Mealie 3.7.0 and later. This was read from
Home Assistant's development source on 25 December 2026, not tried:

- **Which Mealie.** The actions need the integration's entry ID. The module takes an entity whose
  platform is `mealie` from `config/entity_registry/list_for_display`, then its `config_entry_id` from
  `config/entity_registry/get`; neither command needs an administrator. A home with two Mealie
  servers uses the one its chosen list belongs to.
- **The plan** comes from `get_mealplan` for the dates asked about. An entry is a recipe or a note with
  a title, and both are read out. The calendars Home Assistant makes from the plan are up to an hour
  old, so they are not used.
- **Finding a recipe** uses `get_recipes` with the name as `search_terms`. An exact name wins over
  other matches.
- **Ingredients** come from `get_recipe`. Each goes on the list with one `add_ingredient` call, with its
  food, unit and quantity when Mealie knows them and otherwise as a note. Every call also refreshes the
  list, so a long recipe takes a while. If the calls are not finished after 10 seconds, the module
  stops and gives `recipes.partly_on_list` with how many were added.
- **Quantities** are those of the recipe as written. Nothing is scaled.
- **Limits on control** are those of `skill.homeassistant` (ADR-012): a list that its patterns deny is
  not used, and is not named.

### Why not Mealie's own API

Mealie's REST API offers the same requests and more. Using it would give Seneschal a second address
and a long-lived token to keep, for a server that Home Assistant already knows. The cost of using
Home Assistant is that a home must set up its Mealie integration first.

## Privacy

The recipe or meal asked for goes to Mealie through Home Assistant. The module keeps nothing, and
writes no recipe or meal names to its logs.

## Health and fallback

| Health     | Examples                                                | Behaviour and fallback                                                        |
| ---------- | ------------------------------------------------------- | ----------------------------------------------------------------------------- |
| `degraded` | Home Assistant has no Mealie, or Mealie does not answer | Requests give `recipes.failed`; Home Assistant's own list commands still work |
| `down`     | Home Assistant unreachable                              | `ha.unavailable`                                                              |

## Future work

- "Surprise me": Home Assistant's `set_random_mealplan` picks a meal by Mealie's own rules.
- Saving a recipe from a web address, once there is a text surface to paste one into.
- Reading a recipe's steps aloud, one at a time.
- Scaling a recipe for a number of people.

## Definition of done

- [ ] Each sentence above reaches its tool, and "add milk to the shopping list" still goes to Home
      Assistant.
- [ ] Each tool calls its action with the right entry, dates and recipe, against a fake Home Assistant.
- [ ] No plan, no match, several matches, several lists and a slow list each have their own reply.
- [ ] Planning a meal leaves what was already planned that day in place.
- [ ] A list the administrator's patterns deny is never used.
- [ ] Each shipped character has lines for every outcome.
- [ ] Tried against a real Mealie through Home Assistant.
