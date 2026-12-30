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

Approved and built. Tested against a fake Home Assistant, and tried by text through the development version of
Home Assistant 2027.1 with the forecasts of six weather services: Met.no, Open-Meteo, the National Weather
Service of the United States, Environment Canada, IPMA of Portugal and Météo-France. Not tried with speech.

## Manifest summary

| Field             | Value                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| ----------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `core.skill.weather`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| Kinds             | `skill`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| Module API        | 0 (internal)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| Isolation         | `in_process`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| Resources         | Negligible                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| Tools             | `core.weather.report` (when, place), `core.weather.expect` (what, when, place), `core.weather.when` (what, starts or stops), `core.weather.measure` (what, when, place), `core.weather.sun` (rises or sets)                                                                                                                                                                                                                                                                                                             |
| Outcomes          | `core.weather.now`, `core.weather.day`, `core.weather.days`; `core.weather.yes`, `core.weather.perhaps`, `core.weather.no`, and `core.weather.yes.now` and `core.weather.no.now` of this moment; `core.weather.starts`, `core.weather.stops`, `core.weather.stops.none`, `core.weather.not_in_sight`, `core.weather.not_in_sight.end`; `core.weather.measured`; `core.weather.sunrise`, `core.weather.sunset`; `core.weather.too_far`, `core.weather.unknown_place`, `core.weather.unknown`, `core.weather.unavailable` |
| Network           | None of its own (Home Assistant through the core)                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| Home Assistant    | Action `weather.get_forecasts` with `return_response`; the states of the weather entities, of the Sun integration's entity and of the sensor that is chosen for outside; the names of the weather entities (`config/entity_registry/get_entries`)                                                                                                                                                                                                                                                                       |
| Secrets           | None                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| Locales           | `en` at first                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| Runtime libraries | None beyond the core's                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |

## User experience

