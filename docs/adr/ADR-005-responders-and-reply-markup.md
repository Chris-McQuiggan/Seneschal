# ADR-005: Responders, outcomes and reply markup

## Status

Accepted

Date: 2026-12-13; accepted 2026-12-16

## Context

Every reply must be in the character's voice, first without an LLM and later with one, and
avatar cues must reach only surfaces that speak and display.

## Decision

1. Skills return **outcomes**: a key plus typed facts, declared in the module manifest.
2. A **responder** turns an outcome and the request context into **reply markup**.
   - `core.responder.templates` (v1) uses per-character, per-locale **response packs** (JSON): variants
     per outcome with safe conditions and weights, no code execution.
   - `core.responder.llm` (v2) prompts an `llm` module with the character card, lore, outcome and
     recent turns, and falls back to the template responder within a deadline (default 2.5 s).
   - `core.responder.plain` is built in and always available.
3. **Reply markup** is text with inline cues in square brackets (`[smile]`, `[gesture:bow]`,
   `[look:display]`). The core parses it once into text plus cues at offsets. Unknown cues are
   dropped and logged. Every surface receives a rendering that fits its capabilities: clean text
   for HA, text clients and TTS; the character and the assistant's state for avatar surfaces, and
   from vx a performance carrying the cues ([ADR-016](ADR-016-speech-at-reply-time.md)).
   Pauses are written as punctuation, which the voice already speaks as a pause, so cues never
   need to reach a TTS engine.

## Consequences

### Benefits

- Upgrading to an LLM swaps one module; tools, outcomes and surfaces do not change.
- Response packs give administrators full control of wording, even after an LLM arrives (as
  examples and fallbacks).

### Costs

- Outcome keys and facts are a contract every skill must maintain.
- Pack authoring is real work for each character; Seneschal ships complete packs for its
  default character.

## Alternatives Considered

### Restyle HA's text with string substitution

Cannot vary tone or add cues reliably.

### SSML for cues

TTS engines disagree on SSML, and it does not express avatar gestures.

### A timed pause cue

A cue such as `[pause:400]` gives exact pauses, but only a synthesiser that Seneschal drives can
realise it. With speech from upstream Wyoming servers in v1, punctuation is the pause every server
already understands.
