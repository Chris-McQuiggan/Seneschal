# Timers Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Lets people ask for timers in their own words, and adds to Home Assistant's own voice timers what they
do not do. Timers stay in Home Assistant's timer lists, and Seneschal stores none (design 10.1,
[ADR-008](../adr/ADR-008-timers-in-home-assistant.md)).

## Status

Approved and built. [Ringing in several rooms](#ringing-in-several-rooms) has not been heard on a real
satellite.

## Manifest summary

| Field             | Value                                                                                                                                                                                                                                                                   |
| ----------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `core.skill.timers`                                                                                                                                                                                                                                                     |
| Kinds             | `skill`                                                                                                                                                                                                                                                                 |
| Module API        | 0 (internal)                                                                                                                                                                                                                                                            |
| Isolation         | `in_process`                                                                                                                                                                                                                                                            |
| Resources         | Negligible                                                                                                                                                                                                                                                              |
| Tools             | `core.timers.start`; `cancel`, `pause`, `resume`, `change` and `left`, for [the timer that is meant](#which-timer-is-meant); `ring`, for [where it rings](#what-it-adds) too; `core.timers.silence` (optional `name`), which anyone may use                             |
| Outcomes          | Home Assistant's, `core.ha.done.timer_*` and `core.ha.query_answer.timer`, for what it did; [the module's own](#what-comes-of-it); the core's `core.ask.room`; those of [ringing in several rooms](#what-it-adds)                                                       |
| Network           | None of its own (Home Assistant through the core)                                                                                                                                                                                                                       |
| Home Assistant    | `assist_satellite/get_configuration`; `timer_list/item/list`; `timer_list.create_timer`, `cancel_timer`, `pause_timer`, `unpause_timer`, `add_time`, `subtract_time`; delegation through `core.skill.homeassistant`; those of [ringing in several rooms](#what-it-adds) |
| Secrets           | None                                                                                                                                                                                                                                                                    |
| Locales           | `en` in v1                                                                                                                                                                                                                                                              |
| Runtime libraries | None beyond the core's                                                                                                                                                                                                                                                  |

## User experience

- "Set a timer for five minutes" gives one of Home Assistant's own voice timers: on the satellite that
  heard it, shown on its LED ring and on HA's timer list card.
- People need not know which sentences Home Assistant has: [asking for timers](#asking-for-timers).
- "Set a timer in the kitchen for ten minutes" from another room starts it on a kitchen
  satellite's list, and the reply names the kitchen.
- From the HA app's text chat, a timer request asks "which room?" and keeps listening.
- On the **Rooms and satellites** page the administrator can choose which satellite holds a room's timers when
  a room has several.

## Configuration

Optional:

- `room_timer_satellite`: per room, the satellite whose timer list holds timers started there by
  name. Default: a satellite with a paired display client, else the first by name.
- `snooze`: after how long what rang rings again when somebody says "snooze" and no time. 9 minutes by default.

## Asking for timers

### In people's own words

| Said                                                                                                               | What happens                                                                                                                                                    |
| ------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| "Set a ten minute timer", "time the eggs for six minutes", "let me know in an hour and a half"                     | A timer starts on the satellite that heard it                                                                                                                   |
| "Set a timer", "start the pasta timer"                                                                             | The character asks for how long; a number alone is minutes. A timer that is paused goes on instead                                                              |
| "Set a timer for five minutes and one for ten", "set timers for five and ten minutes"                              | Each starts, and the reply says so of each                                                                                                                      |
| "No, fifteen minutes", "I meant fifteen", "make it fifteen"                                                        | It starts anew for that long, by the same name, on the same list and ringing in the same rooms                                                                  |
| "Cancel that", "undo that", "bring it back"                                                                        | What was just done is taken back. A new timer is cancelled, time that was added is taken off, and a timer that was cancelled starts again with what it had left |
| "How long is left?", "is the pasta ready?", "what timers are running?"                                             | What is left of the one that is meant, or of each                                                                                                               |
| "Five more minutes", "add an hour and a half to the pasta timer", "take two minutes off"                           | It has that much more or less; with no length, the character asks for one. More than it has left is not taken off, because that would ring it                   |
| "Pause it", "go on", "restart the pasta timer"                                                                     | It pauses, goes on, or starts over                                                                                                                              |
| "Cancel the timer", "cancel both", "cancel all timers in the kitchen"                                              | That one is cancelled, or all of those                                                                                                                          |
| "Cancel the eggs timer and the rice timer", "add a minute to the eggs and rice timers"                             | It is done to both                                                                                                                                              |
| "Cancel them", "make them all three minutes", "undo that", after several in one sentence                           | It is done to all of those. Of several kinds of change the last is taken back, and the reply says which                                                         |
| "Stop the timer" while it rings here, or within a minute                                                           | The ringing stops, and no other timer is cancelled                                                                                                              |
| "Five more minutes" just after it rang                                                                             | It starts again for that long                                                                                                                                   |
| "Snooze", "snooze for five minutes", for a timer or an [alarm](skill-reminders.md) that rings here or did just now | It stops, and rings again in nine minutes, or in that long                                                                                                      |

### Which timer is meant

1. **The one that is named**, by its name, how long it was set for or its room, or as "the newest", "the
   second one" or "the other one". A name may be part of it or nearly it: "the lasagna timer" is the one
   called "beef lasagne".
2. **The one last spoken of**, until a minute after the reply: "it", "that one", "the timer". Several that one
   sentence was about are "them" or "both of them", and which of those "it" is gets asked.
3. **The nearest**: on the satellite that was asked, else in its room, on its floor or in the house.
4. When several fit, the character asks which. The answer may be a name, a length, a room, a place in the
   question ("the second one") or "all of them". "A timer" and "one of my timers" are asked about too.

- "All timers" are all in the house. "My timers", "the timers" and "both" are all of the nearest.
- When none fits, the character says which there are, or how long ago that one rang: until an hour after it
  did for one that is named, five minutes for any other.
- What does not say that it is about a timer is only taken for one when it can be. "Is the pasta ready?"
  needs a timer of that name; "cancel that", "pause it" and "no, fifteen" need a reply about a timer in the
  minute before; "how long is left?" needs one to be running. Otherwise the next skill gets it, and then
  Home Assistant.

### How Home Assistant is asked

- **A timer on a list is changed by its ID**, whatever others are called. When nothing tells the timers that
  fit apart, the character asks whether all of them are meant or only the first; "the second one" is
  understood too.
- **Its own agent does the rest**: it starts timers, says how long is left, and is told what a list refuses.
  It is asked for the device and the satellite that heard the request, told in a sentence that
  it has. `words.json` has these for each language. For what it did, the reply says which timer, and what is
  left.
- **For that timer alone.** Home Assistant finds a timer by its name, its length or its room, or as the
  nearest. The satellites' lists are read first, and only a sentence by which it finds the very timer that
  is meant is used. It goes by its own rooms, not by those that an administrator gives a satellite here.
- **An administrator's own sentence** in Home Assistant comes first: that is asked as it was said.
- **Timers on no list.** A device may keep its timers where Seneschal cannot read them. With none on the
  lists, Home Assistant is asked all the same.
- A language that `words.json` does not have is left to Home Assistant, as it was said.
- Which timers a satellite or a chat last spoke of, and what takes back the last change, are kept in memory
  for ten minutes.

### What comes of it

| Outcome                                                               | When                                                                                     |
| --------------------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| `core.timer.how_long`, `core.timer.how_much`                          | It asks for how long, or for how much more or less                                       |
| `core.timer.which`                                                    | It asks which of several (`timers`)                                                      |
| `core.timer.left`                                                     | What is left of several timers, or which are running (`timers`, `count`)                 |
| `core.timer.not_found`                                                | No such timer; which are running instead (`timers`)                                      |
| `core.timer.over`                                                     | It rang already (`ago`)                                                                  |
| `core.timer.too_much`                                                 | More was to be taken off than it has left (`left`)                                       |
| `core.timer.which_alike`, `core.timer.cancel_alike`                   | Nothing tells several apart: it asks whether all are meant or only the first (`timers`)  |
| `core.timer.alike`                                                    | The same, on a list that refuses to be asked for one of them: nothing is done (`timers`) |
| `core.timer.started`, `core.timer.no_timer_list`, `core.timer.failed` | A timer was started in a room, or could not be                                           |

### What it cannot do

- Set several timers for the same length in one request ("two timers for five minutes").
- End a timer at a time of day ("until half past ten"), or do something when it ends ("remind me to ...").

## Integration

Home Assistant timer lists ([2026.12 release](https://www.home-assistant.io/blog/2026/12/02/release-202612/);
every kind of satellite has one from 2027.1, as [the HA document](../integrations/home-assistant.md#timers)
explains):

- `core.timers.start` with a named room (an argument, design 8): find that area's timer-capable
  satellites through `assist_satellite/get_configuration` (its `timer_list_entity_id`), choose one
  as configured, and call `timer_list.create_timer` with the duration and name.
- `core.timers.start` with no room: if the request's satellite has a timer list, Home Assistant's agent
  starts it there; otherwise return the core's `core.ask.room`, and the core keeps the call open for a
  room in the follow-up (design 6.5), then runs it with the room as its `room` argument.
- A room is an area ID, from the core's `area` list of Home Assistant's area names. A room's
  satellites, with the administrator's room overrides, come from the module host's places.
- `cancel`, `pause`, `resume` and `change` act on each timer that is meant by its ID, on the list that
  holds it: `timer_list.cancel_timer`, `pause_timer`, `unpause_timer`, `add_time` and `subtract_time`. If
  the list refuses, Home Assistant's agent is told in words. A character that may not have requests
  passed on to Home Assistant may not do this either: the tool asks the module host first (`refusal`).
- The tools say in their manifest that they ask Home Assistant's agent themselves (`delegates`), which they
  do through the module host. The core first asks whether an administrator wrote a sentence there for what
  was said, and leaves the request to Home Assistant if so.

## Privacy

None beyond timer names, which stay in Home Assistant.

## Health and fallback

| Health     | Examples                              | Behaviour and fallback                                            |
| ---------- | ------------------------------------- | ----------------------------------------------------------------- |
| `degraded` | A room has no timer-capable satellite | Starting there returns `core.timer.no_timer_list`                 |
| `down`     | Home Assistant unreachable            | `core.ha.unavailable`; the character says timers aren't available |

## Ringing in several rooms

For v2 (design 10.1).

### What people can say

| Said                                                                                                                                          | What happens                                                                         |
| --------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| "Set a ten minute timer and ring it in the study too"                                                                                         | The timer is on the list of the satellite that heard it, and also rings in the study |
| "Set a pasta timer in the kitchen for ten minutes and ring it in the study"                                                                   | On the kitchen's list, and also rings in the study                                   |
| "... and ring it in the study and the hall", "... upstairs", "... everywhere"                                                                 | Also rings in both, in every room of that floor, or in every other room that can     |
| "Set a ten minute timer in the kitchen and the study", "... here and in the study"                                                            | On the list of the first room, and also rings in the second                          |
| "Set a ten minute timer in the kitchen and tell me when it's done", "... tell the study when it's done"                                       | On the kitchen's list, and also rings where that was said, or in the study           |
| "Ring the pasta timer in the study too", "ring my timer everywhere", "tell me when the timer is done", "tell everyone when the pasta is done" | Adds rooms to a timer that is already running                                        |
| "Don't ring it in the study", "don't ring it anywhere else", "only ring it here"                                                              | Takes rooms away again                                                               |
| "Stop", "be quiet", "stop the pasta timer", while it rings                                                                                    | Silences it in every room                                                            |

- The reply names the rooms, so that a mishearing is obvious. "Everywhere" is confirmed as such.
- A running timer is found as [for any other request](#which-timer-is-meant).
- "When it's done" and "when the pasta is done" may be about something else. With no such timer
  running, the request is left to the next skill, and then to Home Assistant.
- Any running timer can be given rooms, including one started through Home Assistant's own commands.
- For a room or a floor that the home does not have, the character says that it does not know it, and no
  timer starts.
- **Quiet times** (design 8). "Everywhere" and a floor leave out the rooms whose quiet time it is when
  the timer finishes. The reply says which will not hear it. A room that was named rings all the same.

### How it rings

When the timer finishes, the satellite that holds it rings as usual. In each other room, one
satellite, chosen as for starting a timer there:

1. says which timer it is, once, with `assist_satellite.announce`: "The pasta timer in the kitchen has
   finished." The words are the room's own character's (`core.timer.finished`), in that satellite's voice;
2. then rings like a timer of its own, until someone stops it.

An announcement ends whatever the satellite is doing in Home Assistant. If the satellite is listening
or answering, Seneschal waits until it is idle, for up to 15 seconds, then announces anyway.

**Stopping it anywhere stops it everywhere:** with the satellite's own "stop" word or button, or by
asking any character. Two timers that ring on one satellite are one sound there, so stopping one of
them there stops both.

#### The ringing switch

Satellites tell Home Assistant that they are ringing through a **Timer ringing** switch. It is on
while a timer rings. Turning it on starts the ringing, and turning it off silences it. Seneschal turns
it on in the other rooms, follows it on every satellite involved, and turns the rest off when one goes
off. The satellite's own limit on how long it rings still applies.

| Satellite                                                                         | Has the switch                                            |
| --------------------------------------------------------------------------------- | --------------------------------------------------------- |
| [Linux Voice Assistant](https://github.com/OHF-Voice/linux-voice-assistant) 2.2.1 | Yes                                                       |
| [Home Assistant Voice PE](https://github.com/esphome/home-assistant-voice-pe)     | In its development firmware; hidden in the 26.9.0 release |
| Others                                                                            | If their software provides it                             |

A satellite without the switch still takes part, by speaking:

- While a satellite with the switch rings, it repeats the announcement every 30 seconds, and stops
  when the ringing does.
- If no satellite involved has one, nothing says that the timer was dealt with, so it announces
  three times in all, 30 seconds apart, and stops sooner if anyone asks a character to stop. The
  satellite that holds the timer is then silenced on the satellite itself.
- The **Rooms and satellites** page says which satellites cannot ring for another room.

### How it works

- With rooms to ring, `core.timers.start` creates the timer itself, also on the requesting satellite's
  own list, because it needs the timer's ID, which `timer_list.create_timer` returns. A request
  without them behaves as it does now.
- `core.timers.ring` reads the satellites' lists (`timer_list/item/list`) to find a running timer, and
  changes the rooms kept for its ID.
- `core.timers.silence` acts only while a timer rings through Seneschal. At any other time "stop" is
  declined, and goes where it did before. "Stop the timer" also turns off the switch of a satellite that
  rings by itself. It is a tool that ends a sound (`silences`, design 6.5): anyone
  may use it, whatever the character may do, even while a question waits for its answer, and one "stop"
  also ends what a display sounds.
- It subscribes to a list with `timer_list/item/subscribe` while it has a timer to watch there, and
  subscribes again after a reconnection or when the list becomes available again. A timer that
  finished less than a minute before still rings in its rooms; an older one does not.
- Cancelling the timer, by voice or anywhere else in Home Assistant, cancels the ringing. Pausing or
  adding time needs nothing: only finishing counts.
- A satellite's switch is found on its device by the name its software gives it, whatever it has been
  renamed to in Home Assistant.

### What it keeps

The rooms to ring, by timer ID, in memory until the ringing ends. If Seneschal restarts first, the
timer rings only on its own satellite. Home Assistant forgets its timers when it restarts, and the
rooms go with them.

### What it adds

| Part                                       | Addition                                                                                                                                                                                                                                                                                                                                                                             |
| ------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Home Assistant                             | Actions `assist_satellite.announce`, and `switch.turn_on` and `switch.turn_off` on satellites' **Timer ringing** switches and no others; commands `timer_list/item/subscribe`, `timer_list/item/list`, `subscribe_entities` on the switches, `get_states` and the entity registry. No admin user                                                                                     |
| `core.timers.start` and `core.timers.ring` | Where it rings: `ring`, a room, `*` for everywhere or `here` for where it was said; `also`, a second room; `floor`, Home Assistant's, or `storey`, a word such as "upstairs" that a floor may go by; `nowhere`, a room that the home does not have                                                                                                                                   |
| New tools                                  | `core.timers.ring` (timer, rooms, add or take away); `core.timers.silence` (name)                                                                                                                                                                                                                                                                                                    |
| Outcomes                                   | `core.timer.started_ringing` (duration, name, room, ringing rooms, rooms that will not); `core.timer.ringing_changed` (name, ringing rooms, rooms that will not); `core.timer.rings_here` (name), for one that already rings where it was asked for; `core.timer.which` (timers); `core.timer.not_found` (name); `core.timer.finished` (duration, name, room); `core.timer.silenced` |
| Module API                                 | A subscription that a module can hold through its host, and a way to have an outcome worded for a room's character                                                                                                                                                                                                                                                                   |
| Response packs                             | Lines for each outcome, with the core's default lines as the fallback                                                                                                                                                                                                                                                                                                                |
| Health and fallback                        | A room that cannot announce, or whose quiet time it will be, is named in the reply when the timer starts; a failed announcement is logged                                                                                                                                                                                                                                            |

### Limits

- Whether each kind of satellite can announce and then ring, and how loudly, needs checking on real
  devices. The switch was read from the satellites' source, not tried.

### Done when

- [x] A timer started with a room to ring is announced there when it finishes, against a Home
      Assistant container with two simulated satellites. Those have no switch, so ringing through
      it is tested only against a fake.
- [x] Stopping it on either satellite, or by asking a character, silences both.
- [x] A satellite without the switch repeats only while another rings, or three times when none can
      tell.
- [x] Rooms can be added to a running timer and taken away again, and it is asked which timer when
      several fit.
- [x] A floor, two rooms, everywhere and "here" can be asked for, and a quiet time is kept in rooms
      nobody named.
- [x] Cancelling it, or a restart of Seneschal, rings nothing elsewhere.
- [x] A reconnection to Home Assistant while the timer runs does not lose the ringing.
- [x] A satellite that is listening is not interrupted within the wait.
- [ ] Heard on a real satellite with the switch, and one without.

## Future work

- Timers from the HA app once Home Assistant's mobile app timer lists are released.

## Definition of done

- [x] Against a Home Assistant container with a simulated Wyoming satellite: delegated start,
      cancel, pause and status act on that satellite's timer list.
- [x] No timer changes that nobody meant: each sentence that Home Assistant is told is one of its own, and
      finds the timer that is meant and no other (tested with its English sentences and with homes made up at
      random).
- [x] It is asked which of several is meant, by name, length, room or place in the question, and said when
      nothing tells them apart.
- [x] What was just done is taken back, and a length that was misheard is put right.
- [x] Several timers are set, changed and cancelled in one sentence, and are "them" after it.
- [x] Starting in a named room creates the timer on that room's chosen list (spike S11).
- [x] A request with no device asks for a room and completes from the follow-up.
- [x] Seneschal stores no timer data.
