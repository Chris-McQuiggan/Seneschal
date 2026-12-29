# Home Assistant Skill Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Lets characters control and ask about the home: by handing unmatched requests to Home
Assistant's own agent and rewording its answer, and by a few direct tools other skills need
(design 9.1, [the HA document](../integrations/home-assistant.md)).

## Status

Approved

## Manifest summary

| Field             | Value                                                                                                                                                                                                                                |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| ID                | `core.skill.homeassistant`                                                                                                                                                                                                           |
| Kinds             | `skill`                                                                                                                                                                                                                              |
| Module API        | 0 (internal)                                                                                                                                                                                                                         |
| Isolation         | `in_process`                                                                                                                                                                                                                         |
| Resources         | Negligible                                                                                                                                                                                                                           |
| Tools             | `core.ha.delegate` (text, used by the router), `core.ha.call_service` (domain, action, target, data), `core.ha.state` (entity), `core.ha.announce` (room or satellite, text)                                                         |
| Outcomes          | `core.ha.done`, `core.ha.done.<action>`, `core.ha.query_answer`, `core.ha.query_answer.<question>`, `core.ha.no_match`, `core.ha.error.<code>`, `core.ha.denied`, `core.ha.unavailable`; each carries HA's own speech as `ha_speech` |
| Network           | `{ "setting": "url" }`, the Home Assistant instance                                                                                                                                                                                  |
| Home Assistant    | `conversation/process`; `conversation/agent/homeassistant/debug`; actions in its declared domains; `assist_satellite.announce`; state reads                                                                                          |
| Secrets           | `ha_token`                                                                                                                                                                                                                           |
| Locales           | Any Home Assistant supports                                                                                                                                                                                                          |
| Runtime libraries | None beyond the core's (`aiohttp`)                                                                                                                                                                                                   |

## User experience

- "Turn on the kitchen lights", "is the back door open?" and anything else Home Assistant's own
  agent understands work, answered in the character's words.
- The administrator edits what direct tools may control in the module's settings on the
  **Modules** page, with a warning while the list allows a domain denied by default.

## Configuration

Required:

- `url`: Home Assistant's address.
- `ha_token` (secret): the non-admin user's long-lived access token.

Optional:

- `delegate`: hand unmatched requests to Home Assistant; default on.
- `control`: what direct tools may control, as patterns in any order. `light.*` is every light,
  `light.kitchen` is one, and `*` is everything; `!` in front denies, and always wins. What no
  pattern allows is denied, so an empty list denies everything. Default `*`, `!lock.*`,
  `!alarm_control_panel.*`, `!cover.*`, `!valve.*`, `!script.*`: a starting point the administrator can change
  either way. It does not limit delegated requests, which follow Home Assistant's list of exposed
  entities.

## Integration

