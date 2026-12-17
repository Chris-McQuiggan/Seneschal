# ADR-010: Avatar performances, rendered by display clients

## Status

Accepted

Date: 2026-12-13; accepted 2026-12-16

## Context

An optional anime/VTuber-style avatar with expressions, gestures and lip sync is wanted on
displays, with administrator-supplied models. Displays run on small hardware such as a Pi, and
each display decides its own layout. The project is AGPL-3.0 and published. Home Assistant plays
the reply audio on the satellite, after the conversation step, and tells Seneschal nothing about
when ([ADR-016](ADR-016-speech-at-reply-time.md)).

## Decision

1. **Seneschal sends; the client renders.** In v1 the core sends the answering character and the
   assistant's state (`idle`, `listening`, `thinking`, `speaking`) from the satellite's pipeline
   and the core's processing. `speaking` follows the satellite's `responding` state plus a
   configurable offset, so that a portrait speaks while the satellite plays the reply. Where and
   how the avatar appears is the client's choice.
2. **Files.** The character's portrait, optional VRM file (0.x or 1.0) and its expression and
   gesture maps belong to the character and are served to paired clients over HTTPS with their
   token. A portrait with the speaking state is the minimum every avatar client supports.
3. **Suggested renderer.** three.js with `@pixiv/three-vrm` (both MIT), gestures as VRMA clips.
   The **Live2D Cubism SDK is not suggested**: its proprietary licence restricts distribution and
   publication without agreements with Live2D.
4. **Performances (vx).** For each reply to an avatar surface the core sends a **performance**:
   viseme timeline (VRM `aa`, `ih`, `ou`, `ee`, `oh`) from the synthesiser's phoneme timings
   ([ADR-016](ADR-016-speech-at-reply-time.md)), expression and gesture cues, text, audio
   duration and a URL for the speech.
5. **Sync.** The client starts the speaking state (v1), or the timeline (vx), when its satellite
   enters `responding`, plus the offset. If spike S5 shows visible drift, a client may play the
   speech itself from the URL with its satellite's speaker muted for replies (vx).

## Consequences

### Benefits

- An open, widely supported avatar format; admins bring their own models.
- A portrait with states needs no speech timings, so v1 needs no speech cache.
- Lip sync (vx) with no audio analysis in the renderer, matching the audio that actually plays.
- Seneschal stays free of any display's layout.

### Costs

- VRM models from some sources carry their own licence terms; the admin is responsible for the
  files they supply (the panel shows a model's embedded licence metadata).
- Sync relies on satellite state events until S5 says otherwise.
- In v1 the portrait shows that the character is speaking, not what: no lip sync until vx.
- Each display client implements its own renderer.

## Alternatives Considered

### Live2D

The best-known 2D VTuber format, excluded by licence.

### Amplitude-based lip sync in the renderer

Needs the audio in the renderer, which the satellite plays; kept as an option for a client that
plays the speech itself.

### Performances in v1

Lip sync from the first release, but it needs speech synthesised at reply time with phoneme timings,
a speech cache and Seneschal's own Piper server ([ADR-016](ADR-016-speech-at-reply-time.md)), all
for one display.

### An avatar renderer shipped by Seneschal

One renderer for every display, but it would dictate layout and technology to clients.
