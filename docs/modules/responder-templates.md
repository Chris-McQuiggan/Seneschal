# Template Responder Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Writes each reply in the character's own words from its response packs, without an LLM (design
6.2, [ADR-005](../adr/ADR-005-responders-and-reply-markup.md)). This document also covers the
**plain responder**, built into the core, which every character falls back to.

## Status

Approved

## Manifest summary

| Field             | Value                           |
| ----------------- | ------------------------------- |
| ID                | `core.responder.templates`      |
| Kinds             | `responder`                     |
| Module API        | 0 (internal)                    |
| Isolation         | `in_process`                    |
| Resources         | The loaded packs                |
| Tools             | None                            |
| Outcomes          | None (it consumes them)         |
| Network           | None                            |
| Home Assistant    | None                            |
| Secrets           | None                            |
| Locales           | Those of each character's packs |
| Runtime libraries | None beyond the core's          |

## User experience

- Each character answers in its own style, with variety, and does not repeat the same line twice
  running.
- The administrator edits packs on a character's page, with a preview that renders any outcome
  with sample facts in the character's voice, and sees which outcomes have no line yet.

## Configuration

Per character:

Optional:

- Packs, `packs/<locale>.json` in the character's directory. The default character's packs ship
  complete. A character with no pack for a language says the plain responder's lines in it; an
  administrator can delete every pack to have that.
- `avoid_repeats`: how many recent variants per outcome to avoid; default 3.

## Integration

