# Home Assistant Satellite Surface Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Delivers replies to Home Assistant: the plain text the conversation agent returns and whether to
keep listening. The speech comes from the character endpoint's text-to-speech
([`core.tts.wyoming`](tts-wyoming.md)) when Home Assistant asks for it (design 6.4, 10.2).

## Status

Approved

## Manifest summary

| Field             | Value                                         |
| ----------------- | --------------------------------------------- |
| ID                | `surface.ha_satellite`                        |
| Kinds             | `surface`                                     |
| Module API        | 0 (internal)                                  |
| Isolation         | `in_process`                                  |
| Resources         | Negligible                                    |
| Tools             | None                                          |
| Outcomes          | None                                          |
| Network           | None of its own (the character endpoints)     |
| Home Assistant    | None (answers Home Assistant's Wyoming calls) |
| Secrets           | None                                          |
| Locales           | Any                                           |
| Runtime libraries | None beyond the core's                        |

## User experience

Every satellite and HA's text chat get the character's reply as clean text, spoken in the
character's voice on satellites. The satellite keeps listening when the character asked a question,
and where it is to listen for more ([design 6.5](../seneschal.md#65-asking-back)).

## Configuration

None of its own. Whether a satellite listens for more is set on the **Rooms and satellites** page.

## Integration

- Renders the reply object to plain text with every cue removed, and returns it in the Wyoming
  `handled` event with `continue_conversation` when the reply asks something, or the satellite is to
  listen for more.
- A reply with no text makes Home Assistant skip the speech and leaves the satellite idle: what it heard
  while listening for more was not for the character.
- A reply whose outcomes are all not speakable (something shown on a display) still returns a
  short spoken acknowledgement from the responder, so the satellite does not fall silent.

## Privacy

None beyond the reply text.

## Health and fallback

| Health     | Examples                    | Behaviour and fallback                                                  |
| ---------- | --------------------------- | ----------------------------------------------------------------------- |
| `degraded` | None expected               | —                                                                       |
| `down`     | Not expected (core-bundled) | —                                                                       |

## Future work

- Audio output for Home Assistant's audio agents, through the optional custom Home Assistant
  integration (v2).

## Definition of done

- [x] No cue ever reaches Home Assistant, tested over every cue form.
- [x] `continue_conversation` is set exactly when the reply asks, or the satellite is to listen for more.
- [x] A satellite listens for more by itself only where its own display can end that and nothing plays
      there, and never after a conversation is over; tested with a simulated satellite.
- [x] What nobody understands then is answered with nothing; a request after the wake word is always
      answered.
- [x] A reply whose outcomes are all not speakable still gives a short spoken acknowledgement.
