# ADR-003: Module system

## Status

Accepted

Date: 2026-12-13; accepted 2026-12-16

## Context

Features must be easy to add, remove and replace, and every one must fail soft. The core must
run on a Pi 4 while models run wherever there is hardware for them. Speech already has a healthy
ecosystem of Wyoming servers that Home Assistant users run, on the same host or any other:
faster-whisper for speech-to-text, Piper for text-to-speech. v1 serves one
household, and no third party writes modules yet.

## Decision

1. **Modules are Python distributions** registering an entry point in the `seneschal.modules`
   group. They import only `seneschal.api`, the module API. It stays internal until third-party
   modules are supported: the core and its built-in modules are released together
   ([ADR-019](ADR-019-api-versioning.md)).
2. **Declared manifest.** Each module returns a typed manifest without starting: `id`, `version`,
   `api` version, `kinds`, `tools`, `outcomes`, `settings` model, `secrets` names, `network`
   hosts, `ha` access, `isolation`, `resources`, `locales` (design 4.2). A module whose manifest
   is invalid or needs a newer API does not start; nothing else is affected. A skill whose
   manifest allows it may register tools at run time; they are validated like declared ones.
3. **Kinds** are an open set defined by the module API: `stt`, `tts`, `speaker_id`, `intent`,
   `responder`, `skill`, `surface`, `llm`, `trainer`. A new kind needs an ADR.
4. **Hosting.**
   - `in_process` modules run in the core's event loop.
   - `companion` modules (anything in Seneschal's own code that loads a model, such as speaker ID in
     v1 and the trainer in v2, or that otherwise belongs outside the core's process) run as separate
     services in their own containers, on the core's host or any other. A companion service connects
     out to the core over WSS with its own pairing token, pins the core's certificate, and speaks
     JSON-RPC 2.0 with binary audio frames. On the core's host the compose file pairs it through a
     volume only the two share. Heartbeats and reconnection with backoff from 1 s to 60 s apply. The
     wire format is internal, released with the core, which refuses a companion service of another
     version.
   - Speech-to-text and text-to-speech are clients of upstream Wyoming servers (`core.stt.wyoming`,
     `core.tts.wyoming`), and the LLM a client of an OpenAI-compatible server. None is a companion
     service, and each server may run on the core's host or any other. A model that should run on
     another host runs there as such a server.
5. **Identity is core.** Speaker ID modules turn audio into embeddings; matching against voice
   profiles is the core's, so biometric data never leaves the core
   ([ADR-006](ADR-006-speaker-identification.md)).
6. **Selection.** Settings choose modules per kind, optionally per character, with an ordered
   fallback list. The router skips modules that are `down`.
7. **Contracts.** Tools have typed arguments and results; skills return outcomes with typed
   facts.

## Consequences

### Benefits

- Swapping speech servers, or templates for an LLM, is a setting.
- Reusing Wyoming speech servers removes Seneschal's largest images and their GPU builds, and lets
  speech run on whichever host has the hardware.
- A companion service can run beside the core or on a stronger host beside the speech servers, so a
  Pi 4 core keeps its CPU and memory, and a larger speaker model becomes possible. The core's image
  carries no ML library at all.
- Failures stay inside a module and surface as health with a fallback.

### Costs

- Speech quality and settings are the upstream servers', outside Seneschal's control; the
  speaking rate, for one, is set per server, not per character.
- Companion services need pairing, TLS and a version check of their own, and run as a second
  container even on one host; the compose file pairs a local companion service by itself.
- A companion service on another host is one more link that can fail; its kind then falls back (for
  speaker ID, the person is `unknown`).
- Process isolation is not a security sandbox; only installed modules may run.
- Third-party modules wait for a stable module API.

## Alternatives Considered

### A plugin directory of loose Python files

Simpler at first, but no dependency isolation, versioning or manifest validation.

### Everything as separate containers over HTTP

Maximum isolation, but too heavy for a Pi 4 and too much to operate for one household. Only
companion services are separate containers.

### Companion services as child processes on the core's host

No pairing or network link, and embeddings never leave the core's host. But a companion service then
competes with the core (and on a Pi 4, with any speech-to-text running there) for CPU at the end of
each utterance, cannot use a stronger host or a larger model, and puts ML libraries into the core's
image.

### Seneschal's own speech servers, local or on other hosts

Full control of the models, the phoneme timings and the prompts, and one protocol for every model.
But it duplicates the Wyoming servers HA users already run, and needs CPU and CUDA images to build
and test. Seneschal's
own Piper server returns for avatar performances (vx, [ADR-016](ADR-016-speech-at-reply-time.md)),
as a Wyoming server that can run on any host.

### A public module API from the first release

Lets others write modules early, but freezes interfaces before the built-in modules have shown
what they need, and commits to compatibility windows that no one would use yet.