- **Packs**: for each outcome key, variants with `say`, optional `when` and optional `weight`. `say`
  is a line or a list of lines; a list is expanded at load into one variant per line, each with the
  group's `when` and `weight`, and repeats are avoided per line. The pack editor shows a list as one
  group. `{fact}` placeholders are formatted by fact type in the request's locale (durations,
  instants, rooms, counts, numbers, quantities with units). A variant is used only when every
  placeholder has a fact; `{{` and `}}` write literal braces. `{person}` says the name of the person
  speaking, so a line can address them; a line that says it is used only when the speaker is known,
  and an outcome's own `person` fact comes first. `{sunrise}` and `{sunset}` are the world's next
  sunrise and sunset in the same way (`The sun sets at {sunset:time}.`), used only while Home
  Assistant's Sun integration reports them. `{name:time}`, `{name:date}` and `{name:day}` say
  only the clock time, the date or the day of the week of an instant or a date. `{name:relative}` says
  its day as people name one that is near: "today", "tomorrow", "Friday", and the date of one that is a
  week or more away; "on" before it is said only where the day wants it. `{name:or}` says a
  list as a choice ("the hall or the kitchen"). An agenda, such as a week's meals, says each thing with
  what it is for, and each day when there are several ("today, Soup; and on Friday, Pancakes for lunch");
  `{name:relative}` says the day of a single one too, and `{name:day}` later days by their names alone,
  for a line that says which week it is about. Of tasks, those that should have been done by now come
  after "overdue", and those without a day after "with no day set", unless none has one; a time is said
  after the name ("today, ring the plumber at 3 pm"), and the end of what has begun already after "until". Timers are said with what is left of each ("four
  minutes on the pasta timer and eight minutes on the fifteen minute timer in the Kitchen");
  `{name:names}` says only what they are called, and `{name:or}` that as a choice. The weather is said
  as after "it is" or "it will be" ("cloudy, between 4 and 11 degrees, with light rain from 3 pm until
  7 pm"), with its place when that is not home. `{name:expect}` says it as after "expect", with the day
  ("light rain tomorrow, with a high of 11 degrees"), and `{name:when}` only when that is ("on Friday
  evening"). A key with no usable line falls back to its parent key (`core.ha.error.timeout` to
  `core.ha.error`), then to `_default` where the plain responder would only say "Done.". Pauses
  are written as punctuation (a comma, a full stop, an ellipsis); there is no pause cue (design
  6.3).
- **Conditions**: a small expression language over `facts`, `context`, `person` and `world`:
  comparisons,
  `and`, `or`, `not`, `in`, attribute access and literals. No calls, loops or assignment. Parsed
  when the pack loads; errors are shown in the panel. In a comparison a fact stands for its value: a
  duration in seconds, an instant in epoch milliseconds, a room by its area ID, a list by its items,
  an agenda and timers by their names, and the weather by its skies and what falls (`'rain' in facts.weather`,
  `'sunny' in facts.now`);
  `facts.room.name` reaches a field. `context` offers `room`, `language`, `character`, `satellite`
  and `device`; `person` is the person's ID, with `name` and `source`. `world` (design 5.5) offers
  today's real days, days off and world events as lists of calendar IDs (`world.days`,
  `world.days_off`, `world.events`: `'holiday.christmas_day' in world.days`), an entry's day number
  (`world.day.harvest_fair`), the date (`world.date`), the next sunrise and sunset as instants
  (`world.sunset == none` while unknown), and each bridged fact by name (`world.season`,
  `world.sun`, `world.moon`). A missing name is `none`.
- **Lines for every character**: a module may supply lines that belong to no character, as
  `core.skill.chat` does for the administrator's own small talk. For a key, the character's own lines
  come first, then these, then the parent key.
- **Loading**: the core reads each character's `packs/*.json` and passes them to the module as text
  (the `Responder` protocol in `seneschal.api`), so the module never reads the data directory.
- **Pack editor**: the module also offers the `PackEditor` protocol in `seneschal.api`. It
  reports a pack's problems without loading it, and renders each line of one key with given facts,
  or says why the line would not be said: an empty line, a placeholder or condition error, a
  missing fact, or a condition that does not hold. The admin panel's **Responses** page, per
  character, uses it to edit each locale's pack as lines or as JSON. It lists every outcome
  modules declare (each manifest's `outcomes`, with each fact's type, whether it may be missing,
  and an example), what each says or falls back to, and previews any key's lines with sample
  facts, as reply markup and as spoken, in the character's voice. Facts come from each fact's example, else from a sample by type; the administrator can change
  any of them, or leave one out, to see which lines apply then. Where a tool its manifest marks
  `read_only` returns the outcome (the clock, the maths tools, `core.ha.state`), the page can instead
  fetch real facts by running that tool, and shows the outcome it really returned, which may be
  another one (`core.ha.error.no_such_entity`). A tool that changes something is never run for this;
  for an outcome only such a tool gives (`core.ha.done`, whose `ha_speech` is Home Assistant's reply to
  a command), the examples are edited by hand. The module also names every placeholder
  (`{now}`, `{now:time}`) and condition name (`facts.room.name`, `context.room`, `person.name`)
  the facts offer, with what each says or compares as, and flags a line or condition that names a
  fact, field or context name that does not exist, with the likely intended name. A save that
  would not load is refused with its problems, and a saved pack takes effect at once. A new locale
  starts empty or from the default character's shipped pack.
- **Cues** are checked against the character's expression and gesture maps; unknown ones are
  dropped and logged.
- **Plain responder** (core): a neutral line for every core and built-in outcome key in each
  supported locale, and for a display client's declared outcomes, the neutral line the client
  supplies. Used when a pack has no line for the outcome or its parents, or when this module is down.
  The pack's `_default` comes first only where the plain line would be "Done.": it never stands for
  an answer, a failure, or the words of whatever did the work (`ha_speech`, `display_speech`).
- **A line that starts with a fact** starts with a capital (`{room} lights, on.` gives "Kitchen lights,
  on."), unless the fact is written like "iPad".
- **"The" before a name** is written in the line and said only where the name wants it. `in the {room}`
  gives "in the Kitchen", "in Sam's bedroom", "in Bedroom 2" or "upstairs"; each name of a list has its
  own ("in the Hall and Sam's bedroom"), and a landing, floor or terrace is one people are on ("on the
  Landing"). Only its form can say so: a room called "Narnia" gets "the" too.

## Privacy

Sees outcome facts, which may include people's names, in memory only.

## Health and fallback

| Health     | Examples                              | Behaviour and fallback                                               |
| ---------- | ------------------------------------- | -------------------------------------------------------------------- |
| `degraded` | A pack failed validation              | That character uses the plain responder for missing lines            |
| `down`     | Module failed to start                | Every character uses the plain responder                             |

## Future work

- Packs as examples for the LLM responder (v2).

## Definition of done

- [x] Variant choice respects weights and avoids recent repeats.
- [x] A `say` list expands to one variant per line with the group's condition and weight, and
      chooses exactly as the same lines written as separate variants would.
- [x] Conditions cannot execute code; malicious expressions are rejected at load.
- [x] Every fact type formats correctly in en-GB, tested.
- [x] Missing keys fall back to the plain responder, or to `_default` where that would say "Done.".
- [x] The pack editor previews every line of an outcome with sample facts, and every built-in
      outcome key is declared with its facts, tested.
- [ ] The shipped default character has a line for every v1 outcome key, including the question
      outcomes (`core.ask.room`, `core.ask.person`, `core.ask.person_between`) and the refusal of a claimed name
      that contradicts the voice (`core.person.claim_refused`).
