# ADR-008: Timers live in Home Assistant

## Status

Accepted

Date: 2026-12-13; accepted 2026-12-16; point 5 amended on 2026-12-28: a satellite that keeps its own
timers is given none back; point 2 amended on 2026-12-31: a
running timer is changed by its ID

## Context

Timers must be set, checked and controlled by voice from any room, including another room's;
every satellite and display should see every timer; display hubs such as Skyhold must lose none
of their timer features (touch control, alarms, recipe-step offers) and must keep working while
disconnected; and the design should be as simple as possible, off-loading to Home Assistant
where it can. Custom satellites, if any are made, should behave the same way.

Home Assistant 2026.12 added **timer lists** (`timer_list` entities): one entity holds many timers,
each with an ID, an optional name, its created and total durations, its finish time or paused
time left, and its status (active, paused, finished, cancelled). Checked against HA's source in
December 2026, and observed on a 2027.1 development build with simulated Wyoming satellites and
on 2026.12.2 with Linux Voice Assistant (spike S11; [the HA
document](../integrations/home-assistant.md#timers) gives the versions):

- ESPHome-protocol satellites (Voice PE, other ESPHome devices, Linux Voice Assistant) have a
  timer list from 2026.12; satellites that connect over the Wyoming protocol have one from 2027.1.
  HA owns those timers, in memory, so they survive a satellite disconnect but not an HA restart.
  Mobile app and VoIP timer lists are in progress.
- HA's voice timer intents use the asking device's list, and find timers across every list (and
  HA's older timer handlers) by name, area and starting duration, preferring the asking device,
  then its area, then its floor. Status needs read permission on a list; changes need control
  permission.
- Timer lists offer actions (`create_timer`, `pause_timer`, `unpause_timer`, `cancel_timer`,
  `finish_timer`, `add_time`, `subtract_time`, `remove_timer`, `get_timers`), triggers, a
  WebSocket subscription (`timer_list/item/subscribe`) that needs only read permission, and a
  dashboard card.
- The satellite configuration command (`assist_satellite/get_configuration`, no admin needed)
  gives each satellite's timer list entity.

## Decision

1. **Timers live in Home Assistant's timer lists.** Seneschal stores no timers, publishes none
   to MQTT and runs no timer service.
2. **Voice requests are delegated** to HA's built-in agent with the satellite's device and
   satellite IDs, so starting, cancelling, pausing, resuming, changing and asking about timers
   behave exactly as HA's own (design 9.1). A timer on a list is
   cancelled, paused, resumed and given more or less time by its ID instead, with the list's own
   actions, so that this can be done to any timer, also to one that no sentence tells from another.
   That takes the same permission of the character as a request that is delegated (amended
   2026-12-31).
3. **`core.skill.timers` adds only what HA's intents do not do:** starting a timer in a named room
   (on the timer list of a satellite in that area, confirmed in the reply), and asking for a room
   when the request has no device. HA's status intent already answers for every timer in the
   house.
4. **Ringing** is the satellite's whose list holds the timer. Ringing in other rooms as well (v2)
   is Seneschal watching for finished timers and announcing in those rooms; the rooms to ring,
   by timer ID until the timer ends, are the only timer data Seneschal keeps.
5. **Clients use Home Assistant directly.** Display clients and satellites read and control timer
   lists through HA, so every satellite and display sees every timer. A client that keeps an
   offline copy (a display hub, a custom satellite) follows these rules for its own satellite's
   list:
   - running timers keep counting and ringing, and can be dismissed locally, while HA is
     unreachable;
   - a timer started while disconnected runs locally and is created in HA with its remaining
     time on reconnection, and local changes and dismissals are sent then;
   - after an HA restart, it creates its running timers again, unless its satellite keeps its own, as
     Linux Voice Assistant does: that one still rings them, and one put back would be a second timer
     to it, so that cancelling it would leave the first to ring (amended 2026-12-28);
   - on reconnecting, it reads its list from HA, because HA does not send a reconnecting
     satellite its running timers again, nor timers created while it was away (spike S11);
   - it keeps a copy only of its own satellite's list, so that no timer is restored twice.
6. **Offers.** A display client may offer a timer (a recipe step); accepting it by voice asks the
   client to start it on its own list ([ADR-009](ADR-009-display-clients-and-surface-api.md)).

## Consequences

### Benefits

- Far less to build: no timer store, contract, conformance suite, MQTT topics or provider
  choice.
- One set of timers that HA's dashboards, automations, satellites and every display share, with
  HA's own voice behaviour.
- A Voice PE's LED ring shows the timers it holds, which Seneschal-owned timers could not do.
- A display hub keeps its timer features and works offline by keeping a copy of its own list.

### Costs

- Requires Home Assistant 2027.1 or later, so that every kind of satellite has a timer list,
  including the simulated Wyoming satellite the end-to-end tests use.
- Timers on satellites whose list nobody keeps a copy of are lost when HA restarts or the
  satellite's integration entry reloads (an open question in the design). Linux Voice Assistant
  still rings its own, but they can no longer be asked about or changed by voice. (Amended
  2026-12-28.)
- A room with no timer-capable satellite cannot hold timers; requests from the phone ask for a
  room until HA's mobile app timer lists are released.
- Delegated timer replies start from HA's wording; the character rewords them from HA's response
  as well as it can.
- Display hubs need work on their side to use HA's timer lists.

## Alternatives Considered

### Seneschal's own timer service, with local and hosted providers on display hubs

The earlier design. Persistent and usable in any room, but a contract, a conformance suite, MQTT
topics and two providers to keep in parity, and timers that HA's own satellites and dashboards
could not show.

### Seneschal timers published into HA as entities

Persistent, but showing them as timer lists needs a custom integration, and HA's satellites
would still ring only their own.

### HA timer helpers (`timer.*`)

They survive restarts, but each holds one timer, creating them needs an HA administrator, and
HA's voice timers do not use them.
