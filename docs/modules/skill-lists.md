# Lists Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

The shopping list, the to-do list and any other list of the home, by voice: what is on it, several things at
once, what is done, and clearing it. The lists are Home Assistant's
[to-do lists](https://www.home-assistant.io/integrations/todo/), so they are the same on a phone, on a display
and in the shop.

Home Assistant's own agent puts one thing on a list, and ticks it off or removes it when it is said exactly as it is
written. It cannot say what is on a list, and "milk, eggs and bread" becomes one thing of that name.

## Status

Approved and built. Tested against a fake Home Assistant, and tried by text through the development version of
Home Assistant 2027.1 with its own shopping list, a local list and Mealie's. Not tried with speech.

## Manifest summary

| Field             | Value                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| ----------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `core.skill.lists`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| Kinds             | `skill`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| Module API        | 0 (internal)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| Isolation         | `in_process`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| Resources         | Negligible                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| Tools             | `core.lists.add` (things, list, day), `core.lists.read` (list, day), `core.lists.mine` (the same for the list of whoever asks), `core.lists.has` (thing, list), `core.lists.done` (things, list), `core.lists.remove` (things, list), `core.lists.clear` (list, all or what is done), `core.lists.which`, `core.lists.undo`, `core.lists.other` (the last request for another list)                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| Outcomes          | `core.lists.added` (`.day`, `.some`, `.partly`, `.instead`, `.moved`), `core.lists.already`, `core.lists.no_dates`; `core.lists.on_it` (`.more` asks, `.rest`, `.day`, `.late`), `core.lists.empty` (`.day`, `.days`, `.late`, `.done`), `core.lists.count` (`.day`, `.days`), `core.lists.amount`; `core.lists.yes` (`.amount`, `.some`), `core.lists.no` (`.done`, `.near`); `core.lists.done` (`.some`, `.instead`, `.all`, `.already`), `core.lists.removed` (`.some`, `.instead`), `core.lists.cleared` (`.done`), `core.lists.back`, `core.lists.nothing_back`; `core.lists.clear_all`, `core.lists.which_thing` (`.one`), `core.lists.which_list`, `core.lists.what` and `core.lists.add_it`, which ask; `core.lists.not_on_it`, `core.lists.no_list` (`.new`), `core.lists.lists`, `core.lists.private`, `core.lists.fixed`, `core.lists.failed` |
| Network           | None of its own (Home Assistant through the core)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| Home Assistant    | Command `todo/item/list`; the states and the names of the lists (`get_states`, `config/entity_registry/get_entries`); actions `todo.add_item`, `todo.update_item`, `todo.remove_item` and `todo.remove_completed_items`, on lists that the list of patterns allows                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| Secrets           | None                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| Locales           | `en` at first                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| Runtime libraries | None beyond the core's                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |

## User experience

| Said                                                                                               | What happens                                                                                          |
| -------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| "Add milk to the shopping list", "put some eggs on the list", "we need bread", "we're out of rice" | It is on the list. What was there already is not added again, and the character says so               |
| "Add milk, eggs and bread to the shopping list"                                                    | Three things                                                                                          |
| "And butter", "jam too"                                                                            | One more, just after another                                                                          |
| "What's on the shopping list?"                                                                     | Reads out what is to be bought: up to eight things, then how many more there are and whether to go on |
| "Is milk on the list?", "do we need milk and bananas?"                                             | Yes or no for each, with the amount: "Yes, two pints". "Add them" is then for what is missing         |
| "How many things are on the list?", "how many lemons do we need?"                                  | The number                                                                                            |
| "Tick off the milk", "we've got the eggs", "I've bought the bread and the butter"                  | They are done                                                                                         |
| "We've got everything"                                                                             | All of it is done, on the list that was just spoken of                                                |
| "Take the milk off the list"                                                                       | It is removed                                                                                         |
| "Clear the shopping list"                                                                          | The character says how many things that is, and asks first                                            |
| "Clear what we've got", "remove the ticked ones"                                                   | What is done is removed, without a question                                                           |
| "What do I have to do today?", "what's on my to-do list this week?"                                | What is due by then, and what is late                                                                 |
| "Add ring the plumber to my to-do list for Monday"                                                 | It is on the list for that day                                                                        |
| "Undo that", "no, oat milk", "no, the packing list"                                                | What was just done [is put right](#putting-it-right)                                                  |
| "Which lists do we have?"                                                                          | Their names                                                                                           |

### Which list

- **By its name** or an alias in Home Assistant: "the packing list", "the Christmas list". One that only sounds
  like it is taken too, and the reply says its real name.
- **"The shopping list"** is the one chosen in the settings, or else one with such a name, such as "Groceries".
  It needs no alias there, and may be any service's, such as Mealie's. A home that uses another one than Home
  Assistant's own "Shopping list", which a new home has, should choose it.
- **"The to-do list"**, "my tasks" and "what do I have to do?" are about the list chosen for that. A person can have
  one of their own; "my list" is then theirs, when Seneschal knows who is asking.
- **"The list"**, or none at all, is the one last spoken of there, for ten minutes, and else the shopping list.
- **What plainly belongs elsewhere goes there.** After the to-do list was read out, "we need bread" is still for the
  shopping list, and "add ring the school" after that one is for the to-do list. "And bread" goes on where the last
  thing went, and so does "add bread" when other food was just put on the to-do list by name.
- When two lists may be meant, the character asks which. For a list that the home does not have, it says which there
  are. A new list is made in Home Assistant.

### Which thing

- A thing on the list is found by its name, a part of it, its singular or plural: "milk" is "4 ½ cups milk", and
  "the eggs" is "Free-range eggs". When several fit, the character asks which. When what it finds is only like what
  was said, such as "Milk chocolate" for "the milk", it asks whether that is meant.
- What is on none of the lists that people mean is looked for on the others, but not on somebody's own.
- Before a thing, "some", "a", "the" and "any" are left out. An amount is kept: "two pints of milk". It makes
  another entry beside "Milk", because the list's own service may add the two up or not. "The milk" is then both.
- **Several things** are what is between commas, and on both sides of the last "and". Some are one thing all the
  same: "salt and pepper", "macaroni cheese", "fish and chips". These come with the module, and the administrator
  can add to them. With "no", an "or" stands between two things as well: "we've got no rice or jam".
- The reply names each thing by itself, so that a mishearing is obvious.
- What was ticked off before and is wanted again is put back, and not added a second time.
- What is said again within a minute, because the reply was not heard, changes nothing more.

### What people need

"We need bread", "we're out of rice" and "the milk is finished" are for a list when they are about something that
people buy, which the module knows from a list of its own. For anything else that somebody needs, the character asks:
"Shall I put a plumber on the shopping list?" "We need more light" is about no list, and neither is "the film is
finished".

A thing is put on the list once, however it is said: "we're out of milk, add it to the shopping list", "the fridge
is empty, add some butter to the list", and "I need to ring the dentist, put that on my to-do list", for which
nobody is rung.

### Days

- "For Monday", "tomorrow", "on the 5th" and "by Friday" give the thing that day. The weekend is Saturday, and the
  end of the week is Sunday.
- A time of the day stays in the words, because not every list can keep one: "Ring the plumber at three".
- When someone asks what there is to do today, or this week, what is late comes first.
- On a list without days the thing is put as it is, and the character says so.

### Putting it right

For a minute after something was done, in the same room:

| Said                                                                       | What happens                                                                                        |
| -------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| "Undo that", "take that off again", "put it back"                          | It is taken back, with all that the same sentence did. What was cleared is on the list again        |
| "No, oat milk", "I said flowers, not flour"                                | The one is off the list again, and the other is on it. So it is with what was ticked off or removed |
| "Actually not the butter"                                                  | Only that is off again                                                                              |
| "No, the packing list", "that should be on the packing list", "wrong list" | It is on that list, and off the other. "Undo that" puts it back on the first                        |
| "And on the packing list"                                                  | It is on both                                                                                       |

A question is asked again too: "is there any tape on the shopping list?", "and on the packing list?" Clearing
another list instead asks first, as always.

### What stays with others

"Add the ingredients for lasagne to the shopping list" and "add pancakes to the meal plan" are
[Mealie's](skill-mealie.md), and "add this to my playlist" is for music. "What do we need?" is about a recipe that was
spoken of in the last ten minutes, unless a list was spoken of since, and else about the shopping list. "Open the
shopping list" is a display client's own command ([`core.skill.display`](skill-display.md)). "Add milk to the freezer"
is about no list, unless the home has one of that name.

What only may be about a list, such as "we need bread" and "we've got the eggs", is answered here when nothing else in
the home understands it.

## Configuration

Optional:

- `shopping_list`: by default the list called "Shopping list", else one whose name says shopping or groceries.
- `to_do_list`: by default the list called "To-do", else one whose name says tasks or to-do.
- `of_people`: each person's own to-do list. The settings page has a row for each person that Seneschal knows.
- `one_thing`: more things with an "and" in them.
- `read_at_once`: how many things are read out before the question whether to go on. 8 by default. When only one or
  two more are left, they are read too.

The module is on from the start. In a home without a to-do list it does nothing, and Home Assistant is asked as
before.

## Integration

Home Assistant's to-do lists, as the non-administrator user:

- **Which there are** comes from the states and the entity registry, which has their aliases. Seneschal looks again
  every quarter of an hour, and at once when a name is not known.
- **Reading** uses `todo/item/list`, which Home Assistant answers from memory. A thing has a name, whether it is
  done, and perhaps a day or a time and a note.
- **Changing** uses the actions, with the ID that Home Assistant gives each thing, because by its name it only finds
  one that is written the very same way.
- **Lists differ.** Each says what it can do. Mealie's has no days; adding to it takes about a tenth of a second and
  adds up the same food. The local list takes the same thing twice, so the module looks first. For a day on a list
  that has none, the character adds the thing without it, and says so. What a list does not let anyone do, the
  character says it cannot do there.
- **Several things** are added one after another. If one fails, the character says which.
- **"Add milk to the shopping list"** is also a sentence of Home Assistant's agent, which puts it on the list of
  the Shopping List integration, or on one with that name. With this module on, the module answers it.
- The control patterns of `core.skill.homeassistant` (ADR-012) apply: a list that they deny is not used, and not
  named.

## Privacy

What is on a list is read aloud to whoever asks. A person's own list is read to anyone who says it is theirs, unless
the administrator requires a matched voice for it (design 7.3), and to nobody else. Anyone may put something on it by
its name. The module keeps in memory which list and which things were last spoken of in each place, for ten minutes,
and nothing else. What is on a list is not written to logs.

## Health and fallback

Not shown in a home without a to-do list.

| Health     | Examples                                       | Behaviour and fallback                             |
| ---------- | ---------------------------------------------- | -------------------------------------------------- |
| `degraded` | A chosen list is gone, denied or not available | `core.lists.no_list` for that one; the others work |
| `down`     | Home Assistant unreachable                     | `core.ha.unavailable`                              |

## Future work

- Reading a list out one thing at a time while shopping or packing: "next".
- Showing the list on the display of the room while it is read.
- Moving a thing to another list later than a minute after it was put there, and lists that belong to several people.
- Things said without a pause between them, which speech to text may write without commas: "milk eggs and bread".
- One thing for another: "swap the milk for oat milk".
- "Do we have any milk?" without a list. A home may have milk that is on no list, so it is not answered.

## Definition of done

- [x] Each sentence above reaches its tool, and those of other skills still reach theirs.
- [x] Several things, things with an "and" in them, amounts and small words are put on the list as they should be.
- [x] Nothing is added twice, removed or ticked off that was not meant, tested with lists made up at random.
- [x] Clearing a list is asked about first, and what was just done can be taken back.
- [x] A list without days, a list that is gone, one that the patterns deny and a slow one each have their own reply.
- [x] Each shipped character has lines for every outcome.
- [x] Tried through Home Assistant with its own shopping list, a local list and Mealie's.
