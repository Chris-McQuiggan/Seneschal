# ADR-001: Home Assistant Assist as the voice backbone, reached through Wyoming

## Status

Accepted

Date: 2026-12-13; accepted 2026-12-16

## Context

The assistant must work with standard Home Assistant satellites such as the Voice PE, including
display hubs that act as satellites, and must act as a working voice assistant for Home
Assistant. OVOS with HiveMind was also considered. The Voice PE runs ESPHome firmware that speaks
only to Home Assistant; Linux satellites use Linux Voice Assistant, which speaks the same ESPHome
protocol (Wyoming Satellite is deprecated in its favour). Since HA 2025.10 a satellite can have
two wake words, each running its own pipeline.

Home Assistant offers three ways for an outside service to take part in a pipeline. [The HA
document](../integrations/home-assistant.md) gives the version each fact was checked against.

- **Its built-in Wyoming integration**, for speech-to-text, text-to-speech and conversation
  agents. Its conversation agent sends the transcript with a context holding the conversation ID,
  the device ID and the satellite ID, and accepts `continue_conversation` in the reply. Its
  speech-to-text and text-to-speech requests carry no such context. One Wyoming entry gives one
  conversation agent. The integration discovers Wyoming services on the LAN. Wyoming has no
  authentication.
- **A custom integration** providing conversation entities, with any transport to Seneschal. Its
  speech-to-text entities would get no conversation context either: Home Assistant gives none to
  any speech-to-text provider.
- **Audio agents**: conversation entities that receive the user's audio and return the spoken
  reply themselves, so that a pipeline has no separate speech-to-text or text-to-speech step.
  Merged into the development branch on 9 December 2026, not yet released, and not yet offered in
  the pipeline or satellite settings. They need a custom integration.

## Decision

Seneschal plugs into Home Assistant Assist and does not run its own satellite protocol:

- Satellites, wake-word detection, pipeline orchestration and timers are Home Assistant's.
- Home Assistant reaches Seneschal only through its built-in Wyoming integration. Seneschal runs
  one Wyoming endpoint per character, offering speech-to-text, text-to-speech and a conversation
  agent, announced on the LAN ([ADR-004](ADR-004-characters-as-pipelines.md)).
- **No custom Home Assistant integration in v1.** An optional custom Home Assistant integration is
  reconsidered for v2, once Home Assistant offers audio agents in its pipeline settings: it would
  remove the utterance ledger ([ADR-006](ADR-006-speaker-identification.md)) and, once avatar
  performances arrive (vx), the speech cache's matching
  ([ADR-016](ADR-016-speech-at-reply-time.md)), and authenticate the link.
- Seneschal reaches back into Home Assistant over its WebSocket API as a non-admin user
  (registries, delegation to the built-in agent, timer lists, satellite settings,
  announcements); [the HA document](../integrations/home-assistant.md) lists each use.
- A display hub that acts as a satellite is an ordinary Home Assistant satellite.

## Consequences

### Benefits

- Every HA satellite works on day one, including future hardware.
- Nothing to install inside Home Assistant: no custom integration to keep in step with HA's
  internals; HA's own discovery adds each character (for the Home Assistant app, **Set up in
  Home Assistant** does: ADR-020).
- HA's entity exposure, area awareness, sentence matching and timers come free.
- Seneschal stays small: no audio transport to satellites, no firmware.

### Costs

- Seneschal depends on Home Assistant for voice; without HA there are no satellites.
- Wyoming has no authentication, so the character endpoints must be fenced to HA's address
  ([ADR-012](ADR-012-security-model.md)).
- HA's speech-to-text and text-to-speech requests carry no context, which complicates speaker
  identification and avatar timing (ADR-006, ADR-016).
- HA's short acknowledgement chime, played instead of speech for a command in the satellite's own
  area, is used only when HA's own agent handled the request. A character's pipeline never gets
  it, because **Prefer handling commands locally** must be off
  ([ADR-004](ADR-004-characters-as-pipelines.md)).
- The core is a single point of failure for every character. HA does not mark the Wyoming
  entities unavailable when it is down, and does not fall back to another agent; satellites give
  their error sound until the core is back (design 14.2).
- One Wyoming entry per character for an HA administrator to confirm.
- Creating pipelines and delivering wake-word files need HA administrator rights or file access
  that a non-admin user does not have ([ADR-004](ADR-004-characters-as-pipelines.md),
  [ADR-011](ADR-011-wake-word-training.md)).
- Two wake words per satellite caps characters per satellite at two.

## Alternatives Considered

### A custom integration from v1

Authenticated, and able to create pipelines and write wake-word files from inside HA, but it
tracks HA's internal APIs and adds an install step, for benefits most of which the Wyoming route
also gives. It would not remove the utterance ledger, because speech-to-text gets no conversation
context there either. Kept as the v2 route to audio agents.

### Audio agents now

The cleanest fit for speaker ID and avatar timing, but unreleased, not selectable in HA's
settings, and still under review when this was written.

### OVOS with HiveMind

A complete stack with its own satellites and skills, but Voice PE and other ESPHome satellites
would not work, and HA control would go through a bridge. It fails the "standard HA satellites"
requirement.

### Own orchestrator with Wyoming satellites

Wyoming Satellite is deprecated, and Voice PE does not speak Wyoming to anything but HA.
