# Mealie Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Meals and recipes by voice, for homes with [Mealie](https://mealie.io/) (design 9.3): what is
planned today, this week or next, planning a meal, finding a recipe by its name or by what is in it,
reading out what a recipe or a planned meal needs, and putting that on the shopping list. Every reply
is in the character's own words.

["Add milk to the shopping list"](#the-shopping-list) is for [`core.skill.lists`](skill-lists.md), which works with
Mealie's lists as with any other, and needs nothing from this module.

## Status

Approved and built. Tested against a fake Home Assistant, and tried by text with Mealie 3.33.0 through
the development version of Home Assistant 2027.1, with a small cookbook made for it. Not tried with a
large cookbook, with Mealie on PostgreSQL, or with speech.

## Manifest summary

| Field             | Value                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| ----------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `core.skill.mealie`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| Kinds             | `skill`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| Module API        | 0 (internal)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| Isolation         | `in_process`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| Resources         | Negligible                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| Tools             | `core.meals.planned`, `core.meals.plan`, `core.recipes.find`, `core.recipes.ingredients`, `core.recipes.add_to_list`                                                                                                                                                                                                                                                                                                                                                                                                                     |
| Outcomes          | `core.meals.planned`, `core.meals.ahead`, `core.meals.nothing_planned`, `core.meals.nothing_ahead`, `core.meals.added`, `core.meals.already`, `core.meals.no_recipe`, `core.meals.which_day`, `core.recipes.found`, `core.recipes.not_found`, `core.recipes.which`, `core.recipes.similar`, `core.recipes.for_which`, `core.recipes.ingredients`, `core.recipes.no_ingredients`, `core.recipes.put_on_list`, `core.recipes.on_list`, `core.recipes.adding`, `core.recipes.partly_on_list`, `core.recipes.no_list`, `core.recipes.failed` |
| Network           | None of its own (Home Assistant through the core)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| Home Assistant    | Actions `mealie.get_mealplan`, `set_mealplan`, `get_recipes`, `get_recipe` and `add_ingredient`; the entity registry (`config/entity_registry/list_for_display` and `get_entries`)                                                                                                                                                                                                                                                                                                                                                       |
| Secrets           | None                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| Locales           | `en` at first                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| Runtime libraries | None beyond the core's                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |

## User experience

| Said                                                                  | Tool                       | What happens                                                                |
| --------------------------------------------------------------------- | -------------------------- | --------------------------------------------------------------------------- |
| "What's for dinner?", "what's for lunch tomorrow?"                    | `core.meals.planned`       | Says what is planned for that meal                                          |
| "What are we eating on Friday?"                                       | `core.meals.planned`       | Says every meal of that day, each with what it is for                       |
| "What are we eating this week?", "what's on the menu at the weekend?" | `core.meals.planned`       | Says each day with what is planned on it                                    |
| "Plan the lasagne for Friday", "let's have pizza for dinner tomorrow" | `core.meals.plan`          | Adds it to that day's plan, as dinner unless another meal is named          |
| "Add pancakes to the meal plan"                                       | `core.meals.plan`          | Asks for which day                                                          |
| "Do we have a recipe for lasagne?", "find me a lasagne recipe"        | `core.recipes.find`        | Names up to three, and says how many more there are                         |
| "What can I make with chicken and leeks?"                             | `core.recipes.find`        | Names recipes with all of that in them                                      |
| "What do I need for the lasagne?", "what's in the tomato soup?"       | `core.recipes.ingredients` | Reads out the ingredients                                                   |
| "What do we need for tonight's dinner?"                               | `core.recipes.ingredients` | Reads out those of everything planned for that meal                         |
| "Add the ingredients for lasagne to the shopping list"                | `core.recipes.add_to_list` | Adds each ingredient, and says so                                           |
| "Make a shopping list for this week"                                  | `core.recipes.add_to_list` | Adds the ingredients of everything planned for those days                   |
| "What do we need to buy for this week?"                               | `core.recipes.add_to_list` | Says how many ingredients that is, and asks whether to put them on the list |

### Which meal

- A day is today, tomorrow, the day after or the next day of that name, which may be today, in the
  household's time zone; "next Friday" is the one of next week. "This week" is the seven days from
  today, "next week" goes from Monday to Sunday.
- "Tonight" and "Friday evening" mean dinner when no meal is named. "Tea" and "supper" are dinner, and
  "pudding" is dessert.
- Asked without a day about a meal whose hour has passed, the next day's is meant: "what's for lunch?"
  at five in the afternoon is about tomorrow. Breakfast is over at 11, lunch at 15 and dinner at 22.
- A side, a drink and a dessert belong to that day's dinner, or to its lunch when there is no dinner.
  "What's for dinner?" names them too.

### Planning a meal

- Planning adds to a day and never replaces what is there. What was planned for that meal already is
  said; the same thing is not added twice. Changing or removing a planned meal is done in Mealie.
- A meal needs no recipe. When there is none of that name the character asks whether to write it down
  all the same, so that a mishearing is not planned, and "fish and chips" can be.

### Which recipe

- A recipe is meant by its name, or by words of it: "the lasagne". Singular and plural, accents, small
  words, spellings much like it ("lasagna") and one word said as two ("cheese cake") are the same.
- When several match and one is needed, the character names up to three and asks which (design 6.5).
  The answer is a recipe's name or what sets it apart: "the vegetable one".
- When none matches but up to three share a word with what was asked, the character asks whether one
  of them is meant, and never uses it unasked: "chicken curry" is not "Chicken pie".
- "It", "that", "them" and the ingredients of nothing in particular are the recipes last spoken of on
  that satellite, or in that conversation of a text client, for ten minutes: "what's for dinner?",
  "add the ingredients to the shopping list". Of several that were found the character asks which. With
  nothing spoken of, "it" is left to others, and "what are the ingredients?" is asked back. "What do we need?" is
  about the shopping list when a list was spoken of since.
- "What's in …?" may be about anything, so it is only answered when a recipe has such a name, and
  never for the name of a room or a floor.
- The reply names the recipe that was used, so that a mishearing is obvious.
- Recipe names are free speech, so they need a free-speech upstream STT (design 7.1).

### Ingredients

- Amounts are read as words: "1 ½ tbsp" is "1 and a half tablespoons", "2 x 400g tins" is "two
  400 gram tins". Quantities are those of the recipe as written. Nothing is scaled.
- A week's ingredients are too many to read out, so for more than three recipes the character asks which.
- When not all ingredients are on the list after five seconds, the character says that it is putting
  them there and goes on. If that then fails, it says so on the satellite where it was asked.

**On a display.** Opening a recipe on a screen is the display client's own command (ADR-009,
[`core.skill.display`](skill-display.md)), so it works only where a client offers one. There, that skill
also finds recipes, and "it" is the recipe that is open. This module never tells a display what to show.

