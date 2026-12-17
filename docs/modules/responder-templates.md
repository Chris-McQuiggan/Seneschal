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
| ID                | `responder.templates`           |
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

Required:

- At least one pack, `packs/<locale>.json` in the character's directory (the default character's
  packs ship complete).

Optional:

- `avoid_repeats`: how many recent variants per outcome to avoid; default 3.

## Integration

- **Packs**: for each outcome key, variants with `say`, optional `when` and optional `weight`.
  `say` is a line or a list of lines; a list is expanded at load into one variant per line, each
  with the group's `when` and `weight`, and repeats are avoided per line. The pack editor shows a
  list as one group.
  `{fact}` placeholders are formatted by fact type in the request's locale (durations, instants,
  rooms, counts, numbers, quantities with units). A variant is used only when every placeholder
  has a fact; `{{` and `}}` write literal braces. `{name:time}`, `{name:date}` and `{name:day}`
  say only the clock time, the date or the day of the week of an instant or a date. A key with no usable line falls back to its
  parent key (`ha.error.timeout` to `ha.error`), then to `_default`. Pauses are
  written as punctuation (a comma, a full stop, an ellipsis); there is no pause cue (design 6.3).
- **Conditions**: a small expression language over `facts`, `context` and `person`: comparisons,
  `and`, `or`, `not`, `in`, attribute access and literals. No calls, loops or assignment. Parsed
  when the pack loads; errors are shown in the panel. In a comparison a fact stands for its value:
  a duration in seconds, an instant in epoch milliseconds, a room by its area ID, a list by its
  items; `facts.room.name` reaches a field. `context` offers `room`, `language`, `character`,
  `satellite` and `device`; `person` is the person's ID, with `name` and `source`. A missing name
  is `none`.
- **Loading**: the core reads each character's `packs/*.json` and passes them to the module as text
  (the `Responder` protocol in `seneschal.api`), so the module never reads the data directory.
- **Cues** are checked against the character's expression and gesture maps; unknown ones are
  dropped and logged.
- **Plain responder** (core): a neutral line for every core and built-in outcome key in each
  supported locale, and for a display client's declared outcomes, the neutral line the client
  supplies. Used when a pack and its `_default` have no line, or when this module is down.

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
- [x] Missing keys fall back to `_default`, then to the plain responder.
- [ ] The shipped default character has a line for every v1 outcome key, including the question
      outcomes (`ask.room`, `ask.person`, `ask.person_between`) and the refusal of a claimed name
      that contradicts the voice (`person.claim_refused`).
