# ADR-021: Testing strategy

## Status

Accepted

Date: 2026-12-13; accepted 2026-12-16

## Context

Seneschal sits between Home Assistant, Wyoming servers, companion services and display clients, and
much of its value is in how those meet. Real satellites, speakers, GPUs and Pis cannot be in CI.
Test audio is needed for speech-to-text, speaker ID and wake words, but the repository may hold no
voice recordings of people ([ADR-012](ADR-012-security-model.md)). CI must run on GitHub and stay
portable to Forgejo, as it does today.

## Decision

1. **Unit and contract tests** with pytest, under pyright strict and ruff, with at least 90% line
   coverage of the core. Contract tests round-trip every protocol message through its JSON Schema
   and, from an API's 1.0, check compatibility against the last release
   ([ADR-019](ADR-019-api-versioning.md)).
2. **Wyoming tests** drive character endpoints with the `wyoming` client library: speech-to-text,
   conversation and text-to-speech in the order Home Assistant uses, two pipelines at once for the
   utterance ledger, and fake upstream STT and TTS servers for fallbacks and timeouts.
3. **Home Assistant end-to-end** in CI against a real Home Assistant container at the lowest
   supported version (2027.1) and the latest:
   - onboarded through its API, with a non-admin user for Seneschal;
   - character endpoints added through the Wyoming integration's config flow;
   - pipelines run with `assist_pipeline/run` from text and from audio;
   - a simulated Wyoming satellite, which has a timer list from HA 2027.1, so that timers are
     tested end to end without hardware.
4. **Synthetic voices only.** Test audio is synthesised with Piper voices whose licences allow it
   (registered in the dependency register); a multi-speaker voice provides distinct "people" for
   speaker ID tests. Audio is generated in CI and cached, not committed. Accuracy with real voices
   (spike S6) is measured privately by a person, and only scores are recorded.
5. **Display clients** are tested with the reference client from `protocol/`. At Surface API 1.0
   it also becomes the conformance kit that clients run in their own CI.
6. **Admin panel** tests with Vitest and Vue Test Utils, and a small Playwright smoke suite, as
   Skyhold does.
7. **Packaging** tests: build the image for amd64 and arm64, bring it up with the compose file,
   upgrade it with its data from the previous release's image, and, from v2, lint the Home
   Assistant app definition.
8. **Hardware acceptance** by written checklists in `docs/qualification/` (Pi 4, Pi 5, Voice PE,
   Linux Voice Assistant, a GPU speech host), run by a person, with results recorded there. A
   checklist for hardware that is not available is non-blocking: it is recorded as not yet run,
   and holds up no release.
9. CI stays portable: only `actions/checkout` and `actions/setup-python`, tools installed at pinned
   versions, runner labels from repository variables.

## Consequences

### Benefits

- The whole Home Assistant path, timers included, is tested on every pull request.
- No person's voice ever enters the repository or CI.

### Costs

- A Home Assistant container in CI makes the end-to-end job slow; it runs on pull requests and
  `master`, not on every push.
- Synthetic voices are easier for speech-to-text and speaker ID than real far-field speech, so CI
  results are optimistic; hardware checklists remain necessary.

## Alternatives Considered

### Mocking Home Assistant

Faster, but would miss exactly the behaviour this design depends on (context passing, timer
lists, pipeline settings), which changes between HA releases.

### Recorded voice fixtures from volunteers

More realistic, but biometric data in a public repository, which the project rules out.