## Configuration

Optional:

- `shopping_list`: the Mealie list that ingredients go on. Default: the only one. The panel offers
  Mealie's lists by name, on the **Modules** page, while the module is on. If there are several and
  none is chosen, the character says so.

The module is off until the administrator switches it on. It then reports whether Home Assistant has
Mealie and whether Mealie answers, asking for the day's plan every 15 minutes.

## Integration

Home Assistant's [Mealie integration](https://www.home-assistant.io/integrations/mealie/), through
its actions, as the non-administrator user. It supports Mealie 3.7.0 and later.

- **Which Mealie.** The actions need the integration's entry ID. The module takes the entities whose
  platform is `mealie` from `config/entity_registry/list_for_display`, then their `config_entry_id`
  and names from `config/entity_registry/get_entries`; neither command needs an administrator. A
  home with two Mealie servers uses the one its chosen list belongs to.
- **The plan** comes from `get_mealplan` for the dates asked about. An entry is a recipe or a note with
  a title, and both are read out. The calendars Home Assistant makes from the plan are up to an hour
  old, so they are not used.
- **Finding a recipe by name** uses `get_recipes`. Mealie returns whatever has any one of the words in its
  name, its description or an ingredient's text, and knows no other spelling. So the module looks for the
  longest word, then for the beginnings of all of them, and compares the names itself. It sees the
  first 100 that Mealie returns, those with the word in their name first.
