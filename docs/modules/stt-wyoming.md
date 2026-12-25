# Wyoming Speech-to-Text Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Turns each character endpoint's speech-to-text requests into transcripts by forwarding the audio
to an upstream Wyoming server the administrator runs, and copies the same audio to speaker ID on
the way (design 7.1, 7.3). It loads no model, so it runs inside the core.

## Status

Approved

## Manifest summary

| Field             | Value                                                                               |
| ----------------- | ----------------------------------------------------------------------------------- |
| ID                | `stt.wyoming`                                                                       |
| Kinds             | `stt`                                                                               |
| Module API        | 0 (internal)                                                                        |
| Isolation         | `in_process`                                                                        |
| Resources         | Memory for one utterance's audio per request (at most 30 s, about 1 MB)             |
| Tools             | None                                                                                |
| Outcomes          | None                                                                                |
| Network           | `{ "setting": "servers[].uri" }`, on the LAN                                        |
| Home Assistant    | None                                                                                |
| Secrets           | None                                                                                |
| Locales           | Those the upstream servers report in their Wyoming `info`                           |
| Runtime libraries | `wyoming`                                                                           |

## User experience

- Household members notice nothing beyond being understood.
- The administrator lists upstream servers on the **Speech** page, in order of preference.
  Servers announced on the LAN are offered; others are entered by hand. Each shows its languages,
  models and health, and **Test** has it transcribe a sentence spoken by a character's own voice,
  so no recording is shipped and both directions are tried.
- Closed-vocabulary servers such as Speech-to-Phrase are not supported (design 7.1). When a
  server identifies itself as one, the page says that Seneschal's own sentences will not be
  heard.

## Configuration

Required:

- `servers`: the upstream servers in order, each a `tcp://host:port` URI.

Optional:

- `language`: a language to request instead of the one Home Assistant sends (default: HA's).
- `connect_timeout_ms`: default 1000.
- `transcribe_timeout_ms`: time from the end of audio to the transcript; default 8000.

## Integration

[Wyoming](https://github.com/OHF-Voice/wyoming) speech-to-text, as Home Assistant's Wyoming
integration speaks it to the character endpoint:

1. HA sends `transcribe` (language), `audio-start`, `audio-chunk`s (16 kHz, 16-bit mono) and
   `audio-stop`.
2. The module opens a connection to the first healthy server and passes the same events on, while
   handing every chunk to the core's identity service for speaker ID and keeping the utterance in
   memory.
3. If the server fails before a transcript, the buffered utterance is replayed to the next server.
4. The `transcript` goes to the utterance ledger and back to Home Assistant without waiting for
   speaker ID.

Upstream servers: [wyoming-faster-whisper](https://github.com/OHF-Voice/wyoming-faster-whisper),
or any other free-speech Wyoming server, such as Home Assistant's own Whisper app. Settings
only the server has (model, beam size, initial prompt) are set there. Streaming transcripts are
not used in v1.

## Privacy

Request audio is forwarded to the administrator's upstream server and to the speaker ID service,
and held in memory only for the request. Transcripts go to the utterance ledger (30 seconds) and
to request traces, redacted unless debug capture is on. Nothing is written to disk, except by debug capture, which
keeps both encrypted for a set time (design 13).

## Health and fallback

| Health     | Examples                                                     | Behaviour and fallback                                                                    |
| ---------- | ------------------------------------------------------------ | ----------------------------------------------------------------------------------------- |
| `degraded` | A server down, slow or reporting an error; using a later one | Requests go to the next server in order; the panel shows which                            |
| `down`     | No server reachable                                          | The endpoint returns a Wyoming error; Home Assistant reports that it could not understand |

## Future work

- Streaming transcripts, to start matching before the end of speech.
- A choice of upstream per character or per language.

## Definition of done

- [x] Forwarding, ordering, fallback with replay, and timeouts are tested against fake Wyoming
      servers.
- [x] The audio copied to speaker ID is identical to the audio forwarded.
- [ ] The utterance buffer is bounded and released after each request; nothing is written to disk.
- [ ] Health reflects each server and is shown in the panel.
- [ ] An end-to-end test runs a Home Assistant pipeline from audio through a character endpoint to
      a faster-whisper container with a small model.
