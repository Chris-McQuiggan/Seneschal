# ADR-004: Characters as Home Assistant pipelines

## Status

Accepted

Date: 2026-12-13; accepted 2026-12-16

## Context

Several characters each need their own wake word, voice and personality. Home Assistant ties a
wake word to a pipeline, and a pipeline to one speech-to-text engine, one conversation agent and
one text-to-speech voice. A satellite can hold two wake words, each with its own pipeline (HA
2025.10). HA's Wyoming integration makes one conversation agent per Wyoming entry
([ADR-001](ADR-001-home-assistant-assist-backbone.md)).

Checked against Home Assistant in December 2026 ([the HA
document](../integrations/home-assistant.md) gives the version for each):

- Creating and updating pipelines (`assist_pipeline/pipeline/create`, `update`) needs an HA
  administrator.
- A pipeline's **Prefer handling commands locally** setting lets HA answer the commands its own
  sentences match before the agent is called, in HA's own words. HA's short acknowledgement
  chime, played instead of speech for a command in the satellite's own area, is used only when
  HA's own agent handled the request.
- ESPHome-protocol satellites (Voice PE, other ESPHome devices, Linux Voice Assistant) expose
  their wake word 1 and 2 and their assistant 1 and 2 as select entities, which a non-admin user
  can set. The satellite API's own `set_wake_words` command needs an administrator.

## Decision

- **An endpoint per character.** Each character is a Wyoming service on its own port offering
  speech-to-text, text-to-speech (in the character's voice) and a conversation agent, announced
  on the LAN as "Seneschal – <name>". An HA administrator confirms each discovered entry once.
- **A pipeline per character**, using the character endpoint's three entities, with **Prefer
  handling commands locally** off. That is a setup requirement: on, HA answers what its own
  sentences match in its own words, with no person, no trace and no asking back in Seneschal, and
  its sentences win over Seneschal's. If it is switched on anyway, the core reports the character
  as misconfigured, from the pipeline's settings (which a non-admin user can read, spike S14) or
  from transcripts that never come back as conversation requests (design 5.3).
- **Pipeline setup is optional and guided.** The panel's **Set up in Home Assistant** asks an HA
  administrator to sign in once through HA's own sign-in, creates or updates the characters'
  pipelines, then revokes and discards the token (spike S8: revoking ends the access token at
  once). HA accepts the panel as a sign-in client when it is reached by a host name or a private
  address. It never deletes a pipeline it did
  not create. The panel also shows the steps to do it by hand.
- **Assignment from Seneschal.** The panel's **Devices** page sets an ESPHome-protocol satellite's
  wake words and assistants through its select entities, with Seneschal's non-admin user, then
  reads the satellite's configuration back and sets them again on a mismatch (seen once with
  Linux Voice Assistant). Other satellites are set in HA.
- The endpoint that received the request identifies the character.

## Consequences

### Benefits

- No guessing which character was addressed: HA's own routing tells us.
- Each character can be limited to rooms by where its wake word is assigned.
- Speech-to-text arriving on a character's port narrows the utterance ledger to that character.
- Everyday changes (which character answers where) need no HA administrator.

### Costs

- At most two characters per satellite while HA keeps the two-wake-word limit.
- One port and one Wyoming entry per character.
- Pipeline creation needs an HA administrator's sign-in once, or manual steps.
- With **Prefer handling commands locally** off, HA's acknowledgement chime is never used: every
  command is answered in speech, and HA's own sentences are a little slower to answer through
  delegation.

## Alternatives Considered

### One endpoint for every character, character chosen from the transcript

The wake word is not part of the transcript, and a name in the sentence is unreliable; HA's
Wyoming agent also gives one agent per entry.

### Prefer handling commands locally as a choice per character

Would offer HA's speed and chime for device commands, but a character with it on loses the person,
the trace and asking back for most device commands, its replies leave its character, and HA's
sentences take precedence over Seneschal's. Too much breaks for an option.

### A stored HA administrator token

Automatic setup at any time, but it would give Seneschal full control of Home Assistant
permanently, for a step that happens rarely.
