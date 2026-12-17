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

| Field             | Value                                                                       |
| ----------------- | --------------------------------------------------------------------------- |
| ID                | `surface.display`                                                           |
| Kinds             | `surface`                                                                   |
| Module API        | 0 (internal)                                                                |
| Isolation         | `in_process`                                                                |
| Resources         | Negligible                                                                  |
| Tools             | None                                                                        |
| Outcomes          | None                                                                        |
| Network           | None (clients connect to the core)                                          |
| Home Assistant    | State changes of `assist_satellite` entities                                |
| Secrets           | None                                                                        |
| Locales           | Any                                                                         |
| Runtime libraries | None beyond the core's                                                      |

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

- **Character** when a character answers on the client's satellite: name, accent colour, and
  HTTPS URLs (with the client's token) for its portrait, VRM file and maps.
- **Assistant state** from the satellite entity's state (`idle`, `listening`, `processing`,
  `responding`) and the core's own processing, as `idle`, `listening`, `thinking`, `speaking`.
  `speaking` starts at `responding` plus the client's offset.
- **Performance (vx)** per reply, built from the reply's cues and the speech cache's timings, with
  a URL for the speech so that a client may play it itself.

## Privacy

Clients receive reply text and the character's files; never the request's text, audio or person.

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

- [ ] The character and its state reach only the client paired with the satellite that answered.
- [ ] `speaking` follows `responding` plus the client's offset; tested.
- [ ] State changes reach the client within 100 ms of Home Assistant's.
- [ ] Clients with only `media` receive the state, and nothing else.
