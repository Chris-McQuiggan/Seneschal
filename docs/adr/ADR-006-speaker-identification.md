# ADR-006: Speaker identification and the utterance ledger

## Status

Accepted

Date: 2026-12-13; accepted 2026-12-16

## Context

The person must come from their voice, or from what they say about themselves. Home Assistant Assist does not identify speakers, and its
pipeline calls speech-to-text and the conversation agent separately: the speech-to-text call has
the audio, the conversation call has the device. HA's Wyoming speech-to-text request carries only
the language, with no device, satellite or conversation ID; its conversation request carries all
three ([ADR-001](ADR-001-home-assistant-assist-backbone.md); [the HA
document](../integrations/home-assistant.md) gives the version checked). Voice matching can be
fooled by recordings and synthetic speech. Short commands and replies ("yes", "the kitchen")
carry little of a voice, and a browser's microphone sounds different from a satellite's.

## Decision

1. Speaker embedding happens **on the speech-to-text path**: the core copies each request's audio,
   on its way to the upstream server, to the `speaker_id` companion service, a separate service on
   the core's host or beside the upstream STT on another host ([ADR-003](ADR-003-module-system.md)),
   which returns an embedding and keeps nothing. Across hosts, audio and embeddings travel over TLS.
   The default, `core.speaker_id.sherpa_onnx`, trims silence with sherpa-onnx's voice activity detector
   and embeds with a CAM++ model.
2. **Matching is the core's.** The core's identity service keeps a voice profile (a centroid) per
   enrolled person, encrypted at rest, and matches by cosine similarity with both a score
   threshold and a margin over the second-best person.
3. The speech-to-text path writes `(character endpoint, normalised transcript, time, person)` to
   an in-memory **utterance ledger** as soon as the transcript is known, with the person pending
   until the embedding is matched, and keeps entries for 30 seconds. The transcript goes back to
   HA without waiting for the match.
4. The conversation request is matched to the ledger entries of the same character endpoint by
   normalised text within that window, waiting up to 300 ms for a pending person. Exactly one
   match gives the person, and the entry is removed; none or several give `unknown`. The
   conversation request arrives a few milliseconds after the transcript (spike S2).
5. **Follow-ups keep the person.** A turn that answers a reply which kept listening
   (`continue_conversation`) keeps the person already matched or claimed unless a confident match
   to a different person replaces it. Other requests under the same conversation ID do not: a
   satellite keeps one ID across wake words for up to 5 minutes, and its characters share it, so
   the ID alone does not mean the same speaker.
6. **Enrolment through a satellite is preferred**, so that profiles are built from the same
   microphones and audio processing as requests; enrolment in the browser remains available.
7. **Never authentication.** The person is context for wording and for choosing personal
   accounts. No tool may authorise anything on a voice match or a claimed name.
8. **Saying who you are.** A person may say their name ("it's Sam"), in a request or in answer to
   a question. The claim is refused when the voice confidently matches someone else, and accepted
   otherwise, including when the speaker ID service is down. It never feeds a voice profile.
9. **Tools declare what they need**: `person: none` (the default), `any` (matched or claimed) or
   `voice` (matched only), and the administrator can change it per tool. When an `any` tool has
   no person, the core asks ("Is that Sam or Alex?" between two close matches, otherwise "Who's
   asking?") and runs the tool with the answer; otherwise, or still with none, the tool gets
   `unknown_person`.
10. Embeddings and enrolment audio are biometric data and follow
    [ADR-012](ADR-012-security-model.md).
11. If Home Assistant's audio agents are adopted (v2, an optional custom Home Assistant integration),
    the conversation agent receives the audio with the device, and the ledger is no longer needed.

## Consequences

### Benefits

- No change to HA or the satellites is needed.
- One audio pass feeds both transcript and identity, and the transcript is not delayed by it.
- Voice profiles never leave the core. Embeddings leave its host only when the speaker ID service
  runs elsewhere, over TLS, and neither side keeps them.
- The speaker ID service can run on a stronger host than the core, which keeps a Pi 4 core within
  the timing budget and allows larger speaker models.
- sherpa-onnx runs on a Raspberry Pi, has pre-exported speaker models, and brings voice activity
  detection with it, so Seneschal exports and maintains no model of its own.

### Costs

- Two identical sentences to the same character from two rooms within seconds give `unknown` for
  both.
- A slow embedding (over the wait) gives `unknown` for that request.
- Short commands give weak embeddings, so many may be `unknown`; accuracy on children,
  far-field audio, short commands and browser enrolment needs measuring (spike S6). A baseline
  on public read speech with simulated rooms identified 95 to 99% of clean 1 to 2.5 s clips but
  only 45 to 80% of far-field ones, almost all the rest `unknown` rather than wrong, with a
  threshold near 0.45 and a margin of 0.05 to 0.1 ([status](../status.md#spike-results)).
- Changing the speaker model invalidates every voice profile, and people enrol again.
- Anyone can claim a name for an `any` tool when the voice is not confidently someone else's, so
  a household member can read another's calendar by saying their name. `voice` exists for tools
  where that matters, at the cost of more `unknown_person` replies.
- Asking adds a turn to a request, and the core keeps the waiting tool call in memory for up to
  30 seconds.
- Speaker ID works only when the pipeline uses the character endpoint's speech-to-text.

## Alternatives Considered

### A separate audio tap on each satellite

Requires custom firmware on every satellite; fails the standard-satellite requirement.

### Identity from the device (one satellite per person)

Rooms are shared; it would identify rooms, not people.

### Speech-to-text through a custom integration

A custom HA integration's speech-to-text entity would still get no device or conversation context,
so it would not remove the ledger ([ADR-001](ADR-001-home-assistant-assist-backbone.md)).

### Seneschal's own ECAPA-TDNN export with ONNX Runtime

Works, but Seneschal would export, test and host the model itself, and add voice activity
detection separately. sherpa-onnx offers the same family of models ready to use.

### Voice only, with no claims

Simpler, and a name cannot be borrowed, but every weak or failed match, and every request while
the speaker ID service is down, ends in `unknown_person` with nothing the person can do. Since a
voice match authorises nothing anyway, a claim is no weaker as context.

### Accepting every claim, even against a confident match

Simplest, but it makes borrowing another person's name trivial when the voice plainly says
otherwise.

### Using answers to improve voice profiles

Each answered question labels a request's voice, which could refine profiles over time. Rejected:
unconfirmed labels would let profiles drift, and keeping request audio or embeddings goes beyond
design 13.

### Matching on the speaker ID service

Simpler messages, but voice profiles would leave the core's identity service, and would have to
be copied to a speaker ID service that may run on another host.
