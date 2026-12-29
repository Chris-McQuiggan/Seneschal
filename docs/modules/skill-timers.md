# Timers Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Adds to Home Assistant's own voice timers what they do not do, so that timers stay in Home
Assistant's timer lists and Seneschal stores none (design 10.1,
[ADR-008](../adr/ADR-008-timers-in-home-assistant.md)).

## Status

Approved and built. [Ringing in several rooms](#ringing-in-several-rooms) has not been heard on a real
satellite.

## Manifest summary

| Field             | Value                                                                                                                                                                                                                                                                  |
| ----------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `core.skill.timers`                                                                                                                                                                                                                                                    |
| Kinds             | `skill`                                                                                                                                                                                                                                                                |
| Module API        | 0 (internal)                                                                                                                                                                                                                                                           |
| Isolation         | `in_process`                                                                                                                                                                                                                                                           |
| Resources         | Negligible                                                                                                                                                                                                                                                             |
| Tools             | `core.timers.start` (`hours`, `minutes`, `seconds`, optional `name`, `room` and [where else it rings](#what-it-adds)); `core.timers.ring` (optional `name`, `it`, `change`, `timer` and where it rings); `core.timers.silence` (optional `name`), which anyone may use |
| Outcomes          | `core.timer.started` (duration, name, room), `core.timer.no_timer_list` (room), `core.timer.failed` (room); the core's `core.ask.room`; those of [ringing in several rooms](#what-it-adds)                                                                             |
| Network           | None of its own (Home Assistant through the core)                                                                                                                                                                                                                      |
| Home Assistant    | `assist_satellite/get_configuration`; `timer_list.create_timer`; delegation through `core.skill.homeassistant`; those of [ringing in several rooms](#what-it-adds)                                                                                                     |
| Secrets           | None                                                                                                                                                                                                                                                                   |
| Locales           | `en` in v1                                                                                                                                                                                                                                                             |
| Runtime libraries | None beyond the core's                                                                                                                                                                                                                                                 |

## User experience

- "Set a timer for five minutes" behaves exactly as Home Assistant's own voice timers: on the
  satellite that heard it, shown on its LED ring and on HA's timer list card.
- "Set a timer in the kitchen for ten minutes" from another room starts it on a kitchen
  satellite's list, and the reply names the kitchen.
- From the HA app's text chat, a timer request asks "which room?" and keeps listening.
- Cancel, pause, resume, add time and "how long is left" go straight to Home Assistant, which
  finds timers in every room.
- On the **Devices** page the administrator can choose which satellite holds a room's timers when
  a room has several.

## Configuration

Optional:

- `room_timer_satellite`: per room, the satellite whose timer list holds timers started there by
  name. Default: a satellite with a paired display client, else the first by name.

## Integration

Home Assistant timer lists ([2026.12 release](https://www.home-assistant.io/blog/2026/12/02/release-202612/);
every kind of satellite has one from 2027.1, as [the HA document](../integrations/home-assistant.md#timers)
explains):

- `core.timers.start` with a named room (an argument, design 8): find that area's timer-capable
  satellites through `assist_satellite/get_configuration` (its `timer_list_entity_id`), choose one
  as configured, and call `timer_list.create_timer` with the duration and name.
- `core.timers.start` with no room: if the request's satellite has a timer list, decline, so that the
  router delegates the original text to Home Assistant and its own behaviour applies; otherwise
  return the core's `core.ask.room`, and the core keeps the call open for a room in the follow-up
  (design 6.5), then runs it with the room as its `room` argument.
- A room is an area ID, from the core's `area` list of Home Assistant's area names. A room's
  satellites, with the administrator's room overrides, come from the module host's places.
- Every other timer sentence is left unmatched, so the router delegates it to Home Assistant.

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
- A running timer is found by its name, else by its length ("the ten minute timer"), else by its room
  ("the kitchen timer"). One that is given none of these is the only one on the requesting
  satellite's list, else the only one in the house. When several fit, the character asks which.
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
- The **Devices** page says which satellites cannot ring for another room.

### How it works

- With rooms to ring, `core.timers.start` creates the timer itself, also on the requesting satellite's
  own list, because it needs the timer's ID, which `timer_list.create_timer` returns. A request
  without them behaves as it does now.
- `core.timers.ring` reads the satellites' lists (`timer_list/item/list`) to find a running timer, and
  changes the rooms kept for its ID.
- `core.timers.silence` acts only while a timer rings through Seneschal. At any other time "stop" is
  declined, and goes where it did before. It is a tool that ends a sound (`silences`, design 6.5): anyone
  may use it, whatever the character may do, even while a question waits for its answer, and one "stop"
  also ends what a display sounds.
- The question which timer is meant takes its name, its length ("the five minute timer") or its
  room for an answer, whichever only one of them has. When nothing tells them apart, they are
  named and nothing changes.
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

- [ ] Against a Home Assistant container with a simulated Wyoming satellite: delegated start,
      cancel, pause and status act on that satellite's timer list.
- [x] Starting in a named room creates the timer on that room's chosen list (spike S11).
- [x] A request with no device asks for a room and completes from the follow-up.
- [x] Seneschal stores no timer data.
