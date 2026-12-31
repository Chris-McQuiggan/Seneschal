# Alarms and Reminders Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Alarms, reminders and requests for later, by voice: "wake me at seven", "remind me to take the bins out
tomorrow", "turn off the lights at ten". They are events in a Home Assistant calendar
([ADR-034](../adr/ADR-034-alarms-and-reminders-in-a-calendar.md)), where they can also be seen and changed on a
phone. A display shows a reminder when it is due, and what is coming.

## Status

Approved, and built. Not tried with a real satellite, nor on a display's own hardware.

## Stages

Each stage is complete by itself.

| Stage | What it adds                                                                                    |
| ----- | ----------------------------------------------------------------------------------------------- |
| 1     | Alarms and reminders, by voice                                                                  |
| 2     | [On a display](#on-a-display): the reminder that is due, and seeing and changing what is coming |
| 3     | Requests for later                                                                              |

## Manifest summary

| Field             | Value                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `core.skill.reminders`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| Kinds             | `skill`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| Module API        | 0 (internal)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| Isolation         | `in_process`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| Resources         | Negligible                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| Tools             | `core.alarms.set` (time, days, name, room), `core.alarms.list`, `core.alarms.cancel`, `core.alarms.change`; `core.reminders.add` (what, time, days, for whom, room), `core.reminders.list`, `core.reminders.cancel`, `core.reminders.change`, `core.reminders.again`, `core.reminders.done`; `core.reminders.instead` and `undo`, for a minute after one was set; `core.later.add` (request, time, days), `core.later.list`, `core.later.cancel`                                                                                            |
| Outcomes          | For each of the three: set, which there are, none, cancelled, changed, which one is meant (asks), only the next or all (asks), at what time (asks); `core.reminders.due` and `core.reminders.late` for what is said at its time; `core.reminders.only_times`, `only_days` and `unclear` for what cannot be; `core.later.not_understood` and `core.later.personal` for a request that nothing would come of, `core.later.not_done` for one that did not work and `core.later.not_done.late` for one that was missed; `core.reminders.failed` |
| Network           | None of its own (Home Assistant through the core)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| Home Assistant    | Commands `calendar/event/subscribe`, `create`, `update` and `delete`, on the chosen calendar only; `subscribe_entities` for whether that is there; `timer_list.create_timer`, `cancel_timer` and `assist_satellite.announce`, which are used already                                                                                                                                                                                                                                                                                        |
| Display clients   | Over the Surface API: what is due, what is coming, and what is answered or changed there                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| Secrets           | None                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| Locales           | `en` at first                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| Runtime libraries | None beyond the core's                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |

## User experience

### Alarms

| Said                                                                                       | What happens                                                                                                 |
| ------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------ |
| "Set an alarm for seven", "wake me at half past six tomorrow"                              | It rings in the room where it was asked for                                                                  |
| "Set an alarm for seven every weekday", "... at weekends", "... every Monday and Thursday" | It rings on each of those days                                                                               |
| "Set a school alarm in the kitchen for quarter past eight"                                 | It has that name, and rings in that room                                                                     |
| "What alarms are there?", "when does my alarm go off?", "how long until my alarm?"         | Those of this room, or of the whole home, the soonest first                                                  |
| "Cancel my alarm", "cancel the seven o'clock alarm", "cancel the seven one"                | It is gone. When several fit, the character asks which; when it repeats, whether only the next one or all    |
| "No alarm tomorrow"                                                                        | Only tomorrow's is left out                                                                                  |
| "Change it to eight", "cancel it", just after the character said when one is               | It is changed or cancelled, when only one was said. "Undo that" is not for it: nothing was done to it        |
| "Move my alarm to half past seven"                                                         | It is at that time, once or always as was asked                                                              |
| "Snooze", "ten more minutes", while it rings or just after                                 | [The timers module](skill-timers.md#in-peoples-own-words) has it ring again in nine minutes, or in that long |

### Reminders

| Said                                                                           | What happens                                               |
| ------------------------------------------------------------------------------ | ---------------------------------------------------------- |
| "Remind me to take the bins out tomorrow at seven pm"                          | The character says it at that time, where it was asked for |
| "Remind me in twenty minutes to check the oven"                                | The same                                                   |
| "Remind me to call mum", "remind me tomorrow to ..."                           | The character asks at what time                            |
| "Remind Sam to feed the cat at six", "remind everyone that dinner is at seven" | It is said in every room, to Sam or to everyone            |
| "Remind me every Monday evening to put the bins out"                           | It is said on each of those days                           |
| "What are my reminders?", "what do I have to remember tomorrow?"               | They are read out, the soonest first                       |
| "Cancel the reminder about the bins"                                           | It is gone                                                 |
| "Done", "thank you", after a reminder                                          | It is not said a second time                               |
| "Remind me again in ten minutes", "... tomorrow"                               | It is said again then                                      |

### On a display

Each display shows these in its own way.

| When                                                    | What happens                                                                                        |
| ------------------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| A reminder is due                                       | It shows as it is said, with whom it is for and its time                                            |
| Somebody touches that it is done, or says so            | It goes from every display, and is not said again                                                   |
| Somebody puts it off there, or by voice                 | The same, until it is due again                                                                     |
| Nobody answers                                          | The display keeps it for whoever comes later                                                        |
| The room has a display and no satellite                 | It shows there, and the display makes a sound for it                                                |
| Somebody looks at what is coming                        | Every alarm, reminder and request for later, the soonest first, each with its days, room and person |
| Somebody adds or changes one there                      | The same as by voice: what, when, on which days, where and for whom                                 |
| Somebody cancels one there, or changes one that repeats | Only the next one or all, as they choose                                                            |

- A reminder for a room shows on the displays of that room, and one for the whole home on every display.
- An alarm rings as a timer, so a display that shares the satellite's list shows it and can end it, as today.
- A display that shows Home Assistant's calendars should leave this one out of them, or everything is there twice.

### Requests for later

| Said                                                                                  | What happens                                                      |
| ------------------------------------------------------------------------------------- | ----------------------------------------------------------------- |
| "Turn off the lights at ten", "at seven, turn the heating on"                         | It is done then, as if it had been said in this room at that time |
| "Play the radio at eight every morning", "what's the weather, every weekday at seven" | The same, on each of those days; what is asked is answered aloud  |
| "Lock the front door tonight", "turn the heating on tomorrow"                         | At 8 in the evening; tomorrow, the character asks at what time    |
| "What's planned for tonight?", "what are you going to do?"                            | What is to be done, and when                                      |
| "Cancel what's planned for ten", "don't turn off the lights after all"                | It is not done                                                    |

- "Turn off the lights in ten minutes" stays with Home Assistant's agent, as today.
- What nobody would understand is said at once, and not written down. So is what the character may not do, and what
  depends on who asks, since nobody is there to ask then.
- When it was done nothing is said, since it can be seen. When it did not work, or would have needed an answer, the
  character says so in that room. The reason is in Seneschal's log, and is said to whoever asks for the same again.
- A time that another request has room for belongs to that: "what's the weather at seven" is the forecast, and "tell
  everyone that dinner is at eight" a message. "Play the radio at eight" is for later, as nothing is called "the radio
  at eight". A question for tonight or tomorrow without a time, such as "is anyone home tonight?", is not for later.
- A sentence with a time that an administrator wrote in Home Assistant comes first.
- "What's planned?" is answered with the requests for later that there are. With none it is for the household's
  calendars.
- One that is written in the calendar without a place is done once for the whole home, as if it was said in no room. One
  with several places is done in each.

### When

- **A time** is any that people say: "seven", "half past six", "half six", "19:30", "noon", "in an hour and a half". Without a day
  it is the next time that the clock shows it. An alarm for five to eleven is in the morning unless the evening
  is named.
- **Morning or evening?** On another day than today, or on days that repeat, "six" may be either: the character
  asks "am or pm?". It does not ask for an alarm from five to eleven, nor for twelve, which is noon.
- **A part of the day** is a time too, for a reminder or a request: the morning is at 8, lunchtime at 12, the afternoon at 15, the
  evening at 19, tonight at 20.
- **Somebody it does not know.** "Remind the plumber at six" is answered with that nobody here is called so. The names
  are those on the **People** page.
- **The reply names the day and the time**, and the room if it is another one. "No, half past", "make that two hours" and "cancel that" put it
  right, for a minute.
- **The clocks change:** an alarm at seven is at seven before and after it.
- **Repeating** is on days of the week. For "every month" or "every other day" the character says that it cannot.
- **Only times:** for "when I get home" or "when the washing is done" the character says that it only knows times.

### Where

- An alarm, a request for later or a reminder for "me" is for the room where it was asked for, or the one that was named. From a chat
  without a room the character asks which.
- A reminder for somebody else, or for everyone, is for the whole home, since Seneschal does not know where anybody
  will be ([ADR-007](../adr/ADR-007-room-from-device.md)). "Remind Sam in the study" names a room.
- In a room with several satellites it is the one that holds the room's timers
  ([the timers document](skill-timers.md#configuration)). An alarm needs a satellite in its room. A reminder needs
  a satellite or a display.
- The words are put as for the one who hears them: "to call my mum" becomes "call your mum", as in
  [messages](skill-calls.md#user-experience).

## Configuration

Required:

- `calendar`: the calendar for them. The panel offers those that Home Assistant can write to, and to make one.
  Until then the character says that it keeps timers, but no alarms or reminders, as today.

Optional:

- `snooze`: for how long a reminder is put off when somebody says "later" and no time. 9 minutes by default. For what
  rings, an alarm included, that is [a setting of the timers module](skill-timers.md#configuration).
- `parts_of_the_day`: at what time each is.
- `say_again`: after how long a reminder is said a second time, or never. 2 minutes by default.

For each display, on the **Display clients** page: whether it shows reminders and what is coming, and whether they
can be changed there. Both are on by default, since anyone in the room can do the same by voice. A display that may
only show them cannot answer a reminder for the others either.

## Integration

- **The calendar** is a [local one](https://www.home-assistant.io/integrations/local_calendar/) or another that Home
  Assistant can add to, change and delete from. How an event says what it is, for whom and where is in
  [the ADR](../adr/ADR-034-alarms-and-reminders-in-a-calendar.md#decision).
- **Making one** is part of the one-time sign-in of a Home Assistant administrator, as for the pipelines
  (design 5.3). It adds a local calendar called "Alarms and reminders", or finds the one of that name, and chooses
  it here. The **Setup** page offers it until a calendar is chosen.
- **Following it.** The module subscribes to the next two days, and subscribes again each day, after a reconnection,
  and when Home Assistant has loaded the calendar again. It also reads the calendar every 15 minutes, so that a
  change is never missed for longer.
- **Ringing.** About a minute before an alarm the module starts a timer on the list of the room's satellite, with
  the alarm's name and what is left of the minute. If that list is gone before then, as after a restart of Home
  Assistant, it starts the timer again. Cancelling the alarm in that minute cancels the timer. "Everywhere"
  rings as a [timer in several rooms](skill-timers.md#ringing-in-several-rooms).
- **Saying.** A reminder is an announcement with the satellite's chime, as a message is. A satellite that is
  listening or answering is waited for, for up to 15 seconds.
- **Showing.** A client says in its hello that it can show them, and is sent:
  - each reminder that is due where it is, whether it is said there too, and whether it is a quiet time; and then
    that it was answered, or that nobody did;
  - what is coming, again after each change.

  The client sends what was answered, added, changed or cancelled on it. The core checks that as it does a spoken
  request, and says why when it cannot be done. The messages are in
  [the Surface SDK's guide](../../protocol/surface/README.md#alarms-and-reminders). Which reminders were due and which
  were answered is remembered for a day, in memory: after a restart a display keeps what it shows until somebody
  answers it.
- **Doing.** The words are matched when they are asked for, as the **Phrases** page tries a request, and
  run at their time as a request of that room, with what the character may do then. Both are the core's
  (`host.requests` in the module API), so that a request for later goes the same way as any other. No question waits for
  an answer, and nobody is taken to have asked.
- The control patterns of `core.skill.homeassistant` (ADR-012) apply: a calendar that they deny cannot be chosen.

## Privacy

What a reminder says stands in the calendar, for everyone who can see that in Home Assistant, and is said aloud in its
room. On a display it can be read until somebody answers it, and what is coming whenever somebody opens the list.
The administrator can keep both off a display. What a request asks for, and the answer to a question, are there to be read and heard in the same way. Seneschal keeps
no copy, and writes no titles to its logs.

## Health and fallback

Not shown until a calendar is chosen.

| Health     | Examples                                                                                                                 | Behaviour and fallback                                                                         |
| ---------- | ------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------- |
| `degraded` | The calendar is gone, denied or not available; an alarm is for a room without a satellite; the last alarm could not ring | The character says that it cannot keep alarms just now; the panel names the alarm and the room |
| `down`     | Home Assistant unreachable                                                                                               | `core.ha.unavailable`                                                                          |

## Limits

- An alarm depends on Home Assistant, Seneschal and the satellite, all at once. For a flight, a phone is the better
  clock.
- How loud a satellite rings, and for how long, is the satellite's.

## Future work

- An alarm that wakes with music, the radio or a light.
- Alarms that leave out holidays, from the world's calendar.
- Reminders on a phone, and for when something happens at home.

## Definition of done

Stage 1:

- [x] Each sentence above reaches its tool, with each way to say a time and a day.
- [x] An alarm rings at its time on the satellite of its room, repeats on its days, and is left out or moved for
      one day.
- [x] A reminder is said in its room, to whom it is for, and not again once somebody has answered.
- [x] One that was added, changed or removed in Home Assistant behaves the same as one that was asked for.
- [ ] Nothing is lost or done twice over a restart of Seneschal or of Home Assistant, a reconnection, a reload of the
      calendar, and a change of the clocks.
- [x] Nothing in the calendar changes that was not meant, tested with calendars made up at random.
- [x] Each shipped character has lines for every outcome.
- [ ] Heard on a real satellite.

Stage 2:

- [x] A reminder is on the displays of its room as it is said, and gone from all of them once it is answered, by voice
      or by touch.
- [x] One that nobody answered stays, and one that was missed shows with its time.
- [x] What is coming is the same on every display, by voice and in the calendar, after each kind of change.
- [x] A display that may only show them can change nothing, and one that may not is sent nothing.
- [x] A display that connects again is up to date, and shows nothing twice.
- [ ] Tried with a real display.

Stage 3:

- [x] A request is done at its time with the limits of that room and character, and not when it is asked for.
- [x] What nobody understands is refused at once, and what did not work is said.
