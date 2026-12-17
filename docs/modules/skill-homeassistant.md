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

| Field             | Value                                                                                                                                                    |
| ----------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `skill.homeassistant`                                                                                                                                    |
| Kinds             | `skill`                                                                                                                                                  |
| Module API        | 0 (internal)                                                                                                                                             |
| Isolation         | `in_process`                                                                                                                                             |
| Resources         | Negligible                                                                                                                                               |
| Tools             | `ha.delegate` (text, used by the router), `ha.call_service` (domain, action, target, data), `ha.state` (entity), `ha.announce` (room or satellite, text) |
| Outcomes          | `ha.done`, `ha.query_answer`, `ha.no_match`, `ha.error.<code>`, `ha.denied`, `ha.unavailable`; each carries HA's own speech as `ha_speech`               |
| Network           | `{ "setting": "url" }`, the Home Assistant instance                                                                                                      |
| Home Assistant    | `conversation/process`; actions in its declared domains; `assist_satellite.announce`; state reads                                                        |
| Secrets           | `ha_token`                                                                                                                                               |
| Locales           | Any Home Assistant supports                                                                                                                              |
| Runtime libraries | None beyond the core's (`aiohttp`)                                                                                                                       |

## User experience

- "Turn on the kitchen lights", "is the back door open?" and anything else Home Assistant's own
  agent understands work, answered in the character's words.
- The administrator sees the allowlist and the deny list on the module's page, with the default
  deny list marked.

## Configuration

Required:

- `url`: Home Assistant's address.
- `ha_token` (secret): the non-admin user's long-lived access token.

Optional:

- `delegate`: hand unmatched requests to Home Assistant; default on.
- `allowlist`: domains or entities direct tools may act on; default empty (direct tools off
  until set).
- `deny_list`: domains and device classes direct tools may never act on; default `lock`,
  `alarm_control_panel`, `cover` (garage door and gate), `valve`. A starting point the
  administrator can change either way.

## Integration

[Home Assistant WebSocket API](https://developers.home-assistant.io/docs/api/websocket).

- **Delegation** sends `conversation/process` with `agent_id: conversation.home_assistant`, the
  text, the language, the request's `device_id` and `satellite_id`, and a conversation ID of
  Seneschal's own (not a ULID, which HA would replace), kept per character endpoint and pipeline
  conversation ID for as long as HA keeps that conversation. Home Assistant lets only the user
  who started a conversation continue it, so the pipeline's own conversation ID is not reused.
  Keeping the ID lets HA resolve "it" and "that" to earlier requests' devices; HA's own agent
  never asks for a follow-up (spike S2). The response becomes an outcome:
  `action_done` → `ha.done` with the targets; `query_answer` → `ha.query_answer`; `error` →
  `ha.error.<code>` (for example `no_intent_match` → `ha.no_match`). HA's speech is always kept as
  `ha_speech`, so a pack can reword it or say it as it is.
- **Direct tools** check the action's domain against the manifest, the allowlist and the deny
  list before calling it, and return `ha.denied` otherwise.

## Privacy

Request text and the device go to Home Assistant, on the LAN. Nothing is stored beyond traces.

## Health and fallback

| Health     | Examples                                    | Behaviour and fallback                                         |
| ---------- | ------------------------------------------- | -------------------------------------------------------------- |
| `degraded` | Reconnecting to Home Assistant              | Requests wait briefly, then get `ha.unavailable`               |
| `down`     | Token refused; Home Assistant unreachable   | `ha.unavailable`; the character says the house isn't answering |

## Future work

- Typed facts from HA's response data for common intents, so packs need less of `ha_speech`.

## Definition of done

- [ ] Delegated requests carry the device and satellite, and HA's area awareness applies (tested
      against a Home Assistant container).
- [ ] Each HA response type maps to its outcome, with `ha_speech` kept.
- [ ] A later request that refers back ("turn it off") completes under Seneschal's own
      conversation ID, and a ULID is never used as that ID (spike S2).
- [ ] Direct tools refuse domains outside the manifest, the allowlist, or inside the deny list.
- [ ] The token never appears in logs or traces.
