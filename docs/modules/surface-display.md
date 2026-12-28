# Display Surface Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Gives display clients the assistant's presence: the answering character, its state and its
files, and from vx a performance for each reply to their satellite (design 10.2, 11,
[ADR-010](../adr/ADR-010-avatar-vrm-and-performances.md)).

## Status

Approved

## Manifest summary

| Field             | Value                                                                        |
| ----------------- | ---------------------------------------------------------------------------- |
| ID                | `core.surface.display`                                                       |
| Kinds             | `surface`                                                                    |
| Module API        | 0 (internal)                                                                 |
| Isolation         | `in_process`                                                                 |
| Resources         | Negligible                                                                   |
| Tools             | None                                                                         |
| Outcomes          | None                                                                         |
| Network           | None (clients connect to the core)                                           |
| Home Assistant    | `assist_satellite` states, followed by the core (`Places.follow_satellites`) |
| Secrets           | None                                                                         |
| Locales           | Any                                                                          |
| Runtime libraries | None beyond the core's                                                       |

## User experience

- A display paired with a satellite shows the character answering: its portrait with the
  assistant's state, speaking while the satellite plays the reply. From vx, clients that render
  one show an avatar with lip sync, expressions and gestures.
- Media on a client with the `media` capability can duck while the assistant listens or speaks.

## Configuration

Optional:

- `speaking_offset_ms`: per client, the delay from the satellite's `responding` state to
  `speaking` (and, from vx, to the start of each timeline); default 0, to be set from spike S5.

## Integration

Over the Surface API, to clients that declared `avatar` (and the state alone to clients that
declared `media`, so that they can duck):

- **Character** (`assistant.character`) when a character answers on the client's satellite: its
  ID, name, accent colour and the path of its portrait, fetched over HTTPS with the client's
  token; the path changes with the portrait. It is sent again when that character's name, accent or
  portrait changes, and to a client that connects or is moved to another satellite, from the
  core's memory of who last answered on each. When the character is deleted, or nobody has answered
  yet where the client is now, it is sent `assistant.no_character`, and shows none until the next
  answer. The VRM file and its maps come with performances
  (vx).
- **Assistant state** from the satellite entity's state (`idle`, `listening`, `processing`,
  `responding`) and the core's own processing, as `idle`, `listening`, `thinking`, `speaking`.
  `speaking` starts at `responding` plus the client's offset; any other state before the offset
  ends cancels it. A request reaching the core is `thinking` at once. A client that connects is
  sent its satellite's state. The core follows every satellite with one `subscribe_entities`
  subscription for the `assist_satellite` domain, which a non-admin user may make.
- **Performance (vx)** per reply, built from the reply's cues and the speech cache's timings, with
  a URL for the speech so that a client may play it itself.

## Privacy

Clients receive reply text and the character's files; never the request's text or audio. Presence
never says who is speaking; a voice command may
([the display skill](skill-display.md#integration)).

## Health and fallback

| Health     | Examples                                    | Behaviour and fallback                                      |
| ---------- | ------------------------------------------- | ----------------------------------------------------------- |
| `degraded` | Satellite state changes late or missing     | The state follows the core's own processing only            |
| `down`     | Not expected (core-bundled)                 | Clients get no presence; replies are unaffected             |

## Future work

- Performances (vx): timelines built from the speech cache's timings, tested against the audio
  with a deterministic voice; estimated visemes when a reply has no timings.
- Validating cues against a client's declared avatar capabilities (vx).

## Definition of done

- [x] The character and its state reach only the client paired with the satellite that answered.
- [x] `speaking` follows `responding` plus the client's offset; tested.
- [ ] State changes reach the client within 100 ms of Home Assistant's. (Sent as each event
      arrives, with no polling; not measured against real hardware.)
- [x] Clients with only `media` receive the state, and nothing else.
- [x] The portrait is served to paired clients with their token; tested through the reference
      client.