[Home Assistant WebSocket API](https://developers.home-assistant.io/docs/api/websocket).

- **Delegation** sends `conversation/process` with `agent_id: conversation.home_assistant`, the
  text, the language, the request's `device_id` and `satellite_id`, and a conversation ID of
  Seneschal's own (not a ULID, which HA would replace), kept per character endpoint and pipeline
  conversation ID for as long as HA keeps that conversation. Home Assistant lets only the user
  who started a conversation continue it, so the pipeline's own conversation ID is not reused.
  Keeping the ID lets HA resolve "it" and "that" to earlier requests' devices; HA's own agent
  never asks for a follow-up (spike S2). The response becomes an outcome:
  `action_done` → `core.ha.done` with the targets; `query_answer` → `core.ha.query_answer`; `error` →
  `core.ha.error.<code>` (for example `no_intent_match` → `core.ha.no_match`). HA's speech is always kept as
  `ha_speech`, so a pack can reword it or say it as it is.
- **In its own words.** A request that another skill understood but passed on is put in a sentence that
  Home Assistant has, for the few that need it (`Rewording`). As they were said, it would not know "carry
  on", would take "volume five" for 5 percent, and would skip a track for "next step", because where
  none of its sentences fits it tries a looser matcher. `words.json` lists, for each language and tool,
  the sentences to try in turn, each for a call with just the arguments it names. One that Home Assistant
  has no word for is named without being said, as in `resume{kind:.0}`. For a tool listed with
  none, such as a recipe's next step, Home Assistant is not asked; a tool that is not listed keeps what was
  said. "Turn it off" is asked as it was said first, since it may be for the light that was just turned on.
  Home Assistant can mute only the room it is asked in: another room's volume is set to 0 percent instead,
  and to 30 to unmute it.
  A sentence that an administrator wrote in Home Assistant, or gave an automation, is sent as it was
  said instead.
- **What was understood** ([ADR-026](../adr/ADR-026-wording-home-assistant-results.md)):
  `conversation/agent/homeassistant/debug` is asked about the same text. It runs nothing. A
  satellite's request is sent at the same time; a typed one just after, because Home Assistant can
  mix up the two. When the action was done and is certain, the outcome is `core.ha.done.<action>`, with
  what was said as facts: `name`, `room`, `floor`, `domain`, and values such as `brightness`,
  `item` or `media`. The Responses page lists every action and its facts. The reply waits up to
  0.3 s longer than the request for it, and otherwise is `core.ha.done`. What Home Assistant did
  without naming it is `core.ha.done.other`, with its sentence as `result`. A question's outcome is
  `core.ha.query_answer.<question>` in the same way, with HA's sentence as `answer` for a line to go
  round ("{answer}. I checked on my last round."), and `core.ha.query_answer.other` when it is not
  named. When HA does not know a device, room or floor, `core.ha.error.no_valid_targets` has it as
  `unknown`.
- **Music** needs nothing of its own. "Play ... in the kitchen" is Home Assistant's
  `HassMediaSearchAndPlay`, which works with any player that can search, Music Assistant's included;
  `media` is the title it found. Pausing, skipping and the volume work the same way.
  [`core.skill.music_assistant`](skill-music-assistant.md) adds what those commands do not cover, and
  answers "play" itself in rooms where they could not choose a player.
- **What people ask last.** After music, its volume and "never mind" the outcome `ends`, so the satellite does
  not listen for more (design 6.5).
- **A slow answer**, such as a search of a music service, gives `core.ha.error.timeout` after 10 seconds.
  Home Assistant carries on, so the lines say that it may still happen.
- **Direct tools** check `control` before calling an action, and return `core.ha.denied` when it allows
  nothing asked for. An entity named on its own must be allowed. A room, floor, label, device or
  `group.*` entity is resolved to its entities with `extract_from_target`; those denied are left
  out, and the action names the rest. An action with no target, such as `notify.send`, is matched
  by its own name, as is one that works on another integration's entities.
- Two things `control` cannot see into: an entity that combines others, such as a light group made
  as one `light.*` entity, controls all its members; and a script or scene does all it was written
  to do. Deny those entities themselves; scripts are denied by default.

## Privacy

Request text and the device go to Home Assistant, on the LAN. Nothing is stored beyond traces.

## Health and fallback

| Health     | Examples                                  | Behaviour and fallback                                              |
| ---------- | ----------------------------------------- | ------------------------------------------------------------------- |
| `degraded` | Reconnecting to Home Assistant            | Requests wait briefly, then get `core.ha.unavailable`               |
| `down`     | Token refused; Home Assistant unreachable | `core.ha.unavailable`; the character says the house isn't answering |

## Future work

- Resolving "turn it off" to the action and device, for a reply in the character's words.

## Definition of done

- [ ] Delegated requests carry the device and satellite, and HA's area awareness applies (tested
      against a Home Assistant container).
- [ ] Each HA response type maps to its outcome, with `ha_speech` kept.
- [ ] A built-in command that was done gives its own action's outcome; anything uncertain keeps
      HA's sentence.
- [ ] A later request that refers back ("turn it off") completes under Seneschal's own
      conversation ID, and a ULID is never used as that ID (spike S2).
- [x] What is playing and how loud reaches a speaker however it was said, unless an administrator's own
      sentence in Home Assistant takes it (tested against a Home Assistant container). Each sentence in
      `words.json` is one that Home Assistant has.
- [x] Direct tools control only what `control` allows, and what is denied is left out of a room,
      floor, label, device or `group.*` entity.
- [x] The token never appears in logs or traces.
