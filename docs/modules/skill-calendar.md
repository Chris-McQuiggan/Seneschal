# Calendar Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

What is on, by voice: today, on Friday or at the weekend, for the household or for one person; when something is;
whether a day is free; and putting something on the calendar. The calendars are those that Home Assistant has,
such as a Google, CalDAV or local one.

Home Assistant's own agent does not answer questions about a calendar.

## Status

Approved and built. Tested against a fake Home Assistant, and tried by text through the development version of
Home Assistant 2027.1 with a local calendar and two that cannot be written to. Not tried with speech, or with a
Google or CalDAV calendar.

## Manifest summary

| Field             | Value                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| ----------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `core.skill.calendar`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| Kinds             | `skill`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| Module API        | 0 (internal)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| Isolation         | `in_process`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| Resources         | Negligible                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| Tools             | `core.calendar.agenda` (days, part of the day, times, whose), `core.calendar.next` (whose), `core.calendar.find` (what, where), `core.calendar.free` (days, part of the day, times, whose), `core.calendar.add` (what, day, time, until or how long, whose), `core.calendar.undo`, `core.calendar.other` (the last request with another day, time or person)                                                                                                                                                                                                                      |
| Outcomes          | `core.calendar.agenda` (`.more` asks, `.rest`), `core.calendar.nothing_on` (`.more`), `core.calendar.next`, `core.calendar.nothing_ahead`, `core.calendar.found` (`.place`, `.no_place`), `core.calendar.not_found`, `core.calendar.free`, `core.calendar.busy`, each but `found` and `busy` also as `.partly` when a calendar did not answer; `core.calendar.added` (`.instead`), `core.calendar.which_day` (asks), `core.calendar.what_time` (asks), `core.calendar.removed`, `core.calendar.stays`, `core.calendar.read_only`, `core.calendar.private`, `core.calendar.failed` |
| Network           | None of its own (Home Assistant through the core)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| Home Assistant    | Action `calendar.get_events` with `return_response`; commands `calendar/event/create` and, for what it has just added itself, `calendar/event/subscribe` and `calendar/event/delete`; all on the calendars that are chosen                                                                                                                                                                                                                                                                                                                                                        |
| Secrets           | None                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| Locales           | `en` at first                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| Runtime libraries | None beyond the core's                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |

## User experience

| Said                                                                                                            | What happens                                           |
| --------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------ |
| "What's on today?", "what's happening at the weekend?", "what's on the calendar on Friday?"                     | Everything on those days, in order, each with its time |
| "What am I doing tomorrow?", "what's on my calendar this afternoon?"                                            | What is on that person's calendars and on everyone's   |
| "Am I free at nine tomorrow?", "are we doing anything after six on Friday?", "and at five?"                     | Free, or what is on at that time                       |
| "What is Sam doing on Friday?"                                                                                  | What is on Sam's                                       |
| "What's next on the calendar?", "when is my next appointment?"                                                  | The next one, with its day and time                    |
| "When is the dentist?", "when's the school play?", "when do the bins go out?"                                   | When it is next                                        |
| "Where is the dentist?"                                                                                         | The place it has, if the calendar says one             |
| "Are we free on Saturday?", "am I doing anything on Friday evening?"                                            | Free, or what is on                                    |
| "Add dentist to the calendar on Friday at three", "put swimming on my calendar for Saturday from ten to eleven" | It is added, and said back with its day and time       |
| "And on Saturday?", "what about Sam?"                                                                           | The last question for another day or person            |
| "Undo that", "no, at four", "no, on Sunday"                                                                     | What was just added is taken off again, or changed     |
| "Add the school play to the calendar"                                                                           | The character asks for which day, and at what time     |

- **Days** are today, tomorrow, the next day of that name, a date and a month. "Next Friday" is the one of next week, "the
  weekend" is Saturday and Sunday, and "this week" is the seven days from today.
- **What is read out:** the title, and the time unless it takes the whole day. What is over today is left out, and what
  has begun is said with "until". Of more than six things the first five are read, then how many more there are and
  whether to go on. Notes are never read.
- **A time** can be asked about too: "at three on Friday" is the hour from then, "between two and four", "from five for
  two hours" and "after six" are what they say. One that is over today, with no day named, is tomorrow's. The answer
  says which time was understood.
- **Free** is a time with nothing on it. Something that takes the whole day counts, so the answer says what is on
  instead of only "no".