- **By what is in it.** Mealie's search also finds "licorice" for "rice", and does not look at the foods
  of ingredients that were typed in by hand. So the module reads what the search finds, then the rest
  of a cookbook of up to 60 recipes, six at a time and for three seconds at most. A recipe that was
  found and could not be read in that time is named all the same.
- **Ingredients** come from `get_recipe`. Each goes on the list with one `add_ingredient` call, with its
  food, unit and quantity when Mealie knows them, so that Mealie adds up what several recipes need, and
  otherwise as a note. Every call also refreshes the list, so a call takes from 70 to 450 ms.
- **Limits on control** are those of `core.skill.homeassistant` (ADR-012): a list that its patterns deny is
  not used, and is not named.

### The shopping list

"Add milk to the shopping list" is answered by [`core.skill.lists`](skill-lists.md), which finds Mealie's list by its
name or by the choice in its settings. This module's own requests use the list of its own setting, whatever it is
called. A home with several lists for shopping should choose the same one in both.

"Add it to the shopping list" is about the recipe that was last spoken of, unless something for a list was named within
the last minute.

With `core.skill.lists` off, Home Assistant's own command answers. It finds a to-do list by its name or an alias, so
Mealie's list needs to be called "Shopping list", or to have that as an alias, in Home Assistant, where it must be
exposed to Assist. Without a list of that name Home Assistant looks for its own Shopping List integration, and fails
when that is not set up.

### Why not Mealie's own API

Mealie's REST API offers the same requests and more. Using it would give Seneschal a second address
and a long-lived token to keep, for a server that Home Assistant already knows. The cost of using
Home Assistant is that a home must set up its Mealie integration first.

## Privacy

The recipe or meal asked for goes to Mealie through Home Assistant. The module keeps the recipes last
spoken of in each place in memory for ten minutes, for "it", and nothing else. It writes no recipe or
meal names to its logs.

## Health and fallback

| Health     | Examples                                                                                   | Behaviour and fallback                                                                                                     |
| ---------- | ------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------- |
| `degraded` | Home Assistant has no Mealie, Mealie does not answer, or the chosen list is gone or denied | Requests give `core.recipes.failed`, or `core.recipes.no_list` for the list; Home Assistant's own list commands still work |
| `down`     | Home Assistant unreachable                                                                 | `core.ha.unavailable`                                                                                                      |

A question about a recipe that Mealie does not have is passed on, as "what do I need for school?" may
be about something else. The character says that there is no such recipe when nobody else understands it.

## Future work

- "What should we have for dinner?": suggesting a recipe. Home Assistant's `set_random_mealplan` picks one
  by Mealie's own rules.
- Changing or removing a planned meal, with `update_mealplan` and `delete_mealplan`.
- Reading a recipe's steps aloud, one at a time, and scaling it for a number of people.
- Saving a recipe from a web address, once there is a text surface to paste one into.

## Definition of done

- [x] Each sentence above reaches its tool, and "add milk to the shopping list" none of them.
- [x] Each tool calls its action with the right entry, dates and recipe, against a fake Home Assistant.
- [x] No plan, no match, similar names, several matches, several lists and a slow list each have their own
      reply.
- [x] Planning a meal leaves what was already planned that day in place, and nothing is planned under a
      name that was not said.
- [x] A list the administrator's patterns deny is never used.
- [x] A long list is finished after the reply, and a failure is told where it was asked for.
- [x] Each shipped character has lines for every outcome.
- [x] Tried against a real Mealie through Home Assistant.
