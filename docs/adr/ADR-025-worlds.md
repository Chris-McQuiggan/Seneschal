# ADR-025: Worlds: shared lore, calendars, bridges, memory and guardrails

## Status

Accepted

Date: 2026-12-17; accepted 2026-12-17; point 5 amended on 2026-12-18: the
holidays come from a Home Assistant calendar, not rules of Seneschal's own

## Context

Characters are independent personas sharing one household (design 5.2), each with its own lore.
The maintainer wants them to share a world: a manor house in a fantasy kingdom with the common
fantasy peoples, which is a simulation whose magic is technology presented as magic. The
characters know they are AI in a simulation and enjoy playing their parts, like actors in a play
who wink at the audience. Their world touches the real one (weather, dates, holidays), has a
simple background story that moves on over time and repeats, and the characters know basic
things about the real household. They share a memory of events, and each keeps its own. Once an
LLM writes replies (v2), what they may talk about must be limited so that conversations stay safe
for the household, children included.

In v1 nothing generates free text: every line comes from a response pack the administrator can
read. Lore is read only by the LLM (design 5.4), and character memory is vx.

## Decision

1. **One world per install.** The world lives in `world/` in the data directory, beside the
   characters, and every character belongs to it. The format names the world (`world.json`'s
   `id`), so a later version can hold several worlds and let a character choose one without
   changing the format.
2. **A world is files, shared like a character.** `world/` holds `meta.json`, `world.json` (name
   and settings), `lore.md`, `calendar.json`, `bridges.json` and an optional `LICENCE`. Its
   `meta.json` has the fields [ADR-024](ADR-024-character-folders-and-archives.md) gives a
   character's (`schema_version` and optional `author`, `url` and `version`), but its own schema
   version, numbered apart from the characters'. It exports and imports as a zip archive like a
   character's, and holds nothing about the real household.
3. **Prose in Markdown files.** ADR-014's rule that Seneschal's file formats are plain JSON covers
   structured data. Prose is not structured: lore is Markdown in a `.md` file of its own, and a
   licence is plain text in `LICENCE`, so that each can be read, checked and formatted with
   ordinary tools. A character's lore moves from `character.json`'s `lore` field to `lore.md` in
   its folder.
4. **Seneschal ships a default world**, the manor, written by the maintainer and owned by the
   project, which the administrator can edit or replace in the panel. The shipped characters
   belong to it.
5. **The calendar.** Entries of two kinds: **real days** (holidays and household dates) and
   **world events** (the background story). An entry's date is a rule: a fixed day (25 December),
   the nth or last weekday of a month (the last Monday in May), a day relative to Easter (Good
   Friday is Easter Sunday minus two days), or one dated day; with an optional length in days and a
   substitute day when it falls on a weekend: the next weekday that is not already a holiday in the
   calendar (a day on Saturday 25 December 2027 is replaced by Monday 27 December, and one on Sunday
   26 December by Tuesday 28 December). Arcs are world events that run over a
   span of days each year (a harvest fair building up over a week). The state on any date is worked
   out from the rules alone, so the story repeats each year, needs no LLM and stores nothing.
   - The household's holidays come from a Home Assistant calendar the world names, such as the one
     HA's Holiday integration makes for a country and region, read with `calendar.get_events`.
     Each event is a real day and a day off with the ID `holiday.<its name>`, the name as the
     calendar gives it; Seneschal has no code for any language or region. The integration's
     weekend substitutes are events of their own, so `Boxing Day (observed)` is the real day and
     day off `holiday.boxing_day_observed`. The integration names its events in Home Assistant's
     language, so changing that language changes the IDs packs and bridges use. One-off
     holidays come with the integration's updates, so Seneschal keeps no holiday rules of its own
     and needs no other service. The shipped world names no calendar, and carries no real days.
     (Amended 2026-12-18. The first version carried the UK's bank holidays for one nation as
     rules, which missed one-off holidays until a Seneschal release added them.)
   - The administrator adds real days of their own (birthdays, other holidays, other countries')
     and world events through the same rules.
6. **Bridges** turn real facts into world facts: the weather from a Home Assistant `weather`
   entity the administrator chooses, the season, the time of day and the real days. The season is
   meteorological, in the home's hemisphere: from Home Assistant's home latitude, unless the
   household's settings name one (it describes the real home, so it is not in the world's files).
   Where the sun is (dawn, day, dusk,
   night) and the moon's phase come from the Home Assistant entities the bridges name: the Sun
   integration's and the Moon integration's. A missing entity gives no facts and breaks nothing.
   For example,
   rain here is rain at the manor, and Christmas Day has a feast in the great hall. A bridge maps a
   real value to world facts, as plain JSON data, not code.
