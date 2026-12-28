# Piper Text-to-Speech Module

The canonical requirements are in [the design](../seneschal.md); this document adds
module-specific detail. Keep shared contracts (outcomes, tools, the module API) provider-neutral;
put only this module's behaviour here.

## Purpose

Seneschal's own Piper server, for avatar performances (vx): a Wyoming text-to-speech server that
also returns each phoneme's timing, so that the core can synthesise speech at reply time and build
a performance from the audio that plays (design 6.4, 7.2,
[ADR-016](../adr/ADR-016-speech-at-reply-time.md)). In v1, speech comes from any upstream Wyoming
server through [`core.tts.wyoming`](tts-wyoming.md).

## Status

Approved, for vx

## Manifest summary

| Field             | Value                                                                                                   |
| ----------------- | ------------------------------------------------------------------------------------------------------- |
| ID                | `tts.piper`                                                                                             |
| Kinds             | `tts`                                                                                                   |
| Module API        | 0 (internal)                                                                                            |
| Isolation         | A Wyoming server, the `seneschal-piper` package and image, on the core's host or any other              |
| Resources         | About 100 to 150 MB per loaded voice (to be measured in S1)                                             |
| Tools             | None                                                                                                    |
| Outcomes          | None                                                                                                    |
| Network           | None; it accepts connections from the core                                                              |
| Home Assistant    | `tts.clear_cache`, through the core                                                                     |
| Secrets           | None                                                                                                    |
| Locales           | Each voice's own language                                                                               |
| Runtime libraries | `piper-tts` (piper1-gpl, GPL-3.0), which uses ONNX Runtime; `onnx`, for its alignment option; `wyoming` |

## User experience

- Each character's avatar moves its mouth with the words its satellite speaks, and its
  expressions and gestures land where its lines put them.
- On a character's page the administrator chooses a voice the server offers (stock Piper voices,
  or their own `.onnx` with its `.onnx.json`), a speaker for multi-speaker voices, speed and
  volume, and hears a preview. The voice card's licence is shown.

## Configuration

On the server:

- `voices_dir`: where voices are kept; stock voices are downloaded there by name.
- `threads`: default 2.

Per character voice, in the core's settings:

Required:

- `voice`: the voice's name on the server.

Optional:

- `speaker`: for multi-speaker voices; default the voice's own.
- `length_scale` (speed): default from the voice.
- `noise_scale` (variation in sound): default from the voice.
- `volume`: default 1.0.
- `sentence_silence_ms`: default from the voice.

Variation in phoneme durations (`noise_w_scale`) is fixed at 0 so that timings are the same
every time for a voice and text (ADR-016, spike S4); the waveform still varies with
`noise_scale`. Because the core is this server's client, these settings travel with
each request, so characters sharing a server can differ in speed.

## Integration

[Piper](https://github.com/OHF-Voice/piper1-gpl)'s Python API, with each voice loaded with its
alignment option and each synthesis asking for alignments (both are needed), so that every chunk
of audio comes with the length of each phoneme in samples (experimental upstream; spike S4). The server speaks [Wyoming](https://github.com/OHF-Voice/wyoming)
text-to-speech: `synthesize` in; `audio-start`, `audio-chunk`s and `audio-stop` out. When the core
asks for timings, an extra event carries the phonemes and their timings; other clients get plain
Wyoming audio.

The core keeps the result in the speech cache and serves it when Home Assistant asks the
character endpoint for speech.

## Privacy

Only reply text, which may contain household members' names. Nothing is kept after a request.

## Health and fallback

| Health     | Examples                                      | Behaviour and fallback                                                                                     |
| ---------- | --------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `degraded` | Slower than real time; a voice failed to load | Other voices keep working; the core uses the next upstream server with the voice, with estimated timings   |
| `down`     | Server stopped or unreachable                 | The next upstream TTS server, with timings estimated from the text and the audio's length; with none, text |

## Future work

- Streaming synthesis for LLM replies (v2).
- Pitch adjustment as post-processing.

## Definition of done

- [ ] Same voice and text give identical audio and timings.
- [ ] Timings are within one audio frame of the audio, for stock and custom voices; tested.
- [ ] A plain Wyoming client, such as Home Assistant, gets ordinary audio from the server.
- [ ] A voice that fails to load reports `degraded` and leaves other voices working.
- [ ] Latency and memory on a Pi 4 are recorded from spike S1, and on a Pi 5 when one is
      available (non-blocking).
