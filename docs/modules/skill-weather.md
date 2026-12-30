# Weather Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Says what the weather will do, from the forecast that the home already has in Home Assistant: today, tomorrow
or at the weekend, whether it will rain and when, and how cold it gets.

Home Assistant's own agent only knows what it is like now, and only once the administrator has exposed a
weather entity to Assist, which is not so in a new home. Asked about tomorrow, the character has to say that
it can only tell how things are now.

## Status

Approved.

## Manifest summary

| Field             | Value                                                                                                                                                                                                                                                                                                                                                          |
| ----------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `core.skill.weather`                                                                                                                                                                                                                                                                                                                                           |
| Kinds             | `skill`                                                                                                                                                                                                                                                                                                                                                        |
| Module API        | 0 (internal)                                                                                                                                                                                                                                                                                                                                                   |
| Isolation         | `in_process`                                                                                                                                                                                                                                                                                                                                                   |
| Resources         | Negligible                                                                                                                                                                                                                                                                                                                                                     |
| Tools             | `core.weather.report` (when, place), `core.weather.expect` (what, when, place), `core.weather.when` (what, starts or stops), `core.weather.measure` (what, when, place), `core.weather.sun` (rises or sets)                                                                                                                                                    |
| Outcomes          | `core.weather.now`, `core.weather.day`, `core.weather.days`; `core.weather.yes`, `core.weather.perhaps`, `core.weather.no`; `core.weather.starts`, `core.weather.stops`, `core.weather.not_in_sight`; `core.weather.measured`; `core.weather.sunrise`, `core.weather.sunset`; `core.weather.too_far`, `core.weather.unknown_place`, `core.weather.unavailable` |
| Network           | None of its own (Home Assistant through the core)                                                                                                                                                                                                                                                                                                              |
| Home Assistant    | Action `weather.get_forecasts` with `return_response`; the states of the weather entities, of the Sun integration's entity and of the sensor that is chosen for outside                                                                                                                                                                                        |
| Secrets           | None                                                                                                                                                                                                                                                                                                                                                           |
| Locales           | `en` at first                                                                                                                                                                                                                                                                                                                                                  |
| Runtime libraries | None beyond the core's                                                                                                                                                                                                                                                                                                                                         |

## User experience