| Said                                                                                              | What happens                                                                                                                           |
| ------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| "What's the weather like?", "what's it like outside?"                                             | What it is like now, then what changes in the rest of the day                                                                          |
| "What's the weather tomorrow?", "... on Saturday?", "... this evening?", "... at five?"           | What it will be like then, the highest and lowest temperature, and when it rains                                                       |
| "What's the weather like at the weekend?", "... this week?"                                       | Each day of the weekend; the week in one or two sentences, with the days that differ                                                   |
| "Will it rain today?", "is it going to snow tonight?", "will it be sunny on Friday?"              | Yes, perhaps or no, and from when until when                                                                                           |
| "Is it raining?", "is it foggy out there?"                                                        | Yes or no, as it is now, and when it stops                                                                                             |
| "Do I need an umbrella?", "will I need a coat tomorrow?", "do we need sun cream?"                 | Yes, perhaps or no, with the reason                                                                                                    |
| "Can I hang the washing out?", "will I have to scrape the car?", "will we see the stars tonight?" | The same: whether it stays dry, freezes or is clear                                                                                    |
| "What should I wear tomorrow?", "is it a good day for a barbecue?"                                | What it will be like, for people to judge                                                                                              |
| "When will it rain?", "when does it stop raining?"                                                | The time, or that it does not as far as the forecast goes                                                                              |
| "How cold will it get tonight?", "what's the temperature outside?", "how windy is it?"            | The number                                                                                                                             |
| "What's the chance of rain tomorrow?"                                                             | The chance, or how heavy the rain is when the service gives no chance                                                                  |
| "What's the warmest day this week?", "which days will it rain?"                                   | The day, with its temperature or its rain                                                                                              |
| "How warm is it?", "what's the humidity?"                                                         | Home Assistant says it of the room. It is about the weather after another question about that, or when nothing in the room measures it |
| "What's the weather in Leeds?"                                                                    | The same for that place, [if the home has its weather](#places)                                                                        |
| "When does the sun set?", "when does it get dark?"                                                | The next time that it does                                                                                                             |

Each answers a follow-up: after "what's the weather tomorrow?", "and on Friday?" or "will it rain?" is about the
same question or the same day.

### When

- A day is today, tomorrow, the day after, a date ("on the 5th", "at Christmas") or the next day of that name, which
  is never today. "Next Friday" is the one of next week.
- "The weekend" is Saturday and Sunday, and on a Sunday that day alone. "Next weekend" is the one of next week.
- "This week" is the next seven days, as far as the forecast goes, and so are "the next five days". "The next few
  days" are the three from tomorrow.
- Morning is from 6 to 12, afternoon until 18, evening until 22. "Tonight" and "Friday night" last from 18 until 6 the
  next morning. "In the morning" is tomorrow's once today's has begun, which is "this morning".
- "At five" is the next five o'clock at which people are up, unless they say which.
- Without a time it is about now and what is left of the day. From 20 in the evening, that is tonight and
  tomorrow. "How warm is it outside?" is about now, and "how warm will it be?" about what is left of the day.
- Times are those at home, also for another place.
- For a day that the forecast does not reach, the character says how far it does.

### Yes, perhaps or no

Every answer says what it goes by, such as the hours, the amount or the temperature, so that people can judge
for themselves.

| Asked about       | Yes                                                                                                    | Perhaps                                            |
| ----------------- | ------------------------------------------------------------------------------------------------------ | -------------------------------------------------- |
| Rain, an umbrella | Rain, sleet or hail by name, a chance of at least half, or at least 0.2 mm in an hour or 1 mm in a day | A chance from 30 percent, or less than that amount |
| Snow              | Snow or sleet by name, or what may be snow because it is that cold                                     | A chance of that from 30 percent                   |
| A storm           | Thunder or lightning by name                                                                           |                                                    |
| Hail, fog         | By name                                                                                                |                                                    |
| Wind              | From 38 km/h, a strong breeze                                                                          | From 29 km/h                                       |
| Frost, ice        | The lowest is 0 °C or less                                                                             | It is 3 °C or less                                 |
| Sun               | Sunny, or sunny with clouds, in at least half the daylight hours                                       | In fewer                                           |
| A clear sky       | No clouds for at least half the time                                                                   | A few clouds                                       |
| A coat            | Under 10 °C between 8 and 22 o'clock, or rain                                                          | Under 15 °C                                        |
| Sun cream         | A UV index from 3                                                                                      |                                                    |

- One wet hour is enough for a yes.
- **A name counts for no more than the chance that comes with it.** Some services call a day snowy when the chance of
  snow is one in four, which is a "perhaps". A name without a chance is believed, and one with a chance of 0 too:
  others give that with what is certain.
- Rain at 2 °C or less that the service does not name is "rain or snow", and at −2 °C or less snow.
- What is only known of a whole day may be so in its evening: "perhaps". When it is that cold all day, it is so.
- "Will it rain all day?" is a yes from 80 percent of the time, or on every one of several days. Otherwise it is a
  no, with the times at which it does. When the forecast only has the day, the character says what the day is like.
- "Is it hot?" and "is it cold?" are answered with the temperature, since people do not agree on them.
- What the forecast does not have, the character says it does not know. Many services give no UV index.

### What is said

- **What people see comes first.** While it rains, the answer is when it stops, also when the forecast has a dry hour.
  Rain that should have begun and has not is said from the next hour on.
- After what it is like now, only what changes is said: rain, another sky, and at least 3 degrees more or less.
- Rain is light below 1 mm an hour or 2.5 mm a day, and heavy from 4 mm or 15 mm. A chance is said in percent when the
  service gives no amount, or when it may not rain, and never from 90 percent on. Asked for the chance, the character
  says it however small it is.
- Of several days, the character names the one on which it gets coldest, warmest or windiest, and those on which rain
  is to be expected. When it is on none of them, it is the day on which rain is likeliest.
- When it rains is only said where the forecast goes by the hour, or in steps of up to three. Rain that comes
  and goes more than twice is "on and off".
- Wind is mentioned from 38 km/h, or when somebody asks about it.
- Temperatures are rounded to whole degrees, and said in the entity's units.

### Places

Other places are weather entities too. An administrator who adds one for Leeds in Home Assistant can ask for "the
weather in Leeds", by its name or an alias, or by the first words of that: "Vancouver" finds "Vancouver Forecast".
A place that is found by another part of its name is said in full, because it may be the wrong one: "York" finds
"New York". For any other place the character says that it only knows the weather at home, and at those places that it
has. Nothing is asked of a weather service, so the place never leaves the home.

"In the garden", "around here" and "at home" are the weather at home, though Home Assistant is asked first how warm it
is in the garden: something may measure it there. The rooms and floors of the home are left to Home Assistant, unless
there is a forecast for a place of that name.

**On a display.** "Show me the weather" is a display client's own command, and opens its weather
([`core.skill.display`](skill-display.md)).

## Configuration

Optional:

- `weather`: the entity for the weather at home. By default the one that the world's bridges name, else the only
  one, else the first that has both hourly and daily forecasts.
- `outside`: a temperature sensor of the home's own, for what it is outside now. By default the weather entity's
  temperature.

The module is on from the start. In a home without a weather entity it only answers when the sun rises and sets, and
Home Assistant is asked everything else as before.

## Integration

Home Assistant's [weather integration](https://www.home-assistant.io/integrations/weather/), as the
non-administrator user:

- **Now** is the entity's state: its condition, temperature, humidity and wind, in the units it names. It is read when
  somebody asks (`get_states`).
- **Later** comes from `weather.get_forecasts`, asked for when somebody asks. Home Assistant mostly answers from
  memory, within a few milliseconds. A part of a day, today and tomorrow use the hourly forecast where it
  reaches, and other days the daily one. When one of the two does not arrive, the other is used.
- **Services differ.** Most have hourly and daily forecasts, some only one, and the National Weather Service of the
  United States has half days instead of days. The module uses the finest there is for what was asked. What a service
  calls hourly may go in steps of up to twelve hours, as Météo-France's does.
- **Rain.** Met.no, which a new Home Assistant sets up, gives amounts and no chances, and others give chances and no
  amounts, or both.
- **The day an entry is for.** Some services give a day of the daily forecast as midnight in UTC, which west of
  Greenwich is the evening before. Such an entry is for the date it names.
- **Conditions** are Home Assistant's fifteen, and each language says them in words of its own. A service may give
  "clear, night" for a whole day, which is said as sunny, or "sunny" for a night, which is said as clear.
- **Sunrise and sunset** are the next ones of the Sun integration's entity, which a new home has. Tomorrow's are said to
  be when today's are, which is right to a minute or two.
- The control patterns of `core.skill.homeassistant` (ADR-012) apply: an entity that they deny is not used, and not
  named.

## Privacy

Nothing that is asked leaves the home. The last question in each place is kept in memory for two minutes, for "and on
Friday?".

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
- "Before lunch", "between two and four", and "is it colder than today?".

## Definition of done

- [x] Each sentence above reaches its tool, with each day, part of a day and time.
- [x] Yes, perhaps and no follow the table, for services with hours only, days only and half days, with chances and
      without.
- [x] A day is the right one in time zones on both sides of Greenwich, and when the clocks change.
- [x] A day that the forecast does not reach, a place that the home does not have, and a service that does not answer
      each have their own reply.
- [x] A home without a weather entity asks Home Assistant as before.
- [x] Each shipped character has lines for every outcome.
- [x] Tried against two real weather services through Home Assistant.
