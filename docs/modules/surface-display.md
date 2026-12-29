# Display Surface Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Gives display clients the assistant's presence: the answering character, its state and its
files, what was heard and said, how long its satellite is to listen for more, and from vx a
performance for each reply (design 6.5, 10.2, 11,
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

- A display shows the character that answers on its satellite, or on one in its room: its portrait
  with the assistant's state, speaking while the satellite plays the reply. Where the character has
  [expressions](../adr/ADR-031-mood-and-state-portraits.md), the display shows those instead: the character is
  seen listening and thinking, and it smiles while it says something funny. From vx, clients that
  render one show an avatar with lip sync, expressions and gestures.
- It shows what was heard as soon as it is known, so that people see at once that they were heard, and
  what was misheard. The reply follows as text, before it is spoken.
- Media on a client with the `media` capability can duck while the assistant listens or speaks.

## Configuration

Optional:

- `speaking_offset_ms`: per client, the delay from the satellite's `responding` state to
  `speaking` (and, from vx, to the start of each timeline); default 0, to be set from spike S5.
- `captions_off`: the clients not sent what was heard and said. None by default.

## Integration

Over the Surface API, to clients that declared `avatar` or `captions` (and the state alone to clients
that declared `media`, so that they can duck):

- **Where.** A client follows its own satellite, and those in its room that no other display has. The room
  is the one the administrator gave it, or its satellite's. A display that has just gone keeps its
  satellite for as long as the core remembers its commands, so that a reconnect moves nothing. A request
  from any other device, such as a phone, is shown nowhere.

- **Character** (`assistant.character`) when a character answers where the client is: its
  ID, name, accent colour and the path of its portrait, fetched over HTTPS with the client's
  token; the path changes with the portrait. It is sent as the request arrives, so that the character seen
  thinking is the one that was asked, and with the answer. It is sent before an announcement in a character's
  words, too, again when that character's name, accent or
  pictures change, and to a client that connects or is moved, from the
  core's memory of who last spoke on each satellite. In a room with several satellites it is the character of
  the one that is busy, the last to change if more than one is, and otherwise the last to have spoken in the
  room. When the character is deleted, or nobody has answered
  yet where the client is now, it is sent `assistant.no_character`, and shows none until the next
  answer. The VRM file and its maps come with performances
  (vx).
- **Expressions**, to clients that declared `avatar`: `portraits` in `assistant.character` holds the path of each of
  the character's other pictures, by the name of its state or mood. `mood` in `assistant.state` names the picture
  for what is being said, and is null when there is none and in every other state. It belongs to that reply or
  announcement alone. Home Assistant's own announcements have none, and nor does a reply said again on request.
- **Assistant state** from the satellite entity's state (`idle`, `listening`, `processing`,
  `responding`) and the core's own processing, as `idle`, `listening`, `thinking`, `speaking`.
  `speaking` starts at `responding` plus the client's offset; any other state before the offset
  ends cancels it. A request reaching the core is `thinking` at once. A client that connects is
  sent the state there. With several satellites busy in a room, it is that of the last to change. A
  request answered while Home Assistant says that the satellite is idle leaves it `idle`. The core
  follows every satellite with one `subscribe_entities`
  subscription for the `assist_satellite` domain, which a non-admin user may make.
- **Words**, to clients that declared `captions`: `assistant.heard` with a request's text as it arrives,
  and `assistant.reply` with the reply's plain text once it is worded, whether the satellite then listens,
  and the same `turn`. Each request heard gets a reply; one that failed gets an empty one.
- **How long to listen for more**, to a client that declared `ends_listening`, when its own satellite is
  about to listen in case there is more ([ADR-033](../adr/ADR-033-listening-for-more.md)): `assistant.wait`
  with the seconds to give a person to begin to speak, sent with the reply. The client ends the wait. Not with a
  question, and to no other display in the room.
- **Performance (vx)** per reply, built from the reply's cues and the speech cache's timings, with
  a URL for the speech so that a client may play it itself.

## Privacy

Clients that show text receive a request's words and the reply's, unless the administrator switched
that off for the client. They receive only what was said aloud where they are, never what was typed, and
no audio. The core keeps and logs none of it. A mood comes only from the cues in the character's own lines, and
is forgotten once it has been spoken. Presence never says who is speaking; a voice command may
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

- [x] The character and its state reach only the client with the satellite that answered, or, when it
      has none, those in its room.
- [x] What was heard and said reaches the same clients, if they show it and the administrator has not
      switched it off; nothing typed does, and a request that fails leaves nothing shown.
- [x] `speaking` follows `responding` plus the client's offset; tested.
- [x] Only the satellite's own display is told how long to listen for more, and not with a question.
- [ ] State changes reach the client within 100 ms of Home Assistant's. (Sent as each event
      arrives, with no polling; not measured against real hardware.)
- [x] Clients with only `media` receive the state, and nothing else.
- [x] With several satellites in a room, a client shows the last to change, and then the one still busy.
- [x] The portrait and the expressions are served to paired clients with their token; tested through the
      reference client.
- [x] The character that was asked is shown thinking, and a reply or an announcement in its own mood, for as long as
      that is spoken and no longer; tested.