| Said                                                                                    | What happens                                                                         |
| --------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| "What's the weather like?", "what's it like outside?"                                   | What it is like now, then what changes in the rest of the day                        |
| "What's the weather tomorrow?", "... on Saturday?", "... this evening?", "... at five?" | What it will be like then, the highest and lowest temperature, and when it rains     |
| "What's the weather like at the weekend?", "... this week?"                             | Each day of the weekend; the week in one or two sentences, with the days that differ |
| "Will it rain today?", "is it going to snow tonight?", "will it be sunny on Friday?"    | Yes, perhaps or no, and from when until when                                         |
| "Do I need an umbrella?", "will I need a coat tomorrow?", "do we need sun cream?"       | The same, with the reason                                                            |
| "When will it rain?", "when does it stop raining?"                                      | The time, or that it does not as far as the forecast goes                            |
| "How cold will it get tonight?", "what's the temperature outside?", "how windy is it?"  | The number                                                                           |
| "What's the weather in Leeds?"                                                          | The same for that place, [if the home has its weather](#places)                      |
| "When does the sun set?", "when does it get dark?"                                      | The next time that it does                                                           |

Each answers a follow-up: after "what's the weather tomorrow?", "and on Friday?" or "will it rain?" is about the
same question or the same day.

### When

- A day is today, tomorrow, the day after or the next day of that name. "The weekend" is Saturday and Sunday,
  and on a Sunday that day alone. "This week" is the next seven days, as far as the forecast goes.
- Morning is from 6 to 12, afternoon until 18, evening until 22. "Tonight" lasts until 6 the next morning.
- Without a time it is about now and what is left of the day. From 20 in the evening, that is tonight and
  tomorrow.
- For a day that the forecast does not reach, the character says how far it does.

### Yes, perhaps or no

Every answer says what it goes by, such as the hours, the amount or the temperature, so that people can judge
for themselves.

| Asked about       | Yes                                                                                    | Perhaps                                       |
| ----------------- | -------------------------------------------------------------------------------------- | --------------------------------------------- |
| Rain, an umbrella | A wet hour: rain is forecast by name, or at least 0.2 mm, or a chance of at least half | A chance from 30 percent, or less than 0.2 mm |
| Snow              | Snow or sleet by name                                                                  |                                               |
| A storm           | Thunder or lightning by name                                                           |                                               |
| Wind              | From 38 km/h, a strong breeze                                                          | From 29 km/h                                  |
| Frost, ice        | The lowest is 0 °C or less                                                             | It is 3 °C or less                            |
| Sun               | Sunny, or sunny with clouds, in at least half the daylight hours                       | In fewer                                      |
| Fog               | Fog by name                                                                            |                                               |
| A coat            | Under 10 °C, or rain                                                                   | Under 15 °C                                   |
| Sun cream         | A UV index from 3                                                                      |                                               |

- "Is it hot?" and "is it cold?" are answered with the temperature, since people do not agree on them.
- What the forecast does not have, the character says it does not know. Many services give no UV index.

### Places

Other places are weather entities too. An administrator who adds one for Leeds in Home Assistant can ask for "the
weather in Leeds", by its name or an alias. For any other place the character says that it only knows the
weather at home. Nothing is asked of a weather service, so the place never leaves the home.

**On a display.** "Show me the weather" is a display client's own command, and opens its weather
([`core.skill.display`](skill-display.md)).

## Configuration

Optional:

- `weather`: the entity for the weather at home. By default the one that the world's bridges name, else the only
  one, else the first that has both hourly and daily forecasts.
- `outside`: a temperature sensor of the home's own, for what it is outside now. By default the weather entity's
  temperature.

The module is on from the start. In a home without a weather entity it does nothing, and Home Assistant is asked as
before.

## Integration

Home Assistant's [weather integration](https://www.home-assistant.io/integrations/weather/), as the
non-administrator user:

- **Now** is the entity's state: its condition, temperature, humidity and wind, in the units it names.
- **Later** comes from `weather.get_forecasts`, asked for when somebody asks. Home Assistant mostly answers from
  memory, within a few milliseconds. A part of a day, today and tomorrow use the hourly forecast where it
  reaches, and other days the daily one.
- **Services differ.** Most have hourly and daily forecasts, some only one, and the National Weather Service of the
  United States has half days instead of days. The module uses the finest there is for what was asked.
- **Rain.** Met.no, which a new Home Assistant sets up, gives amounts and no chances; others give both. An amount is
  said as light or heavy rain, and only a chance is said in percent.
- **The day an entry is for.** Some services give a day of the daily forecast as midnight in UTC, which west of
  Greenwich is the evening before. Such an entry is for the date it names.
- **Conditions** are Home Assistant's fifteen, and each language says them in words of its own. A service may give
  "clear, night" for a whole day, which is said as clear.
- **Sunrise and sunset** are the next ones of the Sun integration's entity, which a new home has.
- The control patterns of `core.skill.homeassistant` (ADR-012) apply: an entity that they deny is not used, and not
  named.

Temperatures are rounded to whole degrees, and said in the entity's units.

## Privacy

None. Nothing that is asked leaves the home, and nothing is kept.

## Health and fallback

Not shown in a home without a weather entity.

| Health     | Examples                                                                 | Behaviour and fallback                                          |
| ---------- | ------------------------------------------------------------------------ | --------------------------------------------------------------- |
| `degraded` | The chosen entity is gone, denied or not available, or gives no forecast | What is known is said. For the rest, `core.weather.unavailable` |
| `down`     | Home Assistant unreachable                                               | `core.ha.unavailable`                                           |

## Future work

- Warnings from a weather service, said with the forecast.
- Pollen and air quality.
- The day's weather as part of a "good morning", with what is on the calendar.
- Sunrise and sunset on other days.

## Definition of done

- [ ] Each sentence above reaches its tool, with each day, part of a day and time.
- [ ] Yes, perhaps and no follow the table, for services with hours only, days only and half days, with chances and
      without.
- [ ] A day is the right one in time zones on both sides of Greenwich, and when the clocks change.
- [ ] A day that the forecast does not reach, a place that the home does not have, and a service that does not answer
      each have their own reply.
- [ ] A home without a weather entity asks Home Assistant as before.
- [ ] Each shipped character has lines for every outcome.
- [ ] Tried against two real weather services through Home Assistant.
