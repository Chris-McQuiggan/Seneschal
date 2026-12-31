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

| Field             | Value                                                                                                                                                                                                                                           |
| ----------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `core.skill.clock`                                                                                                                                                                                                                              |
| Kinds             | `skill`                                                                                                                                                                                                                                         |
| Module API        | 0 (internal)                                                                                                                                                                                                                                    |
| Isolation         | `in_process`                                                                                                                                                                                                                                    |
| Resources         | Negligible                                                                                                                                                                                                                                      |
| Tools             | `core.clock.time`, `core.clock.date`, `core.clock.day_of_week`, `core.clock.year`, `core.clock.week`; `core.clock.elsewhere` and `core.clock.difference` for other places; `core.clock.until` and `core.clock.date_of` for other days and times |
| Outcomes          | One per question, with the time, the date or how long it is as typed facts; `core.clock.which_city` asks for a city where a country has several times; `core.clock.is_today`                                                                    |
| Network           | None                                                                                                                                                                                                                                            |
| Home Assistant    | None (the time zone comes from the core)                                                                                                                                                                                                        |
| Secrets           | None                                                                                                                                                                                                                                            |
| Locales           | `en` in v1                                                                                                                                                                                                                                      |
| Runtime libraries | None beyond the core's (`whenever`)                                                                                                                                                                                                             |

## User experience

"What time is it?", "what's the date?", "what day is it?", answered in character. If
**Prefer handling commands locally** is switched on for a character, against the setup
requirement, Home Assistant answers the questions its own sentences cover itself, in its own
words (design 5.3).

| Said                                                                                                      | Answer                                                                         |
| --------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| "What time is it?", "what's the date?", "what day is it?", "what year is it?", "what week is it?"         | Now, at home                                                                   |
| "What's the time in Tokyo?", then "and in Paris?"                                                         | The time there, and "tomorrow" or "yesterday" when it is another day than here |
| "What's the time in Canada?"                                                                              | The character asks which city                                                  |
| "What's the time difference with New York?"                                                               | How much later or earlier it is there now                                      |
| "How many days until Christmas?", "how many weeks until Easter?", "how many days until the 5th of March?" | The days, or the weeks and days                                                |
| "How long until six o'clock?"                                                                             | How long it is until a clock next shows it                                     |
| "When is Easter?", "what day is the 5th of March?", "what's the date on Friday?"                          | The day of the week and the date                                               |

- **Places** are the cities that time zones are named after, and the larger cities and countries that people
  ask about, from a list in the module. A name that it does not know is left to the other skills, such as that
  of a room.
- **Days by name** are those that many people keep or count down to in Britain and other English-speaking
  countries, such as Christmas, Pancake Day and Halloween. Mother's Day, Father's Day and Thanksgiving are on
  the days of the language's country: the UK, unless the language is that of another, such as `en-US`.
- **The next one is meant,** and "next year" is the one of next year. On the day itself the character says that it is
  today.
- **Only days with a name of their own.** What is on the household's calendar belongs to
  [`core.skill.calendar`](skill-calendar.md).

## Configuration

None. The time zone is the core's, which defaults to Home Assistant's.

## Integration

None. The time zones are those of the system. Times are `whenever` instants and zoned date-times ([ADR-002](../adr/ADR-002-python-strictly-typed.md)).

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
- [x] Another day in another place is said, and an hour lost or gained when the clocks change is counted.
- [x] Days that move, such as Easter, are right in every year.
- [x] Every character has lines for each outcome.
