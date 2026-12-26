# Timers Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Adds to Home Assistant's own voice timers what they do not do, so that timers stay in Home
Assistant's timer lists and Seneschal stores none (design 10.1,
[ADR-008](../adr/ADR-008-timers-in-home-assistant.md)).

## Status

Approved. [Ringing in several rooms](#ringing-in-several-rooms) is a draft, awaiting approval.

## Manifest summary

| Field             | Value                                                                                                              |
| ----------------- | ------------------------------------------------------------------------------------------------------------------ |
| ID                | `skill.timers`                                                                                                     |
| Kinds             | `skill`                                                                                                            |
| Module API        | 0 (internal)                                                                                                       |
| Isolation         | `in_process`                                                                                                       |
| Resources         | Negligible                                                                                                         |
| Tools             | `timers.start` (`hours`, `minutes`, `seconds`, optional `name`, optional `room`)                                   |
| Outcomes          | `timer.started` (duration, name, room), `timer.no_timer_list` (room), `timer.failed` (room); the core's `ask.room` |
| Network           | None of its own (Home Assistant through the core)                                                                  |
| Home Assistant    | `assist_satellite/get_configuration`; `timer_list.create_timer`; delegation through `skill.homeassistant`          |
| Secrets           | None                                                                                                               |
| Locales           | `en` in v1                                                                                                         |
| Runtime libraries | None beyond the core's                                                                                             |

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

- `timers.start` with a named room (an argument, design 8): find that area's timer-capable
  satellites through `assist_satellite/get_configuration` (its `timer_list_entity_id`), choose one
  as configured, and call `timer_list.create_timer` with the duration and name.
- `timers.start` with no room: if the request's satellite has a timer list, decline, so that the
  router delegates the original text to Home Assistant and its own behaviour applies; otherwise
  return the core's `ask.room`, and the core keeps the call open for a room in the follow-up
  (design 6.5), then runs it with the room as its `room` argument.
- A room is an area ID, from the core's `area` list of Home Assistant's area names. A room's
  satellites, with the administrator's room overrides, come from the module host's places.
- Every other timer sentence is left unmatched, so the router delegates it to Home Assistant.

## Privacy

None beyond timer names, which stay in Home Assistant.

## Health and fallback

| Health     | Examples                              | Behaviour and fallback                                       |
| ---------- | ------------------------------------- | ------------------------------------------------------------ |
| `degraded` | A room has no timer-capable satellite | Starting there returns `timer.no_timer_list`                 |
| `down`     | Home Assistant unreachable            | `ha.unavailable`; the character says timers aren't available |

## Ringing in several rooms

Draft for v2, awaiting approval (design 10.1). Nothing here is built.

### What people can say

- "Set a ten minute timer and ring it in the study too": the timer is on the list of the satellite
  that heard it, and also rings in the study.
- "Set a pasta timer in the kitchen for ten minutes and ring it in the study": on the kitchen's
  list, and also rings in the study.
- "Set a ten minute timer and ring it everywhere": also rings in every other room with a satellite
  that can announce.

The reply names the rooms, so that a mishearing is obvious. "Everywhere" is confirmed as such.

### How it works

- With rooms to ring, `timers.start` creates the timer itself, also on the requesting satellite's
  own list, because it needs the timer's ID, which `timer_list.create_timer` returns. A request
  without them behaves as it does now.
- It subscribes to that list with `timer_list/item/subscribe` while it has a timer to watch, and
  subscribes again after a reconnection or when the list becomes available again. A timer that
  finished less than a minute before is still announced; an older one is not.
- When the timer finishes, the satellite that holds it rings as usual. In each other room, one
  satellite announces it once with `assist_satellite.announce`: "The pasta timer in the kitchen has
  finished." The room's satellite is chosen as for starting a timer there.
- The words come from the room's own character (`timer.finished`, with the timer's name, length and
  room), and are spoken in that satellite's own voice.
- An announcement ends whatever the satellite is doing in Home Assistant. If the satellite is
  listening or answering, Seneschal waits until it is idle, for up to 15 seconds, then announces
  anyway.
- Cancelling the timer, by voice or anywhere else in Home Assistant, cancels the ringing. Pausing or
  adding time needs nothing: only finishing counts.

### What it keeps

The rooms to ring, by timer ID, in memory until the timer ends. If Seneschal restarts first, the
timer rings only on its own satellite. Home Assistant forgets its timers when it restarts, and the
rooms go with them.

### What it adds

| Part                | Addition                                                                                                               |
| ------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| Home Assistant      | Action `assist_satellite.announce`, and commands `timer_list/item/subscribe` and `timer_list/item/list`. No admin user |
| `timers.start`      | An optional `ring` argument: a room, or everywhere                                                                     |
| Outcomes            | `timer.started_ringing` (duration, name, room, ringing rooms); `timer.finished` (duration, name, room)                 |
| Module API          | A subscription that a module can hold through its host, and a way to have an outcome worded for a room's character     |
| Response packs      | Lines for both outcomes, with the core's default lines as the fallback                                                 |
| Health and fallback | A room that cannot announce is named in the reply when the timer starts; a failed announcement is logged               |

### Limits

- The other rooms announce once. Home Assistant does not say when a ringing timer is dismissed, so
  repeating it could go on after someone has dealt with it.
- Rooms can be asked for only when the timer starts, not added later.
- Whether each kind of satellite can announce, and how loudly, needs checking on real devices.

### Done when

- [ ] A timer started with a room to ring is announced there once when it finishes, against a Home
      Assistant container with two simulated satellites.
- [ ] Cancelling it, or a restart of Seneschal, announces nothing.
- [ ] A reconnection to Home Assistant while the timer runs does not lose the announcement.
- [ ] A satellite that is listening is not interrupted within the wait.
- [ ] Heard on a real satellite.

## Future work

- Timers from the HA app once Home Assistant's mobile app timer lists are released.

## Definition of done

- [ ] Against a Home Assistant container with a simulated Wyoming satellite: delegated start,
      cancel, pause and status act on that satellite's timer list.
- [x] Starting in a named room creates the timer on that room's chosen list (spike S11).
- [x] A request with no device asks for a room and completes from the follow-up.
- [x] Seneschal stores no timer data.