7. **The world in replies.** Each request's context carries `world`: today's real days, today's
   world events and arcs, the bridged facts, and the next sunrise and sunset while Home Assistant
   reports them. Response packs use them in lines and conditions
   from v1 ("Merry Christmas! The cooks have been at it since dawn."); the LLM reads them, with
   the world's lore, from v2.
8. **What characters know of people and each other.**
   - **Person notes**: what every character knows about a person (design 7.3): what they like and
     dislike, and anything else the household wants the characters to know.
   - **Relationships**: how one character relates to one person ("Sam is the Gardener's
     apprentice and keeps forgetting to water the seedlings"), kept per character and person.
   - A character's relationships with the other characters are in its own lore, which travels
     with it, since they say nothing about the household.
   - Person notes and relationships are personal information: stored in the database with the
     person, encrypted like voice data, never put in a world or character archive, telemetry or
     logs, and exported and deleted with the person. The LLM reads them from v2.
9. **Memory (vx).** One store of memories. Each memory records the character that formed it,
   whether it is **shared** by every character or **held** by that one alone, whether it concerns
   the world or the household, and the people it is about. Memories about a real person need that
   person's consent, which they can withdraw, deleting those memories. The administrator can read,
   edit and delete every memory.
10. **Guardrails (v2).** Rules per topic, each with a policy: `allow`, `facts_only` (state facts or
    quote sources, such as a passage from a holy book, without opinion), `refer` (decline and
    suggest someone suited, such as a parent, a teacher, a doctor or a faith leader) or `decline`.
    - Seneschal ships defaults: religion and politics `facts_only`; medical, legal and financial
      advice `refer`; self-harm `refer`, naming help; adult content and violence beyond the
      fantasy setting `decline`.
    - The administrator is in charge: every rule can be changed, for the household and per
      character (stricter for a children's character), with no fixed floor. The panel shows where
      a rule is looser than the shipped default.
    - Rules are enforced twice: in the LLM's instructions, and by a check of each reply before it
      is spoken. A reply that fails the check is replaced by a pack line, never retried.

## Consequences

### Benefits

- Characters share one setting and story, so each character's lore holds only what is its own.
- The calendar and bridges work in v1 without an LLM, deterministically, and store nothing.
- Worlds can be shared like characters, while everything about the real household stays local.
- The guardrail policies are explicit data the administrator can read and change.

### Costs

- A new file format, its panel pages and its import checks.
- A rules engine for dates (Easter, weekdays, substitute days) to maintain.
- Guardrails can reduce, not prevent, unsuitable replies from an LLM: no prompt or check is
  perfect, which the panel says.
- Reading the weather adds a Home Assistant entity read, within the non-admin user's existing
  access.

## Alternatives Considered

### Shared lore as one more field in settings

Simpler, but it could not be shared, carry a calendar or bridges, or later hold several worlds.

### A world per character

More flexible, but the maintainer's characters share one manor; the format leaves room for it.

### Generating the background story with the LLM

Livelier, but it would need an LLM, could drift from the lore, and would not repeat. A fixed,
rule-based story works in v1 and is predictable.

### A fixed floor on guardrails

Safer by default, but the household, not Seneschal, decides what is suitable for it.