- **A thing is found by a part of its title**, singular or plural, up to a year ahead. A calendar's own name counts
  too: "when do the bins go out?" finds "Recycling" on a calendar called "Bins". Without the word "calendar", such a
  question is only answered here when Home Assistant does not understand it and something of that name is on.
- **Adding.** With a day and a time the word "calendar" is not needed: "add dentist on Friday at three". Without an end it lasts an hour, and without a time the character asks for one; "all day" is an answer.
  "At three" is in the afternoon and "at nine" in the morning, unless it is said. Everything is said back with its day
  and when it begins, and "cancel that" or "no, at four" puts it right, for a minute. The new one is added before the
  old one is taken off, so that nothing is lost when that fails.
- **Changing or removing** something else on a calendar is done on a phone or in Home Assistant.
- "What's on?" and "what's next?" without the word calendar or a day are for what plays and for the page on a display.

### Whose

- Each calendar is everyone's or one person's. "We" and "the family" are everyone's, "I" and "my" are the person's own
  and everyone's. Where nobody has a calendar of their own, "my" is everyone's too. With nobody named it is everyone's,
  or where there is none of those, all that are not private.
- For "my", Seneschal has to know who asks, by the voice or by what they say (design 7.3); otherwise the character asks.
- **Private.** A person's calendar can be marked private. It is then read only when the voice is that person's, and
  otherwise the character says that it is somebody's own, without its name. It never says "nothing" of a time when
  such a calendar was asked about and left out.

## Configuration

Required:

- `calendars`: which of Home Assistant's calendars are used. Each has the person it is for, or everyone, and whether
  it is private. None is used until it is chosen.

Optional:

- `add_to`: the calendar that new things go on when nobody is named. By default the first of everyone's that can be
  added to.
- `read_at_once`: how many things are read out before the question whether to go on. 5 by default.

## Integration

Home Assistant's [calendars](https://www.home-assistant.io/integrations/calendar/), as the non-administrator user:

- **Reading** uses `calendar.get_events` for the days asked about, which already gives the world its holidays
  ([ADR-025](../adr/ADR-025-worlds.md)). A repeating event is given once for each time that it takes place.
- **How new it is** depends on the service. Home Assistant asks Google every 15 minutes, a calendar at a web address
  once a day, and a CalDAV server at the moment of the question. When not all answer within four seconds, the
  character says what it has, and names the calendar that is missing.
- **Adding** needs a calendar that Home Assistant can write to: local, Google and CalDAV ones. For others the
  character says that nothing can be added there.
- **Taking back** what was just added needs one that can also remove, so not a CalDAV one. There the character says
  that it has to be removed on the phone.
- **Days** are those of the household's time zone, also when the clocks change. Something that goes over midnight is on
  both days.
- The control patterns of `core.skill.homeassistant` (ADR-012) apply too: a calendar that they deny cannot be chosen.

## Privacy

What is on the chosen calendars is read aloud in the room where it was asked for, to whoever asks, except for
private ones. A voice proves nothing (ADR-006): a calendar whose contents nobody else may hear should not be chosen.
The module keeps nothing of a calendar, apart from what was last spoken of in each place, in memory, for ten
minutes. Titles are not written to logs.

## Health and fallback

Not shown until a calendar is chosen.

| Health     | Examples                                                             | Behaviour and fallback                                          |
| ---------- | -------------------------------------------------------------------- | --------------------------------------------------------------- |
| `degraded` | A chosen calendar is gone, denied, not available, or does not answer | The others are read, and the character says that one is missing |
| `down`     | Home Assistant unreachable                                           | `core.ha.unavailable`                                           |

## Future work

- "Good morning": the day's weather, what is on, what is due and what there is for dinner, in one answer.
- Moving or removing something by voice.
- "The day after", and saying until when something new is that takes several days.
- Being told before something begins.
- Showing the day on the display of the room while it is read.

## Definition of done

- [x] Each sentence above reaches its tool, with each day, part of a day and person.
- [x] Several calendars, all-day and repeating events, events over midnight and over several days, and the days when the
      clocks change are read as they should be.
- [x] A private calendar is only read to the matched voice of its person, and is not named to others.
- [x] Nothing is read from a calendar that was not chosen.
- [x] What is added is said back, and can be taken back or put right; nothing else on a calendar is changed.
- [x] A calendar that is slow, gone, read-only or denied has its own reply.
- [x] Each shipped character has lines for every outcome.
- [x] Tried through Home Assistant with a local calendar.
- [ ] Tried with a calendar on a server.
