# Clock Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Answers the time, the date and the day of the week in the character's own words, from typed
facts rather than Home Assistant's fixed sentences.

## Status

Approved

## Manifest summary

| Field             | Value                                                                                |
| ----------------- | ------------------------------------------------------------------------------------ |
| ID                | `core.skill.clock`                                                                   |
| Kinds             | `skill`                                                                              |
| Module API        | 0 (internal)                                                                         |
| Isolation         | `in_process`                                                                         |
| Resources         | Negligible                                                                           |
| Tools             | `core.clock.time`, `core.clock.date`, `core.clock.day_of_week`                       |
| Outcomes          | `core.clock.time` (instant, zone), `core.clock.date` (date), `core.clock.day` (date) |
| Network           | None                                                                                 |
| Home Assistant    | None (the time zone comes from the core's configuration)                             |
| Secrets           | None                                                                                 |
| Locales           | `en` in v1                                                                           |
| Runtime libraries | None beyond the core's (`whenever`)                                                  |

## User experience

"What time is it?", "what's the date?", "what day is it?", answered in character. If
**Prefer handling commands locally** is switched on for a character, against the setup
requirement, Home Assistant answers the questions its own sentences cover itself, in its own
words (design 5.3).

## Configuration

None. The time zone is the core's, which defaults to Home Assistant's.

## Integration

None. Times are `whenever` instants and zoned date-times ([ADR-002](../adr/ADR-002-python-strictly-typed.md)).

## Privacy

None.

## Health and fallback

| Health     | Examples               | Behaviour and fallback                |
| ---------- | ---------------------- | ------------------------------------- |
| `degraded` | None expected          | —                                     |
| `down`     | Module failed to start | Requests go to Home Assistant's agent |

## Future work

- None planned. Sunrise and sunset are said by [`core.skill.weather`](skill-weather.md).

## Definition of done

- [x] Each tool returns its typed outcome in the configured zone, including across a DST change.
- [x] The default character has lines for each outcome.
