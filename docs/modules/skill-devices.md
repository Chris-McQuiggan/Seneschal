# Devices Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Changes lights, heating and fans by how they are now ("dim the lights", "a bit warmer"), knows what "it" is just
after one was spoken of ("turn it off again"), and turns off what is on in a room. Home Assistant's own agent sets
a value that is named, such as 50 percent, but understands none of these.

## Status

Approved

## Manifest summary

| Field             | Value                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| ----------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `core.skill.devices`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| Kinds             | `skill`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| Module API        | 0 (internal)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| Isolation         | `in_process`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| Resources         | Negligible                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| Tools             | `core.devices.adjust` (what, which way, how much, room or name), `core.devices.it` (off, on, a value or a colour, for what was just spoken of), `core.devices.all_off` (room, floor or home), `core.devices.undo`                                                                                                                                                                                                                                                                                                                                                                                         |
| Outcomes          | `core.devices.brighter`, `core.devices.dimmer`, `core.devices.warmer`, `core.devices.cooler`, `core.devices.faster`, `core.devices.slower` (what, and the value it has now); `core.devices.limit` (it is at its most or least already); `core.devices.set`, `core.devices.off`, `core.devices.on`; `core.devices.nothing_on`; `core.devices.all_off`, `core.devices.which_all`; `core.devices.undone`; `core.devices.cannot`, `core.devices.cannot.off`, `core.devices.cannot.range`; `core.ask.room`; `core.ha.error.no_valid_targets`, `core.ha.error.several`; `core.ha.denied`, `core.ha.unavailable` |
| Network           | None                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| Home Assistant    | Actions: `light.turn_on`, `light.turn_off`, `climate.set_temperature`, `fan.set_percentage`, `fan.turn_on`, `fan.turn_off`, `media_player.media_pause`, `media_player.turn_off`. Reads states and the entity registry                                                                                                                                                                                                                                                                                                                                                                                     |
| Secrets           | None                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| Locales           | `en`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| Runtime libraries | None beyond the core's                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |

## User experience

| Said                                                                        | What happens                                                                     |
| --------------------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| "Dim the lights", "turn the lights down", "make it darker in here"          | The lights that are on in the room lose 20 points of brightness                  |
| "Brighter", "turn the lights up a bit", "much brighter"                     | They gain 20, or 10 for "a bit" and 40 for "a lot"                               |
| "It's too bright", "it's too dark in here"                                  | Dimmer, and brighter. When it is dark because no light is on, they are turned on |
| "Full brightness", "as low as it goes"                                      | 100 percent, and the least that is still on                                      |
| "Make the lights warmer", "a cooler light"                                  | The colour of the white changes, for lights that can                             |
| "Turn the heating up", "make it warmer in here", "it's too cold"            | The room's heating is set one degree higher, or two for "a lot"                  |
| "Turn the fan down"                                                         | One step of its speed slower                                                     |
| "Turn on the lamp", then "a bit dimmer", "make it red", "turn it off again" | "It" is the lamp, for a minute                                                   |
| "Turn everything off", "turn off everything in the study"                   | The lights and fans of the room are turned off, and what plays there is paused   |
| "Turn off everything in the house"                                          | The character says how much is on and asks first                                 |
| "Undo that", "put it back"                                                  | What was just changed is as it was                                               |

- **Which ones.** Those of the room it was asked in, unless a room, a floor or a name is said. Without a room the
  character asks which.
- **Only what is on is dimmed or brightened.** "Dim the lights" never turns one on, and never quite turns one off.
  Several lights each change by the same amount, so they keep their differences.
- **"It" with nothing to be it** is a question of what is meant only where one kind of thing fits: "make it brighter" is
  for the room's lights. "Turn it off" is left to the display or the speaker, as today.
- **"Warmer" is the heating,** unless lights were named or just spoken of. One thermostat that is all the heating of the
  home is for every room without its own.
- **A complaint is a request only in these words.** "I'm cold" and "it's dark outside" change nothing. Beside a request
  it is only the reason: "it's too dark in here, turn on the lights" turns them on, and no more.
- **"A bit more"** goes on as the last change did.
- **"Everything" is lights, fans and what plays.** Heating, sockets and switches stay as they are, since a
  freezer or a router may be behind one. The character says what it turned off, not that everything is off.
- **What cannot be changed is said:** a light without brightness, heating that is off or that follows a range of
  temperatures.
- Setting a value ("50 percent", "20 degrees") stays with Home Assistant when a device or a room is named.

## Configuration

Optional:

- `brightness_step`: points of brightness for one change; default 20. "A bit" is half of it and "a lot" is twice.
- `temperature_step`: degrees for one change; default 1. It is rounded to what the heating can be set to.
- `all_lights`, `all_fans`, `all_playing`: whether "everything" is lights, fans and what plays; default all three.

## Integration

[Home Assistant's actions](https://www.home-assistant.io/docs/scripts/perform-actions/) for
[lights](https://www.home-assistant.io/integrations/light/), [heating](https://www.home-assistant.io/integrations/climate/)
and [fans](https://www.home-assistant.io/integrations/fan/), through the core's WebSocket connection.

- **Permissions.** Only what the administrator's list for direct tools allows (design 13) and what is exposed to
  Assist. No lock, cover, valve, alarm panel or script is ever moved, whatever that list says.
- **"It"** is what the last reply on that satellite was about (`RequestContext.about`): the entities that Home
  Assistant says it acted on or told of, or those that this module changed (`Outcome.about`). It is kept in memory for
  a minute, and undoing for as long. A socket or something else that this module does not change is turned off or on
  by Home Assistant's own agent, asked by its name. So is what was paused, when that is undone.
- **Exposed** is what the entity registry says. For an entity without an entry there it cannot be read, so such a one
  is used only as "it", after Home Assistant's agent used it.
- **Groups.** A light group is left out where its own lights are there too, or they would change twice.
- **The white of a light** changes by 500 kelvin, half of that for "a bit" and twice for "a lot".
- **Heating** with one target temperature is changed. The new one is kept within what the device says it can be.
- **Order.** Its sentences are tried before Home Assistant's agent. A sentence of the administrator's own in Home
  Assistant comes first.

- **A character** that may not pass requests on to Home Assistant may not use these either.

## Privacy

None. What was last changed in each room is kept in memory for a minute.

## Health and fallback

| Health     | Examples                         | Behaviour and fallback                            |
| ---------- | -------------------------------- | ------------------------------------------------- |
| `degraded` | None expected                    | —                                                 |
| `down`     | Home Assistant cannot be reached | The character says that it cannot reach the house |

Switched off, its requests go to Home Assistant's agent, which does not understand them, as today.

## Future work

- Blinds and curtains by how far they are open. They are denied by default, so it needs a decision of its own.
- "It's too loud", for what plays.

## Definition of done

- [x] Each sentence above does what the table says, in the room it was asked in and in a named one.
- [x] Dimming never turns a light on or off, and brightness, heating and fans stop at their limits.
- [x] "It" is right after Home Assistant's agent acted and after this module did, and is nothing after a minute.
- [x] Nothing denied, not exposed or guarded is changed, not even as part of "everything".
- [x] "Undo that" restores each thing as it was.
- [x] Every character has lines for each outcome.
- [x] Tried with a real Home Assistant.
