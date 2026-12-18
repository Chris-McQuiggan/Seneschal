# Timers Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Adds to Home Assistant's own voice timers what they do not do, so that timers stay in Home
Assistant's timer lists and Seneschal stores none (design 10.1,
[ADR-008](../adr/ADR-008-timers-in-home-assistant.md)).

## Status

Approved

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

## Future work

- Ringing finished timers in other rooms too (v2): watch timer lists for finished timers and
  announce in the rooms asked for, keeping only those rooms by timer ID until the timer ends.
- Timers from the HA app once Home Assistant's mobile app timer lists are released.

## Definition of done

- [ ] Against a Home Assistant container with a simulated Wyoming satellite: delegated start,
      cancel, pause and status act on that satellite's timer list.
- [x] Starting in a named room creates the timer on that room's chosen list (spike S11).
- [x] A request with no device asks for a room and completes from the follow-up.
- [x] Seneschal stores no timer data.
