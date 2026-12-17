# ADR-016: Speech synthesised at reply time

## Status

Accepted, for vx

Date: 2026-12-13; accepted 2026-12-16

## Context

In v1, speech comes from upstream Wyoming text-to-speech servers, synthesised when Home Assistant
asks for it (design 6.4). Avatar performances (vx,
[ADR-010](ADR-010-avatar-vrm-and-performances.md)) need more: the phoneme timings of the audio
that actually plays.

Home Assistant asks a Wyoming text-to-speech service for a reply's audio after the conversation
step has returned, with only the text and the voice: no conversation, device or satellite ID. It
may also answer from its own audio cache without asking at all. That cache is keyed by the text,
the language, the voice options and the engine, and its files do not expire until
`tts.clear_cache` is called ([the HA document](../integrations/home-assistant.md)). The text Home
Assistant sends has had its cues stripped ([ADR-005](ADR-005-responders-and-reply-markup.md)).

Piper's maintained package (piper-tts) can return the length of each phoneme, in samples, with
each chunk of audio, for any voice loaded with its alignment option (or patched with it once)
and synthesised with alignments requested. The option is experimental and needs the `onnx`
package. The timings sum exactly to each chunk's audio, in steps of 256 samples (spike S4, stock
voices). Piper's `noise_w_scale` sets the variation in phoneme durations; at zero, durations are
the same every time for a voice and text, while the waveform still varies unless `noise_scale`
is zero too.

## Decision

1. **Seneschal's own Piper server.** `tts.piper` is a Wyoming text-to-speech server, the
   `seneschal-piper` package and image. It returns each phoneme's timing in an extra event when the
   core asks for it, and plain Wyoming audio to any other client. Like any upstream TTS server, it
   runs on the core's host or any other.
2. **Synthesise when the reply is written, without delaying it.** For a request from a satellite
   paired with an avatar client, the core starts synthesis as soon as the responder has written
   the reply, and returns the conversation step at once.
3. **The speech cache** keeps the audio and its phoneme timings in memory, keyed by the voice
   (with a version of its settings) and the normalised plain text, for 10 minutes within a size
   limit.
4. **Serving.** When Home Assistant asks a character endpoint for speech, the matching cache
   entry is served, waiting for a synthesis already under way. On a miss (an announcement, an
   expired entry) the text is synthesised then.
5. **The plain text alone decides the audio.** Pauses are written as punctuation (ADR-005), and
   character voices synthesise with `noise_w_scale` at zero, so audio Home Assistant replays from
   its own cache matches a timeline built again. When a character's voice or its settings change,
   the core calls `tts.clear_cache`.
6. **Other requests are synthesised when HA asks**, as in v1: HA's text chat, and satellites with
   no avatar client.
7. **Streaming.** Character endpoints declare no streaming text-to-speech at first, so Home
   Assistant sends the whole text. LLM replies (v2) may revisit this with Wyoming's streaming
   events.

## Consequences

### Benefits

- The avatar timeline is built from the very audio that plays.
- No correlation between Home Assistant's speech request and a reply is needed beyond the text.
- Home Assistant's own audio cache can do its job without breaking the timeline.
- Synthesis runs while Home Assistant finishes the conversation step, so speech may start sooner
  than in v1.

### Costs

- Seneschal maintains its own Piper server and a Wyoming extension, and relies on an experimental
  Piper option.
- A reply the satellite never plays (an error after the reply) is synthesised for nothing.
- Deterministic durations give slightly less varied rhythm.
- Two requests that produce the same text in the same voice share a cache entry, which is
  harmless because the audio is the same.

## Alternatives Considered

### Correlate Home Assistant's speech request to the reply, and synthesise then

Fails whenever Home Assistant answers from its own cache.

### Estimate timings from the text and the audio length

Simple, and works with any upstream server, but lip sync drifts within long sentences. Kept as
the fallback when a voice gives no timings.

### Synthesise before the conversation step returns

Simplest to serve, since the audio is ready whenever HA asks, but the conversation step's own
time grows by the synthesis time, delaying the reply on every surface.

### SSML

Home Assistant's text-to-speech step and Piper do not share SSML support, and SSML does not carry
avatar cues.
