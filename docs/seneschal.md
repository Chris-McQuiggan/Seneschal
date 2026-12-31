# Seneschal — Design Document

## Authority

This is the canonical product and architecture specification. ADRs in [`adr/`](adr/) record why
each consequential decision was made; module documents in [`modules/`](modules/) add
module-specific detail; [the Home Assistant document](integrations/home-assistant.md) lists every
way Seneschal uses Home Assistant, and every Home Assistant behaviour the design relies on with the
version it was checked against. Other documents link to it rather than restate those facts. Where
they disagree, fix the disagreement in the documents. Do not resolve it silently in code.

## Glossary

| Term               | Meaning                                                                                                                                                                                                                 |
| ------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Core               | The Seneschal service: character endpoints, router, state, APIs and the admin panel, in one process with no ML library. Runs on a Raspberry Pi 4 or larger (section 3.1).                                               |
| Character          | A persona with a name, lore, a voice, wake words, response packs and an optional avatar (section 5).                                                                                                                    |
| World              | The setting every character belongs to: shared lore, a calendar of real days and world events, and bridges from real facts to world facts (section 5.5).                                                                |
| Character endpoint | The Wyoming service the core runs for one character, on its own port: speech-to-text, text-to-speech and a conversation agent. Home Assistant adds one per character (5.3).                                             |
| Upstream STT       | A Wyoming speech-to-text server the core forwards audio to, such as faster-whisper (section 7.1).                                                                                                                       |
| Upstream TTS       | A Wyoming text-to-speech server the core asks for a reply's speech, such as Piper, on the core's host or any other (section 7.2).                                                                                       |
| Companion service  | A Seneschal service in its own container, on the core's host or any other, paired with the core: anything that loads a model (speaker ID in v1, the trainer in v2) or otherwise belongs outside the core (section 4.3). |
| Person             | A household member enrolled for voice matching, recognised by voice or by saying their name (section 7.3). Not an account and not a credential.                                                                         |
| Room               | A Home Assistant area. Every device, and so every request, belongs to at most one room (section 8).                                                                                                                     |
| Satellite          | A Home Assistant Assist satellite: a Voice PE, another ESPHome device, a Linux Voice Assistant host, or a display hub acting as one.                                                                                    |
| Display client     | A client of the Surface API that shows things and may offer voice commands of its own, such as Skyhold (section 12).                                                                                                    |
| Surface            | Anywhere a reply is delivered: a satellite's speaker, a display client, HA's text chat. Each declares what it can do: `speak`, `display`, `avatar` (section 10.2).                                                      |
| Timer list         | A Home Assistant `timer_list` entity holding many timers; each timer-capable satellite has one (section 10.1).                                                                                                          |
| Module             | A replaceable unit of function, of one or more kinds (section 4).                                                                                                                                                       |
| Skill              | A module kind that does things in the world: Home Assistant, timers, display commands (section 9).                                                                                                                      |
| Tool               | One typed operation a skill offers, such as `core.timers.start`. Intents and, later, an LLM call tools.                                                                                                                 |
| Outcome            | The structured result of handling a request (`core.ha.done`, `core.error.no_such_device`) with its facts. Responders turn outcomes into words.                                                                          |
| Responder          | Turns an outcome into a character's reply: templates first, an LLM later (section 6).                                                                                                                                   |
| Reply markup       | The text a responder produces, with inline cues for expression, gesture and gaze. Each surface renders what it can and strips the rest (section 6.3).                                                                   |
| Speech cache (vx)  | Replies synthesised as soon as they are written, with their phoneme timings, served when Home Assistant asks for the speech (section 6.4).                                                                              |
| Performance (vx)   | What an avatar surface receives: speech audio reference, visemes with timings, expressions and gestures on one timeline (section 11).                                                                                   |
| Offer              | An action a display client has ready for voice to accept, such as "start a 5-minute timer" on a recipe step (section 12).                                                                                               |
| Utterance ledger   | A short-lived record of each transcript with its speaker match, so that the conversation request that follows can be matched to the voice that spoke it (section 7.3).                                                  |
| v1 (MVP), v2, vx   | Release scopes (section 15).                                                                                                                                                                                            |

## 1. Purpose and scope

A local voice assistant for a household. It runs entirely on hardware the household owns, speaks
through one or more characters in their own voices, knows which room a request came from and who
asked, and controls Home Assistant and self-hosted apps. It works with standard Home Assistant
satellites, including display hubs that act as satellites, and every display client (Skyhold, for
one) works without it.

### Goals

- A working voice assistant for Home Assistant from the first release, with no LLM.
- Characters the administrator owns entirely: name, lore, voice, wake words and avatar, from the
  administrator's own files.
- A framework in which every feature is a module that can be added, removed or replaced
  without touching the core.
- Room from the device that heard the request; person from their voice or the name they say.
  Nothing else.
- A later upgrade to a local LLM that changes how replies are written, not how the system is
  built.
- An all-local install on a Raspberry Pi 5 or a small amd64 host, with heavier speech models on
  other machines when the household has them. The core alone also runs on a Raspberry Pi 4
  ([ADR-013](adr/ADR-013-deployment-profiles-and-hardware.md)).
- Off-load what Home Assistant already does well (satellites, wake words, pipelines, timers,
  entity control) rather than rebuild it.

### Tenets

These decide disagreements. In priority order when they conflict:

1. **Secure.** Local by default, authenticated wherever the protocol allows and fenced where it
   does not, least privilege toward Home Assistant, voice data treated as biometric data
   (section 13).
2. **Robust.** Every module fails soft to a named fallback; the assistant keeps answering with
   less (section 14).
3. **Admin is king.** Everything is configurable; nothing is opinionated without an override;
   sensible defaults ship so that nothing must be configured to start.
4. **Simple.** One core process, one database, one admin panel. Use Home Assistant's and the
   Wyoming ecosystem's parts before building our own. Complexity goes into modules, not the core.
5. **Intuitive.** A household member never needs to know the system exists beyond talking to it.
   An administrator can set up a character, a person, a room and a satellite's wake words from
   the admin panel; the few steps that need a Home Assistant administrator are guided.
6. **Extensible.** Module kinds, tools, outcomes and surfaces are open sets with versioned
   contracts.
7. **Open source.** AGPL-3.0; every dependency's licence is registered and compatible
   ([ADR-015](adr/ADR-015-licence-and-dependencies.md)).

### Non-goals

- Cameras, per-room presence or device tracking of any kind. Room comes from the device that
  heard the request; person comes from the voice or a name the speaker says (section 8,
  [ADR-007](adr/ADR-007-room-from-device.md)).
- Voice matching as authentication. A matched voice or a spoken name personalises; it never unlocks
  ([ADR-006](adr/ADR-006-speaker-identification.md)).
- A satellite protocol of our own. Satellites are Home Assistant's
  ([ADR-001](adr/ADR-001-home-assistant-assist-backbone.md)); Seneschal's satellite deployment
  runs Linux Voice Assistant, an ordinary Home Assistant satellite (section 3.6).
- Storing timers. They live in Home Assistant ([ADR-008](adr/ADR-008-timers-in-home-assistant.md)).
- Knowledge of any particular display client. Clients declare what they can do (section 12).
- Cloud services. A module may offer one, off by default and declared in its manifest.
- Multiple households per core.

## 2. Decisions at a glance

| Area             | Decision                                                                                                                                                                                                                                                                                   |
| ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Voice backbone   | Home Assistant Assist. Satellites, wake words, pipelines and timers are HA's. HA reaches Seneschal through its built-in Wyoming integration; no custom HA integration in v1 ([ADR-001](adr/ADR-001-home-assistant-assist-backbone.md))                                                     |
| Language         | Python 3.12+, strictly typed: pyright strict, Pydantic v2 at every boundary, `whenever` for date and time ([ADR-002](adr/ADR-002-python-strictly-typed.md))                                                                                                                                |
| Modules          | Python entry points with a declared manifest; in-process, or a companion service (a separate, paired service on any host) for anything that loads a model; the module API stays internal until third-party modules are supported ([ADR-003](adr/ADR-003-module-system.md))                 |
| Characters       | One Wyoming endpoint and one HA pipeline per character; the wake word picks the pipeline, so it picks the character ([ADR-004](adr/ADR-004-characters-as-pipelines.md))                                                                                                                    |
| Replies          | Outcomes rendered by a responder: templates now, LLM later; inline cue markup stripped per surface ([ADR-005](adr/ADR-005-responders-and-reply-markup.md))                                                                                                                                 |
| Speech           | Speech-to-text and text-to-speech from upstream Wyoming servers (faster-whisper, Piper) on any host. Speech synthesised at reply time with phoneme timings comes with avatar performances in vx ([ADR-016](adr/ADR-016-speech-at-reply-time.md))                                           |
| Who is speaking  | Speaker embeddings (sherpa-onnx with a CAM++ model) from the audio on its way to the upstream STT; matched to the conversation request through the utterance ledger; never used to authorise ([ADR-006](adr/ADR-006-speaker-identification.md))                                            |
| Which room       | The HA area of the device that heard the request ([ADR-007](adr/ADR-007-room-from-device.md))                                                                                                                                                                                              |
| Timers           | Home Assistant's timer lists (Home Assistant 2027.1 or later). Seneschal stores none; it adds voice control across rooms ([ADR-008](adr/ADR-008-timers-in-home-assistant.md))                                                                                                              |
| Alarms           | And reminders and requests for later, all for v2: events in a Home Assistant calendar that the administrator chooses; alarms ring as timers of the satellite, and displays show what is due and coming ([ADR-034](adr/ADR-034-alarms-and-reminders-in-a-calendar.md))                      |
| Display clients  | A generic Surface API, at 0.x until the v1 release: clients declare capabilities, what voice may do, context and offers ([ADR-009](adr/ADR-009-display-clients-and-surface-api.md)). Seneschal has the words for what any display may do ([ADR-032](adr/ADR-032-words-for-any-display.md)) |
| Going on         | After a reply a satellite may listen for more, so that the next request needs no wake word; by default only where its own display can end the wait ([ADR-033](adr/ADR-033-listening-for-more.md))                                                                                          |
| Avatar           | A portrait with the assistant's state in v1; a performance timeline per reply in vx; rendering is the display client's (VRM suggested) ([ADR-010](adr/ADR-010-avatar-vrm-and-performances.md))                                                                                             |
| Wake words       | Assigned per satellite from the panel (v1); imported or trained microWakeWord models, delivered through Home Assistant (v2) ([ADR-011](adr/ADR-011-wake-word-training.md))                                                                                                                 |
| Security         | Admin accounts, paired tokens per client, TLS, Wyoming fenced to HA's address, voice data and secrets encrypted with retention limits, a non-admin HA user ([ADR-012](adr/ADR-012-security-model.md))                                                                                      |
| Where things run | The core on a Pi 4 or larger with no ML libraries, and speaker ID beside it; upstream speech-to-text and text-to-speech on any host; the LLM always separate. The reference is a Pi 5 or a small amd64 host ([ADR-013](adr/ADR-013-deployment-profiles-and-hardware.md))                   |
| Admin panel      | Vue 3 + Vite single-page app served by the core; settings in the database, changed only through the panel, exported and imported as JSON ([ADR-014](adr/ADR-014-admin-panel-and-config.md))                                                                                                |
| Storage          | One SQLite database for settings, secrets and runtime state; files for characters and models ([ADR-017](adr/ADR-017-storage.md))                                                                                                                                                           |
| HTTP stack       | aiohttp for every HTTP and WebSocket server and client; the `wyoming` library for Wyoming ([ADR-018](adr/ADR-018-http-stack.md))                                                                                                                                                           |
| API versioning   | 0.x until the v1 release, upgraded with the core; from 1.0, MAJOR.MINOR with a hello handshake and tolerant readers; schemas generated and checked in CI ([ADR-019](adr/ADR-019-api-versioning.md))                                                                                        |
| Installation     | Two multi-arch container images, the core and the speaker ID service, and a compose file that can start upstream speech servers (v1); a Home Assistant app wrapping the same images (v2) ([ADR-020](adr/ADR-020-packaging.md))                                                             |
| Testing          | pytest and pyright, Wyoming and Home Assistant end-to-end in CI with synthetic voices, hardware checklists by hand ([ADR-021](adr/ADR-021-testing.md))                                                                                                                                     |
| Observability    | OpenTelemetry traces in the panel, optional OTLP and Prometheus export, JSON logs, a health summary for Home Assistant; nothing personal leaves the core ([ADR-022](adr/ADR-022-observability.md))                                                                                         |
| Licence          | AGPL-3.0-or-later; a dependency register; no proprietary runtimes ([ADR-015](adr/ADR-015-licence-and-dependencies.md))                                                                                                                                                                     |

## 3. Architecture

### 3.1 Deployment

```text
 Satellites: Voice PE, ESPHome,     Display hub (e.g. Skyhold)               Phone
 Linux Voice Assistant              ┌──────────────────────────────┐        (HA app,
 (wake word on the device)          │ satellite     display client ┼───┐    text)
        │ ESPHome API               └──────┬───────────────────────┘   │      │
        ▼                                  ▼ ESPHome API               │      │
 ┌──────────────────────────────────────────────────────────────┐      │      │
 │ Home Assistant                                               │◄─────┼──────┘
 │  Assist pipelines (one per character) · timer lists          │      │
 │  Wyoming integration: one entry per character endpoint       │      │
 └──────┬─────────────────────┬──────────────────────┬──────────┘      │
   Wyoming STT        Wyoming conversation      Wyoming TTS            │ Surface API
        ▼                     ▼                      ▼                 │ (WSS)
 ┌──────────────────────────────────────────────────────────────┐      │
 │ Seneschal core (Pi 4 or larger, no ML libraries)             │◄─────┘
 │  character endpoints · router · outcomes · utterance ledger  │───► HA WebSocket API
 │  responders · APIs · admin panel · voice profiles            │───► app APIs (v2)
 └─┬──────────────────┬──────────────────▲─────────────────┬────┘
   │ Wyoming STT      │ Wyoming TTS      │ WSS, paired     │ HTTPS (v2)
   │                  │                  │ (connect out)   │
 ┌─▼──────────────┐ ┌─▼──────────────┐ ┌─┴─────────────┐ ┌─▼──────────────┐
 │ Upstream STT   │ │ Upstream TTS   │ │ Companion     │ │ LLM server     │
 │ faster-whisper │ │ Piper, on the  │ │ services:     │ │ (v2, separate  │
 │ on any host;   │ │ core's host or │ │ speaker ID,   │ │ machine)       │
 │ GPU optional   │ │ any other host │ │ trainer (v2)  │ │                │
 └────────────────┘ └────────────────┘ └───────────────┘ └────────────────┘
```

- **Seneschal core.** One service small enough for a Raspberry Pi 4. It runs one Wyoming
  endpoint per character (speech-to-text, text-to-speech and conversation on one port, announced
  on the LAN so that Home Assistant discovers it), the Surface API for display clients, the Admin
  API and the admin panel. It installs no ML framework and loads no model.
- **Upstream STT.** Any Wyoming speech-to-text server the administrator runs: faster-whisper on
  a Pi 5, an amd64 host, a GPU machine or the Home Assistant host. The core forwards each
  request's audio to it and copies the audio to speaker ID on the way. The compose file can start
  one (section 3.6).
- **Upstream TTS.** Any Wyoming text-to-speech server the administrator runs, usually Piper: on
  the core's host, on a GPU or amd64 host, or Home Assistant's own Piper app. The core asks it for
  each reply's speech in the character's voice (section 7.2). The compose file can start one.
- **Speaker ID service.** Speaker ID loads a model, so it runs as a companion service: a container
  of its own, on the core's host by default, or beside the upstream STT on a stronger host. It
  connects out to the core with a pairing token, receives each request's audio as it arrives,
  returns an embedding and keeps nothing. Voice profiles and matching stay in the core (sections
  4.3, 7.3).
- **LLM server (v2).** Always a separate machine. The core's `llm` module is only a client of an
  OpenAI-compatible endpoint (llama.cpp server, Ollama, vLLM).
- **Home Assistant.** Its built-in Wyoming integration connects to each character endpoint, so
  each character gets a speech-to-text, a text-to-speech and a conversation entity. Each
  character has one Assist pipeline. Seneschal adds no custom integration in v1
  ([ADR-001](adr/ADR-001-home-assistant-assist-backbone.md)); an optional one may come later for
  Home Assistant's audio agents (section 17).
- **Display clients.** Connect out to the Surface API with a pairing token (section 12). A display
  hub that is also a satellite (Skyhold can be one) is an ordinary Home Assistant satellite plus
  a display client that the administrator pairs with that satellite.
- **Satellite deployment.** For a Linux host with a microphone and speaker, Seneschal ships a compose
  file that runs Linux Voice Assistant's own image, configured for that use (section 3.6). A display
  hub that controls its own sound sets up its own instead
  ([ADR-020](adr/ADR-020-packaging.md)). Any other Home Assistant satellite works as well.
- **Trainer (v2).** An on-demand process on any machine, fastest with a GPU, that pulls
  wake-word training jobs from the core and uploads the models it trains. It needs no inbound
  port.

The core reaches Home Assistant over its WebSocket API as a dedicated non-admin user: device and
area registries, delegation to HA's built-in agent, timer lists, satellite settings and
announcements ([the HA document](integrations/home-assistant.md)). The connection is required
from v1: without it Seneschal has no rooms, no delegation and no timers, so there is no setup that
relies on the Assist pipeline alone, and losing the connection at run time is a degraded state
(section 14.1). Each app skill (v2) uses that app's own API.

### 3.2 Layers inside the core

```text
 Transports    Wyoming endpoints and clients · Surface API · Admin API · HA client
 ─────────────────────────────────────────────────────────────────────────────────────────
 Core          Request context · Router · Outcome model · Utterance ledger · Event bus
               Settings + secrets · Module host + supervisor · Health · Audit log
               Identity (voice profiles, matching) · Storage
 ─────────────────────────────────────────────────────────────────────────────────────────
 Modules       stt · tts · speaker_id · intent · responder · skill · surface · llm · trainer
```

The core depends on no module and on no ML library; anything that loads a model runs outside the
core, in a companion service (section 4.3) or an upstream Wyoming server, so the core installs
and runs on a Pi 4. Modules depend on the core's module API (`seneschal.api`) and on
nothing else of the core. Transports are thin: they validate, build a request context and hand
over to the core.

### 3.3 The life of a request

1. A satellite hears its wake word 1 or 2. Home Assistant runs the pipeline named by the
   satellite's matching assistant setting: a character's pipeline (section 5.3).
2. HA streams the audio to that character's endpoint for speech-to-text. The `stt` module forwards
   it to the upstream STT and copies it to the `speaker_id` companion service. When the transcript
   arrives, it goes into the utterance ledger with the character, the time and a pending person, and
   goes straight back to HA. The person is filled in when the embedding is matched.
3. HA calls the character's conversation agent on the same endpoint with the text, the language
   and a context holding the conversation ID, the device ID and the satellite ID.
4. The core builds a **request context**: character (from the endpoint), device and room (from HA's
   registries, section 8), person (from the ledger, waiting up to 300 ms for a pending match, or a
   name the request says, section 7.3), surfaces (the satellite and any display client paired to it,
   section 10.2), conversation, locale and the world's state for the day (section 5.5).
5. The **router** asks the `intent` modules for matches. A match names a tool and its arguments.
   A greeting, thanks and words of politeness around the request ("good morning, could you … for me,
   please") and the character's name do not count, nor does a reason given with it ("it's dark in here, turn
   on the lights"), so no sentence has to allow for them.
   They are tried in turn, best first, until one answers: a tool passes on a request it has nothing to
   do with, so "stop" is for the video on the display or the music on a speaker, whichever there is.
   Tools that end a sound, such as an alarm's, come before the others, and one request reaches all of them
   that it matches.
   A sentence with several requests ("turn off the lights and play some jazz") is taken apart first, and each
   of them is routed by itself (section 6.6).
   When none matches or all pass it on, the text goes to Home Assistant's built-in agent with the same
   device and satellite, or in words that it knows (section 9.1). If that agent does not understand it either, or cannot be
   reached, the sentences that ask to be tried last are matched: small talk, which so never takes over a
   household's automation on "good night", and what may be for the home, such as "open the lasagne" for a
   recipe on a display. Only when nothing understands the request does the character say
   what a tool that passed it on had to say of it, such as that nothing is playing.
6. The tool runs and returns an **outcome**. If it needs a room or a person the context lacks,
   the core asks instead and keeps the tool call for the answer (section 6.5).
7. The character's **responder** turns the outcome into reply markup.
8. The core renders the markup: plain text for HA and text surfaces, and, for a display client
   with the satellite or in its room, the character, the assistant's state and what was heard and
   said, so that it shows who is answering and what (sections 11 and 12).
9. The conversation agent answers HA with the plain text and whether to keep listening
   (`continue_conversation`): for the answer to a question, or in case there is more (section 6.5).
10. HA asks the character's endpoint for the speech of that text. The `tts` module synthesises it
    through an upstream TTS server in the character's voice and streams it back (section 7.2). If
    HA already holds that audio in its own cache, it does not ask (section 6.4).

Every step is a span in the request's OpenTelemetry trace, including the speaker ID service's
work on another host, viewable in the admin panel, with audio and transcripts redacted unless the
administrator has turned on debug capture (section 13). Traces and metrics may also be exported,
without personal data ([ADR-022](adr/ADR-022-observability.md)).

### 3.4 Repository layout

```text
server/                 Python package `seneschal` (core, transports, built-in in-process modules)
  seneschal/api/        the module API: the only import modules may use
  seneschal/core/
  seneschal/transports/
  seneschal/modules/    built-in modules, each a sub-package with its own manifest
speaker-id/             package and image `seneschal-speaker-id`: the speaker ID service
piper/                  package and image `seneschal-piper`: Seneschal's own Piper server, vx
trainer/                package and image `seneschal-trainer`: the trainer, a companion service, v2
admin/                  Vue 3 + Vite admin panel, built into the core's static files
protocol/               Surface API schemas (JSON Schema), 0.x until the v1 release (ADR-019);
  telemetry/            the log line schema (ADR-022)
packaging/              Dockerfiles, the core's and the satellite's compose files; HA app (v2)
docs/                   this document, ADRs, module docs, integration docs, templates
```

A display client keeps its own code in its own repository and depends only on `protocol/`, at a
pinned version ([ADR-009](adr/ADR-009-display-clients-and-surface-api.md)).

### 3.5 Data and storage

([ADR-017](adr/ADR-017-storage.md))

| What                                                                           | Where                                                                                                              |
| ------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------ |
| Settings                                                                       | SQLite, validated; changed only through the admin panel and the Admin API; exported and imported as JSON (ADR-014) |
| Secrets (tokens, API keys)                                                     | SQLite, encrypted per record with the data key (section 13)                                                        |
| People, their notes and relationships, voice profiles and enrolment recordings | SQLite, encrypted per record with the data key (section 13)                                                        |
| Wake-word recordings (v2)                                                      | SQLite, encrypted per record with the data key                                                                     |
| Pairing tokens, admin accounts, sessions                                       | SQLite, hashed                                                                                                     |
| Audit log, request traces, match scores, training jobs                         | SQLite, with the retention in section 13                                                                           |
| World (`meta.json`, `world.json`, lore, calendar, bridges)                     | `world/` in the data directory                                                                                     |
| Characters (`meta.json`, `character.json`, packs, portrait, avatar)            | `characters/<id>/` in the data directory, one directory per character                                              |
| The administrator's sentences                                                  | `sentences/<locale>/*.json` in the data directory                                                                  |
| Wake-word models and reports                                                   | `wakewords/<id>/<version>/` in the data directory                                                                  |
| Utterance ledger                                                               | Memory only                                                                                                        |

- **Backups.** The panel exports one archive: a database snapshot (settings and state), characters,
  the administrator's sentences, the world and wake-word models, with secrets re-encrypted under a backup passphrase. Voice data
  (enrolment recordings, wake-word recordings, voice profiles) is left out unless the
  administrator includes it for that backup; then it is encrypted under the same passphrase.
  Restore validates the archive, then finishes at the next start, which the panel offers to do
  at once; it migrates, and keeps a safety copy that can be undone. Without voice data,
  people enrol again after a restore. Settings alone can also be exported as JSON, without
  secrets, to review them or copy them to another install (ADR-014). Home Assistant's own backups
  of the Home Assistant app (v2) leave out voice data and the key that wraps the data key
  (`backup_exclude`).
- **Snapshots.** A daily database snapshot, the last 7 kept, restores automatically after a failed
  integrity check at start.

### 3.6 Installation and updates

([ADR-020](adr/ADR-020-packaging.md))

| Route                   | For                                       | Upstream speech servers                                                                                                                                           |
| ----------------------- | ----------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Container images (v1)   | Any Docker or Podman host, amd64 or arm64 | Compose profiles start faster-whisper (CPU or CUDA, with a fast or accurate model chosen at install) or Piper beside the core; or the core uses servers elsewhere |
| Home Assistant app (v2) | Home Assistant OS installs                | Home Assistant's own Whisper and Piper apps                                                                                                                       |

There are two images, released together: `seneschal`, the core, with no ML library, and
`seneschal-speaker-id`, the speaker ID service. The compose file starts both on one host, where they
pair by themselves through a volume only they share. To run speaker ID beside the upstream STT
instead, the speaker ID service is started on that host with the core's address and a pairing token
from the panel, and the local one is removed. The Home Assistant app (v2) runs both in its one
container. The panel's setup wizard asks whether speech runs on this computer or another (the profiles of
[ADR-013](adr/ADR-013-deployment-profiles-and-hardware.md)) and finds the speech servers itself. Releases are signed;
the panel shows when a newer release is out. A Debian package and a Python package are deferred
until there is a need for them (section 15); developers run the core from a checkout with `uv`.

**Satellite deployment (v1).** A second compose file runs Linux Voice Assistant's upstream image,
pinned by digest, on any Linux host with a microphone and speaker, such as a computer that already
shows a dashboard in a room. Seneschal writes no satellite code: the file only chooses settings. It
uses host networking and a device name the administrator sets (so that Home Assistant keeps the same
device), the host's PipeWire or PulseAudio socket, WebRTC noise suppression, and listening from the
wake word on rather than after the sound that answers it, so that a request can follow in the same
breath. A setup script does the host's part on Debian: it shares the sound of the user signed in at
the screen (on a kiosk, the kiosk's user), turns on PipeWire's echo cancellation against whichever
speaker is in use, for microphones without their own audio processor, and ties the satellite to that
user's session with a systemd service, since the audio socket is replaced when the session restarts.
The satellite joins Home Assistant like any other and is then assigned characters on the **Rooms and satellites**
page. A display client with it lowers its own media while the satellite listens or speaks
(section 12). Spike S13 measures it on a computer that also plays media.

### 3.7 APIs and versioning

| Interface                      | Between                   | Transport                                    | Authentication                             | Versioning                                                        |
| ------------------------------ | ------------------------- | -------------------------------------------- | ------------------------------------------ | ----------------------------------------------------------------- |
| Wyoming (character endpoints)  | HA → core                 | TCP, Wyoming events                          | Address allow-list only                    | Wyoming's; the `wyoming` library HA uses                          |
| Wyoming (upstream STT and TTS) | Core → speech servers     | TCP, Wyoming events                          | None (LAN)                                 | As above                                                          |
| HA WebSocket API               | Core → HA                 | WebSocket                                    | Non-admin user's token                     | HA's; the core checks for Home Assistant 2027.1 or later          |
| Surface API                    | Display client → core     | WSS, JSON                                    | Pairing token                              | 0.x until the v1 release; then MAJOR.MINOR with a hello handshake |
| Companion service              | Speaker ID service → core | WSS, JSON-RPC 2.0 with binary audio frames   | Pairing token; pins the core's certificate | Internal; released together; the core refuses another version     |
| Admin API                      | Panel → core              | HTTPS, JSON                                  | Admin session                              | Private to the bundled panel                                      |
| Module API                     | Module → core (in Python) | `seneschal.api`                              | Only installed modules run                 | Internal until third-party modules are supported                  |
| Metrics and health             | Prometheus, HA → core     | HTTPS: `/metrics`, `/api/health`; `/healthz` | Monitoring token; `/healthz` none          | Metric names 0.x ([ADR-022](adr/ADR-022-observability.md))        |
| OTLP export                    | Core → collector          | HTTPS, OTLP with protobuf                    | The collector's, if any                    | OpenTelemetry's                                                   |
| Release check                  | Core → releases API       | HTTPS, JSON                                  | None                                       | The forge's; daily, on by default, can be switched off            |
| LLM (v2)                       | Core → LLM server         | HTTPS, OpenAI-compatible                     | Optional API key                           | The endpoint's                                                    |

While v1 is being built, the APIs stay at 0.x: the core and its consumer are upgraded together,
and a 0.x change may break. The Surface API reaches 1.0 with the v1 release, once v1 is feature
complete; the module API stays internal until third-party modules are supported. From 1.0 a minor
version only adds (optional fields, message types a peer may ignore); anything else is a new
major. No support period is promised for an older major: each release's notes say which majors it
accepts ([ADR-019](adr/ADR-019-api-versioning.md)).

### 3.8 Testing

([ADR-021](adr/ADR-021-testing.md)) Unit and contract tests with pytest under pyright strict;
character endpoints driven by a Wyoming client; Home Assistant end-to-end in CI against a real
Home Assistant container (2027.1 or later), with pipelines run from text and audio, fake upstream
speech servers, and a simulated Wyoming satellite for timer lists; test audio synthesised from
openly licensed voices, never recorded from people; hardware behaviour by written checklists.

## 4. Modules

### 4.1 Kinds

| Kind         | Does                                             | v1 built-ins                                                                                  | Fallback when down                                                   |
| ------------ | ------------------------------------------------ | --------------------------------------------------------------------------------------------- | -------------------------------------------------------------------- |
| `stt`        | Audio to text                                    | `wyoming` (any upstream Wyoming server)                                                       | The next upstream server in the administrator's order                |
| `tts`        | Text to audio                                    | `wyoming` (any upstream Wyoming server)                                                       | The next upstream server with the voice; then the reply is text only |
| `speaker_id` | Audio to voice embedding                         | `sherpa_onnx` (CAM++ model, companion service)                                                | Person unknown                                                       |
| `intent`     | Text to tool call                                | `templates` (hassil sentence templates)                                                       | Hand to Home Assistant's agent                                       |
| `responder`  | Outcome to reply markup in a character's voice   | `templates`                                                                                   | The built-in plain responder (neutral wording)                       |
| `skill`      | Tools that act                                   | `homeassistant`, `timers`, `display`, `clock`, `maths`, `random`, `chat`, `feedback`, `calls` | Tool reports `unavailable`; reply says so                            |
| `surface`    | Delivers replies to a client                     | `ha_satellite`, `display`                                                                     | Reply delivered as text only                                         |
| `llm` (v2)   | A local model endpoint for responders and intent | `openai_compatible` (llama.cpp server, Ollama, vLLM)                                          | Template responder and template intent                               |
| `trainer`    | Trains wake-word models (v2)                     | `microwakeword` (the trainer, best on a GPU host)                                             | Training unavailable; existing models keep working                   |

A module may be several kinds (an `llm` module that also offers a `responder`). Kinds are an open
set: a new kind needs an ADR and a version of the module API that defines it. Matching a voice
embedding against enrolled people is the core's identity service, not a module, so voice
profiles never leave the core (section 7.3). `tts.piper`, Seneschal's own Piper server with
phoneme timings, comes with avatar performances in vx (section 7.2).

### 4.2 Manifest

Each module is a Python distribution exposing an entry point in the `seneschal.modules` group.
Its manifest is a typed object (Pydantic) returned without starting the module:

| Field            | Meaning                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `id`             | Stable dotted ID, such as `core.skill.mealie`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| `version`        | The distribution's version                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| `api`            | The module API version it was written for; internal until third-party modules are supported (ADR-019)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| `kinds`          | Kinds it provides                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| `tools`          | For skills: each tool's ID, argument schema, result schema, the outcomes it can return, which arguments are somebody's own words (`verbatim`, section 6.6), and whether it needs a person (`person`: `none`, `any` or `voice`, section 7.3), only reads (`read_only`), so the pack editor may run it for real facts, ends a sound, so that "stop" reaches it first (`silences`, section 3.3), is tried only after Home Assistant (`last_resort`), has Home Assistant's agent do its work (`delegates`, section 9.1) or is for emergencies, so that nothing stops it (`always`, section 6.5) |
| `outcomes`       | Outcome keys it may produce, with their fact schemas and example facts for the pack editor (section 6.1)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `settings`       | Settings model; the admin panel builds its form from the JSON Schema. A setting of the format `module-choice` is chosen from what the running module offers (`SettingChoices`), and one of the format `module-choice-per-person` likewise for each person; with `module-choices-of-people` several are chosen, each for everyone or one person, and private or not                                                                                                                                                                                                                          |
| `secrets`        | Names of secrets it reads (values are kept encrypted in the database, never in settings)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `network`        | Hosts it may contact: fixed patterns, `{setting: url}`, `lan`. Shown in the admin panel                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| `ha`             | Home Assistant domains, actions and WebSocket commands it may use                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| `isolation`      | `in_process` or `companion`; `companion` modules run as a separate, paired service on any host (section 4.3)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| `resources`      | Expected memory, shown in the admin panel                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| `locales`        | Languages its text, sentence templates and response packs come in                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| `off_by_default` | Whether it stays off until the administrator switches it on, as for an app few homes have                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |

A manifest that fails validation, or needs a newer API, stops that module only. The admin panel
shows why. A skill may also register tools at run time when its manifest says so (`core.skill.display`
does, from its clients' declarations, section 12); they are validated like declared ones and
carry the same permission checks.

### 4.3 Hosting and supervision

- **In-process** modules (intent, responders, skills, the Wyoming STT and TTS clients) run in the
  core's event loop and must not block it. CPU-heavy work goes to a thread or a companion service.
- **Companion** modules (speaker ID in v1: anything in Seneschal's own code that loads a model, or
  that otherwise belongs outside the core's process) run as separate services, each with its own
  package and image (`seneschal-speaker-id` in v1), on the core's host or any other, such as
  beside the upstream STT on a stronger machine.
  - A companion service connects out to the core over WSS with its own pairing token, pins the
    core's certificate, and speaks JSON-RPC 2.0 with audio as binary frames, streamed as it arrives.
    On a LAN the hop adds a few milliseconds.
  - On the core's host the compose file pairs it automatically through a volume only the two
    containers share. Elsewhere the administrator starts it with the core's address and a pairing
    token from the panel, which shows both as a snippet to paste.
  - One companion service of each kind is connected at a time. It has a heartbeat and reconnects
    with backoff from 1 s to 60 s; its container restarts it if it stops. While it is disconnected
    its module is `down` and the kind's fallback applies.
  - The wire format is internal: the core and its companion services are released together, and the
    core refuses a companion service of another version, saying why in the panel.
- The LLM and the upstream speech servers are never companion services: the `llm`, `stt` and `tts`
  modules are clients of separate servers, on the core's host or any other.
- Every module reports `health: ok | degraded | down` with a reason, and can add that it has never
  been set up (`needs_setup`) or which part it waits for (`because`). The router consults
  health before choosing a module. A `down` module's fallback (section 4.1) is used and the
  admin panel shows it.
- Module isolation is a robustness boundary, not a security boundary: only modules the
  administrator installs run. Sandboxing modules, with enforced network declarations, is future
  work (section 17).

### 4.4 Replacing and removing

Several modules of one kind may be installed. Settings pick one per kind, or per character
where that makes sense (responder, tts voice, intent language), with an ordered fallback list.
Removing a module removes its tools; requests that needed them get the `unavailable` outcome,
and the intent templates it contributed go with it. The administrator can also switch a module
off on the panel's **Skills** page without removing it: it is not started, its tools and
sentences go as if it were removed, so requests for them go to Home Assistant's agent; its kind
falls back as when it is down, it reports no health, and its settings are kept for when it is
switched on again.

## 5. Characters

### 5.1 What a character is

| Part           | Contents                                                                                                                                                                                                     | Source                                    |
| -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------- |
| Identity       | Name, pronouns, short description, accent colour                                                                                                                                                             | Admin panel                               |
| Lore           | Backstory, personality, speech style, specialty, likes and dislikes, and relationships with the other characters (Markdown, `lore.md`); how it relates to each person is kept with that person (section 5.5) | Admin panel, or the administrator's files |
| Voice          | A voice on the upstream TTS servers (any Piper voice, stock or the administrator's own), its speaker and a volume                                                                                            | The TTS servers' voices                   |
| Wake words     | The phrases that call it, assigned per satellite (section 7.4)                                                                                                                                               | Stock, imported or trained models         |
| Response packs | Lines for each outcome, with variants and cues (section 6.2)                                                                                                                                                 | Admin panel, files, or packs that ship    |
| Avatar         | A portrait, expressions (more pictures, for what it is doing and for its moods), and optionally a VRM file with its expression and gesture map                                                               | Admin's files                             |
| Permissions    | Which skills and tools the character may use; defaults to all                                                                                                                                                | Admin panel                               |

A character is a directory under the data directory (`characters/<id>/`) with a `character.json`,
its `lore.md` and its other files, so that a character can be exported, shared and imported as one
archive. The archive names the character's voice but does not contain it: voices live on the TTS
servers, and Piper's server downloads stock voices by name.

**Permissions** name what a character may not use: whole skills, or single tools. Anything not
named is allowed, so a skill added later is allowed too. A request that needs a denied skill or
tool gets the core outcome `core.character.not_permitted`, with the `tool`, its `skill`, and `others`:
the names of the other characters that may use it, so a pack can send the person to one of them
("That's one for the Cook"). Denying `core.ha.delegate` keeps the character from passing to Home
Assistant whatever Seneschal has no sentence for, so it can no longer control the house through
Home Assistant's own handling either.

**Archives** are zip files of the character's folder, which holds `meta.json`, `character.json`,
`lore.md`, an optional `LICENCE`, `packs/<locale>.json` and its pictures
([ADR-024](adr/ADR-024-character-folders-and-archives.md)). `meta.json` carries the
`schema_version`, which says how the files are laid out, never what they say, and optional credits:
`author`, `url` and the character's own `version`. A folder or archive without `meta.json` has
schema version 1; an older one is migrated as it is read, a newer one refused. Structured data is
plain JSON; prose is in files of its own, so ordinary tools can read, check and format it: `lore.md`
is Markdown, and `LICENCE` the plain-text terms the character is shared under
([ADR-025](adr/ADR-025-worlds.md)). The archive leaves out the port, which belongs to the install,
and files Seneschal makes for itself, such as the cached fallback audio. Import reads only those
files, within size limits, and shows what the archive holds before anything changes: its credits and
licence, its voice and whether a speech server offers it, its packs, and any pack that would not
load, which stops the import. When a character with the same ID exists, the administrator adds the
archive as a new character (a new ID, port and, if needed, name) or replaces that character, which
keeps its port so Home Assistant's setup stays valid, and takes the archive's packs in place of its
own. No two characters share a name, since Home Assistant tells them apart by it. Seneschal ships the cast of its world, Veilhaven: Isabeau, Peregrine, Bramblewick, Verity and
Tumbletoe, each with lore, English packs, a portrait (CC BY 4.0) and a stock Piper voice. Isabeau is the
default character, created at the first start; the panel offers the others to add. A portrait is
`portrait.webp` in the character's folder and archive, at most 1 MiB.

**Expressions** are more pictures of the character, each optional, which a display shows in place of the
portrait ([ADR-031](adr/ADR-031-mood-and-state-portraits.md)). Each is `portraits/<name>.webp`, as large as
the portrait may be, and its name says what it is for: a state of the assistant (`idle`, `listening`,
`thinking` or `speaking`, section 11), or a mood, which is the name of a cue in the character's lines
(section 6.3). A character has at most 16, and none without a portrait.

### 5.2 Several characters

Characters are independent personas sharing one household: same tools, same people, same rooms. They
share one world (section 5.5) and may refer to each other through their lore. One character per
satellite request: the wake word decides who answers. A character can be limited to some rooms (a
children's character only in their rooms) by assigning its wake word only to those satellites.

### 5.3 Characters as pipelines

([ADR-004](adr/ADR-004-characters-as-pipelines.md))

Each character has its own **endpoint**: a Wyoming service on its own port offering
speech-to-text, text-to-speech and a conversation agent, announced on the LAN as "Seneschal –
<name>". Home Assistant discovers it and, once an HA administrator confirms, adds one Wyoming
entry with three entities. Each character is then one Assist pipeline:

| Pipeline setting                 | Value                                                                      |
| -------------------------------- | -------------------------------------------------------------------------- |
| Speech-to-text                   | The character endpoint's speech-to-text entity                             |
| Conversation agent               | The character endpoint's conversation entity                               |
| Text-to-speech                   | The character endpoint's text-to-speech entity, with the character's voice |
| Prefer handling commands locally | Off; required (below)                                                      |

- **Creating pipelines.** Creating a pipeline needs a Home Assistant administrator. The panel's
  **Set up in Home Assistant** asks an HA administrator to sign in once, and with that sign-in
  adds each character's Wyoming entry that HA lacks (confirming HA's discovery of it, or through
  HA's manual Wyoming flow at an address the administrator gives; for the Home Assistant app,
  always the latter: ADR-020), creates or updates the characters' pipelines, makes the calendar for alarms and reminders where
  that is asked for, and revokes and discards the token. It updates only the pipelines it created, and never changes or deletes
  another: a character whose only pipeline was made by hand gets one of Seneschal's beside it.
  The same steps can be done by hand from the instructions the panel shows.
- **Prefer handling commands locally must be off.** It is a setup requirement, not an option:
  **Set up in Home Assistant** creates every character's pipeline with it off, and the manual steps
  say so. If someone switches it on, Home Assistant answers the commands its own sentences match
  before the character sees them, in HA's words (spoken in the character's voice) or with HA's
  short chime when every target is in the satellite's area. For those requests Seneschal has no
  person, no trace, no asking back (section 6.5) and no say in the wording, and HA's sentences win
  over Seneschal's. Requests HA's sentences do not match still reach the character. The core
  reads each character's pipeline settings, which a non-admin user may do (spike S14), and, while it
  cannot read them, notices transcripts that never reach the character's agent; either way the panel and the health
  summary show that character's pipeline as misconfigured (section 14.2)
  ([the HA document](integrations/home-assistant.md)).
- **Assigning characters to satellites.** Since HA 2025.10 a satellite has two wake words, each
  with its own assistant (pipeline), so two characters can share a satellite. The panel's
  **Rooms and satellites** page sets both on ESPHome-protocol satellites (Voice PE, other ESPHome devices,
  Linux Voice Assistant) through their own Home Assistant select entities, which needs no
  administrator. Other satellites are set in Home Assistant.
- **Why an endpoint per character.** Home Assistant's Wyoming conversation agent serves one agent
  per Wyoming entry, and speech-to-text that arrives on a character's port narrows the utterance
  ledger to that character.

### 5.4 Before and after an LLM

| Concern         | Without an LLM (v1)                                                                                  | With an LLM (v2)                                                                     |
| --------------- | ---------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| Understanding   | Sentence templates, then HA's built-in agent                                                         | Templates first (fast, exact); the LLM with tools for the rest                       |
| Wording         | Response packs filled from outcome facts                                                             | The LLM writes from the outcome, lore and recent conversation; packs become examples |
| Small talk      | `core.skill.chat`: greetings, thanks, "who are you" and the administrator's own, in the pack's words | Free conversation within the character's lore                                        |
| Expression cues | Written into the packs                                                                               | Asked for in the prompt, validated against the character's cue list                  |
| Failure         | —                                                                                                    | Timeout or error falls back to packs within a deadline (default 2.5 s)               |

The contracts between them (outcomes, tools, reply markup) do not change, which is what makes
the upgrade a module swap.

### 5.5 Worlds

([ADR-025](adr/ADR-025-worlds.md))

Every character belongs to one **world**, the install's, kept in `world/` in the data directory:
`meta.json` (as for characters, ADR-024), `world.json`, `lore.md`, `calendar.json`,
`bridges.json` and an optional `LICENCE`. A world holds nothing about the real household, so it
exports and imports as a zip archive like a character. Seneschal ships a default world, a manor
house in a fantasy kingdom whose magic is technology in a simulation the characters know they are
playing in; the administrator can edit or replace it.

- **Lore** (`lore.md`): the setting, its peoples and its tone, shared by every character. A
  character's own `lore.md` holds what is its own: its backstory, specialty and personality, and
  its relationships with the other characters. Read by the LLM (v2).
- **Calendar**: real days (holidays, household dates) and world events (a simple background story,
  with arcs over a span of days), each dated by a rule: a fixed day, the nth or last weekday of a
  month, a day relative to Easter, or one dated day, with an optional length and weekend
  substitute. The state on any date follows from the rules, so the story repeats each year and
  nothing is stored. The household's holidays come from a Home Assistant calendar the world names,
  such as the Holiday integration's, read once a day; the administrator adds other days and events
  by the rules.
- **Bridges**: real facts mapped to world facts, as data: the weather from a Home Assistant
  `weather` entity the administrator chooses, the season (in the home's hemisphere, from Home
  Assistant's latitude unless a setting names one), the time of day, the real days, and where the
  sun is and the moon's phase from the HA entities the bridges name (Sun and Moon integrations).
  A missing entity gives no facts and breaks nothing.
- Each request's context carries `world`: today's real days, world events, arcs and bridged
  facts, and the next sunrise and sunset from HA's Sun integration while it reports them, which response packs use from v1 and the LLM from v2.
- **Person notes**: what every character knows about a person, such as their likes and dislikes.
  **Relationships**: how one character relates to one person, kept per character and person. Both
  are personal information, kept with the person, encrypted, and never in archives, logs or
  telemetry (v2, for the LLM).
- **Memory** (vx): one store; each memory is shared by every character or held by the one that
  formed it, concerns the world or the household, and names the people it is about, with their
  consent.
- **Guardrails** (v2): per topic, `allow`, `facts_only`, `refer` (to a parent, a doctor, a faith
  leader) or `decline`; shipped defaults, every rule changeable by the administrator for the
  household or per character; enforced in the LLM's instructions and by checking each reply, which
  a pack line replaces if it fails. Shipped rules stay neutral on faith; a household that wants
  advice shaped by its own (for example, Christian teaching, with doctrine questions referred to
  Scripture or a pastor) adds that as a rule of its own.

## 6. Replies

### 6.1 Outcomes

A tool returns an outcome: a key and typed facts.

```python
class Outcome(BaseModel):
    key: str                 # "core.timer.started", "core.ha.done", "core.error.no_such_device"
    facts: dict[str, Fact]   # typed values: durations, rooms, entity names, counts
    severity: Literal["info", "warning", "error"] = "info"
    speakable: bool = True   # False for outcomes a display shows instead (a recipe opened)
```

Outcome keys and fact types are declared by the module that produces them (section 4.2). Every key of
Seneschal's own begins with `core.`, as do the IDs of its modules (`core.skill.timers`) and tools
(`core.clock.time`). Any other begins with the name of whoever made it, such as `skyhold.not_allowed` for
a display client's (section 12), so that no two can meet in one. Facts
are typed so that each responder formats them properly in the request's locale: a
`Duration` reads "five and a half minutes" in en-GB, an `Instant` reads relative to now.
Date and time arithmetic uses `whenever` ([ADR-002](adr/ADR-002-python-strictly-typed.md)).

### 6.2 Response packs

A response pack is a JSON file per character and locale (`packs/<locale>.json`): for each
outcome key, a list of variants with optional conditions and weights.

```json
{
	"core.timer.started": [
		{
			"when": "facts.room == context.room",
			"say": "[nod] {duration} on the clock. I'll call you."
		},
		{
			"when": "facts.room != context.room",
			"say": "Done. {duration} in the {room}, and it will ring there."
		},
		{
			"say": [
				"[smile] Very good. {duration}, starting now.",
				"{duration} on the clock."
			]
		}
	],
	"core.error.no_such_device": [
		{
			"say": "[puzzled] I can't find {thing}, I'm afraid. Is it called something else?"
		}
	]
}
```

- Conditions use a small, safe expression language over `facts`, `context` and `person` (no
  code execution).
- Variants are chosen at random with weights, avoiding the last few used for that outcome.
- `say` may be one line or a list of lines. A list is shorthand for several variants that share
  the same `when` and `weight`: each line counts as one variant with that weight. Packs are
  expanded when they load, so choosing a line costs the same either way.
- A missing outcome key falls back to its parent key's lines (`core.ha.error.timeout` to
  `core.ha.error`), then to the plain responder's line. The character's `_default` line stands only for
  a plain "Done.".
- The admin panel edits packs with a preview that renders any outcome with sample facts in the
  character's voice.

### 6.3 Reply markup

Responders produce reply markup: text with inline cues in square brackets.

| Cue                                  | Meaning                                                                                        |
| ------------------------------------ | ---------------------------------------------------------------------------------------------- |
| `[smile]`, `[puzzled]`, `[sad]`, …   | Expression: the character's picture for that mood (section 5.1), or from vx its expression map |
| `[gesture:bow]`, `[gesture:wave]`, … | Gesture, from the character's gesture map                                                      |
| `[look:display]`                     | Gaze target on avatar surfaces                                                                 |

Unknown cues are dropped and logged. The first cue in a reply that the character has a picture for is the
reply's mood, which displays show while it is spoken (section 11). The core parses markup once into a reply object (text plus
cues on character offsets), and each surface renders it (section 10.2). Text sent to HA, to text
surfaces and to TTS never contains cues ([ADR-005](adr/ADR-005-responders-and-reply-markup.md)).
Pauses are written as punctuation (a comma, a full stop, an ellipsis), which the voice already
speaks as a pause; a pause of a set length would need the speech cache (vx, section 6.4).

### 6.4 Speech

In v1 a reply's speech is synthesised when Home Assistant asks for it. The pipeline's
text-to-speech step sends the plain text to the character's endpoint, and `core.tts.wyoming` asks the
first upstream TTS server that has the character's voice, streaming the audio back (section 7.2).

- **Home Assistant's TTS cache.** HA keeps synthesised audio, keyed by the text, the language,
  the voice options and the engine, and replays it for the same text without asking the endpoint
  again. Its cached files do not expire. So when a character's voice or volume changes, the core
  calls `tts.clear_cache`, which a non-admin user may call, so that HA does not replay old audio
  in the old voice ([the HA document](integrations/home-assistant.md)).
- **Substitute voice.** A reply is always spoken in words if any voice can speak it. When no
  server can speak in the character's voice, because none has it or those that do are failing, the
  reply is spoken in another voice installed on a server that answers. It must speak the
  character's language. Voices that no other character uses come first, then those of the
  character's region, and the choice stays the same from one reply to the next. The health summary
  names the missing voice and its substitute. The panel's voice preview and voice check never use
  a substitute, since they test the voice itself.
- **Fallback line.** While a character can be heard, the core pre-renders its
  `core.voice.unavailable` line ("Sorry, I've lost my voice for a moment"), written by its responder
  like any other line, and keeps the audio with the character as WAV. It renders again whenever
  the voice, speaker or volume changes. A line rendered in a substitute voice is replaced once the
  character's own voice can speak. When no upstream TTS server can speak at all, the endpoint
  returns that audio instead of failing, so the satellite still says something; it returns a short
  chime the project ships only when no voice for the character's language has yet been available.
- **After either.** HA caches the substitute's speech and the fallback audio under the reply's
  text, so once a server speaks in the character's voice again the core calls `tts.clear_cache`.
- **Speech at reply time (vx).** Avatar performances need each phoneme's timing, which only the
  synthesiser knows, and HA asks for speech with nothing but the text and the voice, after the
  conversation step has finished. So with performances the core synthesises the speech itself as
  soon as the reply is written, through Seneschal's own Piper server, keeps it with its timings
  in a **speech cache**, serves it when HA asks, and builds the performance from the same timings
  ([ADR-016](adr/ADR-016-speech-at-reply-time.md)).

### 6.5 Asking back

When a tool needs something the request context lacks and the household can supply in a word, the
core asks for it instead of failing: a room (section 8) or the person (section 7.3). A tool may
also ask the person to choose between a few things it names, such as which of two displays, or
which of the recipes on one (section 12): its outcome carries the choices and the argument the answer
fills.

- The core returns a question outcome (`core.ask.room`, `core.ask.person`, or `core.ask.person_between` with the
  two closest people as facts), which the character's responder words like any other line, and
  answers with `continue_conversation` so that the satellite keeps listening. A tool returns one of the first two
  itself when only it can tell that a room or a person is needed: "my list" is somebody's own only in a home where
  people have lists.
- The tool call and its arguments wait in memory as the satellite's **pending question**, for
  30 seconds and one turn, with the other tools the request matched: the answer may be for one of
  those, such as the other display's. One question at a time per satellite. An answer may bring
  another: which display, then which of the recipes on it. Other requests may follow an answer, or wait for
  it (section 6.6).
- The next turn in that conversation is first matched against the answer's sentences ("the
  kitchen"; "Sam", "it's Sam"; "the hall one"). A choice may also be answered with its place ("the
  second one", "the second video") or with a part of its name that no other has, and with a few words
  before it ("no, just the hall one"). A valid answer fills in the value and the
  request goes on. Anything else
  drops the pending question and is routed as a new request, so a different request just works. A wrong answer ("the attic", a name not enrolled) gets the tool's usual
  error.
- **A question of yes or no** ("Shall I tell everyone at home that you need help?", `core.skill.calls`):
  "yes", "please do" and the like fill in the value the question gives for them, and "no", "I'm fine" and the
  like end it as "never mind" does. It may offer choices beside that.
- **A question whose answer is any words** ("What should I have done?", `core.skill.feedback`) takes the
  next turn as it was heard and does nothing else with it. "Never mind" still ends it. Where the tool asked
  for something in particular, such as how long a timer is to run (`core.skill.timers`), it declines words
  that do not say so, and they are a request of their own.
- **A call for help is never an answer.** Requests for a tool marked `always` (`core.calls.alert`,
  `core.calls.cancel_alert`, `core.calls.emergency`) are looked for first, so that neither a waiting question,
  the character's permissions nor what a tool needs of a person can keep them from running. Such a
  tool may decline, as "cancel" does with nothing to cancel, and the request goes on as usual. It may also
  ask something itself.
- **Anyone can end a sound.** The character's permissions, and what a tool needs of a person, do not hold up a
  tool that ends one (`silences`: `core.sound.silence`, `core.timers.silence`). Words that end one do so even
  while a question waits for any words.
- Text requests from HA's chat are asked the same way; HA keeps the conversation open.
- **What was just done** can be taken back where the tool that did it can: "cancel that", "stop that" and
  "cancel", until a minute after a timer was started, cancel that timer (section 10.1) rather than the
  conversation. "It" and "the other one" are so for what the last reply was about.
- **Ending a conversation.** "Never mind", "forget it" and the like end it at any time: nothing is
  done, the character says so in a word (`core.ask.cancelled`) and stops listening. While the character is
  listening for more, whether after a question or not, "stop", "cancel", "no thanks" and "that's all"
  do too; at any other time those are ordinary requests, since "stop" may be for the music. It works
  while Home Assistant is unreachable, and for every tool that asks something. In enrolment through
  a satellite (section 7.3) it ends the enrolment and keeps nothing. A phrase of the administrator's
  own can mean "never mind" (section 9.1). While an alarm sounds, "stop" ends that and the
  conversation (section 3.3). At the end of a request, "never mind" takes it back before anything is done
  ("turn off the lights, oh, never mind"), and "and that's all" ends the conversation once it is answered.
- **Saying it again.** "Say that again", "what did you say?", "I didn't catch that" or just "what?" repeats
  the character's last reply on that satellite or in that chat, word for word, until five minutes after
  it was last said. A question in it waits for its answer again. What was said there without being asked for,
  such as a message from another room, is repeated the same way, to anyone. Home Assistant is not asked. A reply
  from a tool that needs to know who is speaking (section 7.3) is repeated only to that person. With
  nothing to repeat, a display may read out the step of the recipe it has open; otherwise the character
  says that it has said nothing lately (`core.ask.nothing_again`). "Read that again" is for that step
  first, unless the last reply asked something or was about the recipe too, such as its ingredients. A
  phrase of the administrator's own can mean any of this.
- **Listening for more** ([ADR-033](adr/ADR-033-listening-for-more.md)). After a reply that asks nothing a
  satellite may listen again, so that the next request needs no wake word. The **Rooms and satellites** page sets
  this for each satellite: automatic, always or never. Automatic is only where the satellite's own
  display, connected now, can end the wait (section 12), and only while no media player of the
  satellite's or in its room plays: Home Assistant gives a person up to 15 seconds to begin, with the
  satellite's music turned down.
  - **When it does not.** Once a conversation is over; after thanks, praise, good wishes and goodbyes;
    after a request about what is playing or how loud, and once a sound was ended (`Outcome.ends`);
    and after a failure, since the next request would fail too.
  - **What nothing takes** then was said to someone else: what nobody understands, a question that nothing
    here answers, and "carry on" or "next" with nothing playing or open. The character says nothing
    (`core.conversation.overheard`), a display takes the words away, and nobody can report them. It
    answers as usual when it was called by name. After "I didn't follow that" the satellite listens
    once more, and whatever is said then gets an answer.
  - **After the wake word, or not.** Home Assistant sends both alike. The satellite's states tell them
    apart: once it has said a reply after which it was told to listen, it is listening again by itself;
    when nobody speaks it becomes idle, and from then on only its wake word makes it listen.
  - **Names.** The satellite's wake words, which people say again out of habit, are dropped from before a
    request, or from after it when set apart, as the character's name is. A name and nothing else is answered by asking what is wanted
    (`core.ask.called`).

### 6.6 Several requests in one sentence

People say what they want done in one breath: "turn off the lights and play some jazz", "cancel the eggs
timer and set one for the rice for ten minutes". The core takes such a sentence apart, up to six requests,
and answers each as if it had been said alone, in the order they were said.

- **Only when all of it is understood.** A sentence may be cut at "and", "then", "also", a comma or the end of
  a sentence. Each part must be for one of Seneschal's tools or for Home Assistant, or be small talk; one that
  is only polite, a name or a reason is passed over. When a part is not understood, all of it is answered as one
  request, as if it had not been cut. Finding out runs nothing.
- **What a part leaves out** is in the one before it: what to do ("turn off the music and the lights"), what it
  is about ("a timer for five minutes and one for ten", "a ten minute one for the rice"), what a number
  counts ("a five and a ten minute timer") or what is asked of another time or place ("is it raining here and in
  Leeds?").
- **"And" is also in names, numbers and messages.** What one tool takes for one request stays one, so "an hour
  and ten minutes", "five and six" and "Simon and Garfunkel" are not cut. A name that could be anything, such as
  a song's, ends where another request or a new sentence begins. Somebody's own words do not (`verbatim`,
  section 4.2): "tell everyone that dinner is ready and to wash their hands" is one message.
- **What asks for nothing counts for the request beside it.** A reason does, with the room that it names: "it's
  dark in the kitchen, turn on the lights and play some jazz". A time, a condition or the beginning of
  something, set apart, belongs to what comes after it: "in half an hour, turn off the lights", "should I, open
  the door". A statement or a question about somebody is not cut: nobody is asked for anything in "the kids want
  to play some jazz and open the door".
- **What says the same twice is one request.** "We're out of milk" asks for milk by itself, and in "we're out of milk,
  add it to the shopping list" it only says why.
- **What stands before a second place or list is for that one:** the bread and the jam in "add milk to the shopping
  list and bread and jam to the packing list".
- **"Can I" asks leave** for each request after it, until "you" or a new sentence. No door or lock is moved for
  that (section 9.1), whatever else is done.
- **What is all for Home Assistant** goes to its skill whole, which knows what those parts leave to each other
  ("the kitchen and hall lights", section 9.1). A sentence that an administrator wrote in Home Assistant is
  always one request.
- **One reply** says what came of each, in order. What failed in the same way is said once.
- **One question at a time.** The first request that asks something is answered for last, and any others that
  do wait for their turn. A room given as the answer is used for every request of that sentence that lacks one,
  and nobody is asked twice who they are.
- **An answer may have requests after it:** "ten minutes, and turn off the lights". So may a "yes" to whether
  help is wanted.
- **An emergency comes first,** wherever in the sentence it is. What is understood of the rest is done after it,
  and nothing is said of what is not.
- **"Them"** is what the requests of one sentence were about together. They, and the answer to what one of them
  asked, share a turn of the conversation (`RequestContext.turn`), by which a skill knows: timers that were set
  together are cancelled, changed and brought back together (section 10.1).
- **How it is, beside a request, is the reason for it:** "it's too dark in here, turn on the lights" turns them on. Alone
  it may be a request (`core.skill.devices`).

A correction in the same breath ("play some jazz, no, some rock") is not followed, nor is "but" or "or", which
change what is wanted. English, like v1.

## 7. Voice

### 7.1 Speech-to-text

`core.stt.wyoming` forwards each request's audio to an upstream Wyoming speech-to-text server and
copies it to speaker ID. The administrator lists servers in order; the next one is used when one
is down.

| Profile ([ADR-013](adr/ADR-013-deployment-profiles-and-hardware.md)) | Upstream                                                                                                                                                                       |
| -------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Reference: a Raspberry Pi 5 or a small amd64 host                    | faster-whisper with a small English model (int8) on the same host                                                                                                              |
| With a GPU host                                                      | faster-whisper with a larger model on the GPU host, and the local one as the fallback                                                                                          |
| A Raspberry Pi 4 core                                                | faster-whisper on another host (a GPU or amd64 host, or Home Assistant's own Whisper app on the Home Assistant host); or on the Pi 4 itself with the `fast` model, much slower |

Every profile assumes a free-speech upstream: template wildcards, free-text display commands
("open the pancake recipe"), free-form maths and the v2 LLM depend on it. Closed-vocabulary
recognisers such as Speech-to-Phrase are not supported: they hear only the phrases they were
built for, so Seneschal's own sentences would go unheard, and anything else gives an empty
transcript. Settings that only the upstream server has (model, beam size, initial prompt) are
set on that server.

### 7.2 Text-to-speech

`core.tts.wyoming` asks an upstream Wyoming text-to-speech server for each reply's speech. The
administrator lists servers in order, such as Piper on a GPU or amd64 host first and Piper on the
core's host, or Home Assistant's Piper app, as the fallback; a server without the character's
voice is skipped, unless no server can speak in that voice and a substitute is needed
(section 6.4).

- Each character names a voice and, for a voice with several speakers, a speaker. Voices are
  installed on the servers: Piper's Wyoming server downloads stock voices by name, and the
  administrator copies their own voice files to it.
- The core applies the character's volume to the audio. The speaking rate and other synthesis
  settings belong to the server and apply to every character using it, so a character that needs
  another rate uses a server instance of its own.
- `tts.piper` (vx) is Seneschal's own Piper server for avatar performances. It speaks Wyoming and
  also returns each phoneme's timing, and it runs wherever Piper runs: on the core's host or any
  other (section 6.4).

### 7.3 Who is speaking

`core.speaker_id.sherpa_onnx` embeds each utterance's audio in the speaker ID service with sherpa-onnx
and a CAM++ speaker model, after trimming silence, from the copy the speech-to-text path takes (no
second stream). The core's identity service matches the embedding by cosine similarity against each
enrolled person's voice profile (a centroid), with an acceptance threshold and a margin over the
second-best person, both configurable. A match below either is `unknown`. Voice profiles stay in the
core; companion services keep nothing between requests. When the speaker ID service runs on another
host, only each request's audio and its embedding cross the network, over TLS.

Home Assistant's speech-to-text call and its later conversation call are separate and carry no
shared identifier (Wyoming's speech-to-text request has no device or satellite). The
**utterance ledger** joins them ([ADR-006](adr/ADR-006-speaker-identification.md)):

1. The speech-to-text path records `(character endpoint, normalised transcript, time, person)` as
   soon as the transcript is known, with the person pending until the embedding is matched, and
   keeps it for 30 seconds.
2. The conversation request arrives on the same endpoint with its text and device, a few
   milliseconds after the transcript (spike S2).
3. The core matches the normalised text to that endpoint's entries from the last 30 seconds,
   waiting up to 300 ms for a pending person. Exactly one match gives the person, and the entry
   is removed, so that a repeated request is not ambiguous. None or several give `unknown`.

A follow-up in the same conversation (after `continue_conversation`) keeps the person already
matched unless a confident match to a different person replaces it, because short replies such as
"yes" or "the kitchen" give weak embeddings.

Home Assistant's audio agents (merged into its development branch in December 2026) would hand
the conversation agent the audio itself, with the device, and remove the ledger; adopting them
needs a custom integration (section 17).

**Enrolment.** In the admin panel, a person records a few prompted sentences, preferably by
talking to a chosen satellite while enrolment mode is on (then the audio arrives through
speech-to-text and is labelled, through the same microphone and audio processing as their
requests), or in the browser. From v2, recordings of wake words count too, so one session can
collect both (section 7.4). People can be re-enrolled, and the panel shows each person's match
scores from recent requests (scores only, never audio) to tune thresholds. Enrolling a person
marked as a child needs an adult administrator's confirmation.

**Saying who you are.** A person may say who they are, in a request ("log my weight, it's Sam")
or in answer to a question. The intent templates accept "it's", "this is" or "I'm" with an
enrolled person's name (or an alias) around any sentence, in each locale. A **claimed person**:

- is refused when the voice confidently matches a different person: the character says so
  (`core.person.claim_refused`), and the request runs for the matched person;
- is accepted when the voice is `unknown`, between two people, or the speaker ID service is down;
- applies to that request and its follow-ups (`continue_conversation`), like a voice match;
- is recorded in the request's trace as claimed, not matched, and never feeds a voice profile.

**Use.** The person is context: responders address them by name, skills choose their calendar or
their fitness account. Each tool declares what it needs (section 4.2):

| `person`         | Meaning                                                                                                                                                  |
| ---------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `none` (default) | Runs for anyone; the person, if known, only shapes the wording                                                                                           |
| `any`            | Needs a person, matched or claimed. With none, the core asks: "Is that Sam or Alex?" between two close matches, otherwise "Who's asking?" (section 6.5)  |
| `voice`          | Needs a voice match; a claim is not enough. For tools that read someone's private data, where the household wants that. With none, `core.person.unknown` |

A tool that needs a person gets `core.person.unknown` (`unknown_person` in ADR-006) when none is known
after asking, or `core.person.voice_unavailable` for a `voice` tool while the speaker ID service is
down. The administrator can change any tool's `person` setting. Neither a voice match nor a claimed name
authorises anything: `voice` only makes a person harder to impersonate by accident or in fun
(section 13).

### 7.4 Wake words

([ADR-011](adr/ADR-011-wake-word-training.md))

Wake word detection runs on the satellites: microWakeWord on ESPHome devices such as the Voice
PE, and microWakeWord or openWakeWord in Linux Voice Assistant. Seneschal lets the administrator
change them three ways:

1. **Assign (v1).** The **Rooms and satellites** page shows each satellite's available wake words and sets its
   wake word 1 and 2 and the character that answers each (section 5.3).
2. **Import (v2).** The administrator adds existing microWakeWord models (a model file and its
   JSON manifest), checked before they are offered.
3. **Train (v2).** For a character's own phrase: household members record it 10 to 30 times each
   in the panel (or the enrolment session); negative recordings of the room, the TV and
   similar-sounding phrases are optional. A training job goes to the queue; a trainer on
   any machine (a GPU is faster) pulls it, generates synthetic positives and similar-sounding
   negatives with Piper voices, mixes in the recordings with augmentation, trains a
   microWakeWord model, evaluates false accepts per hour on held-out negatives and false rejects
   on held-out household recordings, and uploads the model and its training report.
   - **Training data.** Seneschal provides the means to train and includes no outside data. Any
     background noise, music or other speech mixed in to make a model more robust is the
     administrator's own, under licences they accept; the trainer works without it, with weaker
     models, and the training report lists what was used.
   - **Approval.** A trained model stays in the panel until the administrator has read its training
     report (false wakes per hour, missed phrases, data used) and approves it. Only approved
     models are offered to the household's satellites; nothing leaves the house.
   - Recording phrases in the panel arrives with training in v2, so that no recordings are kept
     before they have a use.

Imported and trained models reach satellites through Home Assistant (v2), each step opt-in per
satellite and confirmed by the administrator:

- **Without new firmware**, by placing the model in Home Assistant's `custom_wake_words/`
  folder, which HA offers to ESPHome-protocol satellites for download. The Home Assistant app
  writes the files there; other installs show the files and the folder to copy them to. HA reads
  the folder only when it starts, and only an HA administrator may restart it: the panel offers
  **Restart Home Assistant**, which the administrator confirms and signs in for, or the
  administrator restarts HA later. Linux Voice Assistant downloads the model when its wake word
  is selected; spike S3 checks Voice PE firmware.
- **By firmware through ESPHome Device Builder**, which builds each device's firmware from its
  configuration: the core serves approved models at stable, versioned URLs with the JSON
  manifest ESPHome expects, a generated package file per satellite includes them, the
  administrator adds that package to the device's configuration once, and each later approval
  offers **Install**, which presses the device's firmware update entity. Seneschal never edits a
  device's own configuration.
- **By hand**, with the URLs and configuration snippet the panel shows, for any other setup.

The panel warns about phrases that are short (under three syllables), common in speech, or close
to another character's. A satellite may send the wake word's audio to Home Assistant ahead of
the command, for a second check on the server; Home Assistant checks nothing with it yet, so
custom wake words work as stock ones do ([the HA document](integrations/home-assistant.md)).

## 8. Rooms and devices

- **Room = HA area** of the device that sent the request (the device ID in the conversation
  request's context), or of its entity when the device has no area. The core reads HA's device,
  area and floor registries over the WebSocket API and follows changes.
- A device without an area gives no room. A tool needing one asks ("which room?" in character),
  keeps listening for the answer, and runs when it comes (section 6.5).
- Text requests from the HA app carry no satellite, so no room unless the request names one.
- The admin panel's **Rooms and satellites** page lists every satellite with its room, its wake words and the
  characters answering them, whether it listens for more after a reply (section 6.5), any display
  client paired to it, and its surface capabilities. It can override the room for a device without
  changing HA. An override applies to Seneschal's own tools only: requests delegated to Home Assistant
  use HA's area, so fixing the area in HA is better where possible.
- **Quiet times.** The administrator can set, for each room, when nothing is said in it that nobody
  there asked for, such as a message from another room or a timer that rings everywhere. They are the core's,
  which any module asks before it speaks somewhere unasked. An alert (section 9.2) is heard all the same, and
  so is a timer that was set to ring in that very room.
- Seneschal never infers location from anything else ([ADR-007](adr/ADR-007-room-from-device.md)).
  A request may name a room ("in the kitchen"), which is an argument, not a location of the
  speaker.

## 9. Skills

### 9.1 Home Assistant

`core.skill.homeassistant` has two paths:

1. **Delegation.** Text that no tool matches, or that those it matches pass on, goes to HA's
   built-in agent through the WebSocket command `conversation/process`, with `agent_id: conversation.home_assistant`, the
   language, and the request's device ID and satellite ID, so HA's own sentence matching, entity
   exposure and area and floor awareness apply. HA's response type, targets and speech
   come back and become an outcome (`core.ha.done.*`, `core.ha.query_answer`, `core.ha.no_match`, `core.ha.error.*`)
   so the character can reword it. Seneschal also asks HA which action it understood
   ([ADR-026](adr/ADR-026-wording-home-assistant-results.md)), so a pack has lines for each
   (`core.ha.done.turned_on`). If an outcome cannot be built, the character says HA's speech
   through its plain line. What another tool understood but passed on is put in words HA has, where
   it would not know those that were said, or would take them for something else: "volume five" for 5
   percent, "next step" for the next track. A tool may also ask HA's agent itself in such words
   (`delegates`), as those for timers do (section 10.1). A sentence the administrator wrote in HA comes
   before either.
   HA is never left to guess. Where none of its sentences fits a request in English, it passes over words
   that it does not know and acts on the rest, so that "don't unlock the front door" unlocks it. A request
   with such a word is recognised first, which runs nothing. It is sent only if one of HA's sentences covers
   all of it, in HA's own words or one part at a time if need be, or if every word is known or in the name of
   something in the home. Of any other, the character says why nothing was done: a time of day, "when",
   "except" and the like are not HA's agent's to follow.
   Each delegated conversation gets a conversation ID of Seneschal's own,
   because Home Assistant lets only the user who started a conversation continue it. The core
   keeps it for each pair of character endpoint and pipeline conversation ID: a satellite keeps
   one conversation ID across wake words until it has been idle for 5 minutes, and both of its
   characters share it. Within one ID, HA resolves "it" and "that" to the devices of earlier
   requests ("turn it off"). Seneschal's IDs are not ULIDs, which HA replaces when it does not
   know them. HA's own agent never asks for a follow-up (spike S2).
2. **Direct tools** for things the built-in agent does not do and other skills need
   (`core.ha.call_service` limited to what the administrator's list of patterns allows,
   `core.ha.announce` on satellites, `core.ha.state`).

**Phrases.** The administrator can give a phrase of their own a meaning, on the panel's **Phrases**
page: "make it cosy" is treated as "activate the cosy scene". The core swaps the request for its
meaning before it is matched, after any claim ("it's Sam, …") is taken from it, so the meaning runs
one of Seneschal's own tools or is delegated, with the same permissions and wording as if someone had
said it. `{name}` in a phrase stands for any words, which go where the meaning has `{name}`. The
phrase with the fewest placeholders, then the most letters, wins; a meaning is not looked up among
the phrases again. Phrases are for every character, and are a settings section, `phrases`. They
work only for requests that reach a character, and an automation's sentence comes first. The page
also shows what HA's own agent understands: examples, and every sentence of the
`home-assistant-intents` package HA uses. HA lets only an administrator list an automation's
sentences, and has no command that lists those in `custom_sentences` files, so neither is listed;
trying a request shows what HA would be asked, and what it makes of that, whichever of them it matches, or
why it would not be asked. Of several in one sentence it shows each. It runs nothing.

Home Assistant does not limit a non-admin user to some entities, so the limits are Seneschal's:
delegated requests reach only entities exposed to Assist, and direct tools are limited by a list
of patterns the administrator can change (section 13).

### 9.2 Built-in skills (v1)

| Skill                       | Tools (examples)                                                                                                                                                                                                                                      |
| --------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `core.skill.timers`         | `start` (in another room too), `cancel`, `pause`, `resume`, `change`, `left`: as people say it, for the timer they mean, done by HA; `ring` (where a running timer rings), `silence` (section 10.1)                                                   |
| `core.skill.display`        | The commands each display client declares, and `accept_offer` (section 12)                                                                                                                                                                            |
| `core.skill.clock`          | `time`, `date`, `day_of_week`, `year`, `week`: now, at home; `elsewhere`, `difference`: the time in other places; `until`, `date_of`: how long it is until a day or a time, and when a day is                                                         |
| `core.skill.maths`          | `calculate` (arithmetic, percentages, powers, roots), `convert` (measurements, metric, UK and US)                                                                                                                                                     |
| `core.skill.random`         | `coin`, `dice`, `number` (between two others), `pick` (one of the things named)                                                                                                                                                                       |
| `core.skill.chat`           | Small talk: greetings, thanks, jokes and more, and the administrator's own; tried after Home Assistant                                                                                                                                                |
| `core.skill.feedback`       | `report`: the last reply was wrong, and what was wanted instead, for the administrator                                                                                                                                                                |
| `core.skill.calls`          | `tell`, `ask`: a message or question for another room or a person, or a message for a floor or all; `call`: that nobody can be phoned; `alert`, `cancel_alert`: the household alert, for help or a fire; `emergency`: the advice to ring from a phone |
| `core.skill.weather` (v2)   | `report`, `expect`, `when`, `measure`: the weather now and in the forecast, whether it will rain and when, how cold it gets; `sun`: sunrise and sunset                                                                                                |
| `core.skill.devices` (v2)   | `adjust`: lights, heating and fans brighter, warmer or faster than they are, and the other way; `it`: what was just spoken of, off, on or at a value; `all_off`: everything in a room, on a floor or at home; `undo`                                  |
| `core.skill.lists` (v2)     | `add`, `read`, `mine`, `has`, `done`, `remove`, `clear`, `which`: the shopping list, the to-do lists and any other, several things at once, and what is due; `undo`, `other`: putting that right                                                      |
| `core.skill.calendar` (v2)  | `agenda`, `next`, `find`, `free`, `add`: what is on for the household or a person, when something is, whether a day is free, and adding to a calendar; `undo`, `other`: putting that right                                                            |
| `core.skill.reminders` (v2) | `core.alarms.*` and `core.reminders.*`: alarms and reminders, once or repeating, for a room or a person; `core.later.*`: doing what is asked for at a time                                                                                            |
| `core.skill.homeassistant`  | As section 9.1                                                                                                                                                                                                                                        |

### 9.3 App skills (v2)

| Skill                        | Examples                                                                                                                                                                                                                                                     | Integration                  |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------- |
| `core.skill.music_assistant` | `play`, `carry_on`, `queue`, `move`, `stop_later`, `keep_playing`, `favourite`, `now_playing`: some music, artists, albums, playlists, stations, books and podcasts, and more of what plays, by room, floor or speaker or everywhere, as the person who asks | Music Assistant's HA actions |
| `core.skill.mealie`          | `core.meals.planned`, `core.meals.plan`: what there is to eat, and planning a meal; `core.recipes.find`, `core.recipes.ingredients`, `core.recipes.add_to_list`: finding recipes, what one or a week's meals need, and putting that on the shopping list     | Mealie's HA actions          |
| `skill.paperless`            | Find a document and show it on a display; how many in the inbox                                                                                                                                                                                              | Paperless-ngx REST API       |
| `skill.jellyfin`             | Play a series episode on a screen, what's next                                                                                                                                                                                                               | Jellyfin API                 |
| `skill.sparkyfitness`        | Log water, weight, a meal, for the known person                                                                                                                                                                                                              | SparkyFitness API            |

Each app skill has a module document (from [the template](templates/module.md)) approved before
it is built. Its sentence templates and outcome keys ship with it.

## 10. Timers and surfaces

### 10.1 Timers

([ADR-008](adr/ADR-008-timers-in-home-assistant.md))

Timers live in **Home Assistant's timer lists** (Home Assistant 2027.1 or later, so that every
kind of satellite has one: see [the HA document](integrations/home-assistant.md#timers)). Each
timer-capable satellite has a timer list entity holding its timers; HA's voice timer intents find
timers across every list by name, area and starting duration, preferring the asking device, then
its area, then its floor; HA's dashboards and automations see them; and a Voice PE shows its own
timers on its LED ring and rings them. Seneschal stores no timers.

- **Voice.** Timer requests (start, cancel, pause, resume, add or take away time, status) are
  delegated to HA with the satellite's device (section 9.1), so the timers behave exactly as Home
  Assistant's own. `core.skill.timers` adds only what HA's intents do not do:
  - **People's own words** ("no, fifteen minutes", "cancel that", "is the pasta ready?"). It finds the
    timer that is meant, or all of those last spoken of together ("them"), asks when several may be, and
    changes it by its ID on HA's list, or asks HA in a sentence that finds that timer and no other
    ([the timers document](modules/skill-timers.md#asking-for-timers)).
  - **Starting in another room** ("set a timer in the kitchen"): created on the timer list of a
    satellite in that room, and confirmed in the reply so that a mishearing is obvious.
  - **No device** (the HA app's text chat): asks which room (section 6.5).

  HA's own status intent says what is left of one timer, wherever it is; the skill tells of several.

- **Ringing.** The satellite whose list holds a timer rings it. Ringing in other rooms too (v2):
  Seneschal watches the timer, says in each room asked for which one has finished, then rings the
  satellite there until someone stops it in any room
  ([the timers document](modules/skill-timers.md#ringing-in-several-rooms)). The rooms to ring are
  the only timer data Seneschal keeps, by timer ID and in memory, until the timer ends.
- **Clients.** Display clients and satellites read and control timer lists through Home
  Assistant, not through Seneschal, so that every satellite and display sees every timer. A
  client that keeps a copy for when Home Assistant is unreachable (a display hub such as Skyhold,
  or a custom satellite) follows these rules for the list of its own satellite:
  - Timers already running keep counting and ringing, and can be dismissed locally.
  - A timer started while disconnected runs locally, and is created in Home Assistant with its
    remaining time on reconnection; local changes and dismissals are sent then too.
  - Timer lists are held in memory by Home Assistant, so after an HA restart the client creates
    its running timers again. It does not when its satellite keeps its own, as Linux Voice Assistant
    does: that one still rings them, and one put back would be a second timer to it, so that
    cancelling it would leave the first to ring.
  - It keeps a copy only of its own satellite's list, so that two clients never restore the same
    timer twice.
- **Home Assistant restarts.** A timer on a satellite with no such client is lost when Home
  Assistant restarts. Linux Voice Assistant still rings its own, but they can no longer be asked
  about or changed by voice. This is accepted for v1, and the panel's **Rooms and satellites** page says so.
- **Offers.** A display client can offer a timer, such as a recipe step's duration (section 12).
  "Start the timer" accepts the offer; the client starts the timer on its own list.

### 10.2 Surfaces

| Surface                         | `speak` | `display` | `avatar`          | Receives                                                                                                            |
| ------------------------------- | ------- | --------- | ----------------- | ------------------------------------------------------------------------------------------------------------------- |
| HA satellite (Voice PE, LVA)    | yes     | no        | no                | Plain text through HA, spoken by the character endpoint's text-to-speech                                            |
| Display hub that is a satellite | yes     | yes       | if the client can | Plain text through HA, plus the character and the assistant's state through the Surface API (a performance from vx) |
| HA app (text Assist)            | no      | yes       | no                | Plain text                                                                                                          |
| Display client in a room        | no      | yes       | if the client can | Results of its own commands, and the presence of the satellites there that have no display of their own             |

The administrator says, when pairing a display client, which HA satellite is its own, if any, or which
room it is in. When a reply goes to that satellite, or to one in the room that has no display of its
own, the client also receives the character, the assistant's state and the words (section 12), and,
from vx, the performance with the reply's cues. Every other surface gets clean text. This is the
rule "cues only reach surfaces that speak and display".

## 11. Avatar

([ADR-010](adr/ADR-010-avatar-vrm-and-performances.md))

- **Rendering is the display client's.** Seneschal sends the character's state (and, from vx, a
  performance) and the character's files; how and where the avatar appears is the client's
  choice. VRM (0.x or 1.0) with three.js and three-vrm (both MIT) is the suggested renderer; the
  Live2D Cubism SDK is not suggested, because its licence does not permit distribution in an
  open-source project without agreements with Live2D. A portrait with the speaking state is the
  minimum every avatar client supports.
- **Files.** The character's portrait, its other pictures, VRM file and expression and gesture maps are
  served to paired clients over HTTPS with their token.
- **States (v1).** The core sends the answering character and the assistant's state (`idle`,
  `listening`, `thinking`, `speaking`) from the satellite's pipeline and its own processing.
  `speaking` follows the satellite's `responding` state plus a configurable offset, so that the
  portrait speaks while the satellite plays the reply; spike S5 measures the offset. Blinks,
  breathing and glances are the renderer's. The character sent while the assistant thinks is the one
  that was asked.
- **Expressions (v1).** A client is told which pictures the character has (section 5.1), and the mood of what it
  says. It shows the picture for that mood while the character speaks, or else the one for the state, or
  else the portrait ([ADR-031](adr/ADR-031-mood-and-state-portraits.md)). A mood comes only from the cues in the
  character's own lines, never from a person's words, voice or face.
- **Performance (vx).** With speech synthesised at reply time (section 6.4), the core sends one
  timeline for each reply to an avatar surface:

  ```json
  {
  	"replyId": "…",
  	"character": "aster",
  	"audio": {
  		"source": "satellite",
  		"durationMs": 3120,
  		"url": "https://…/speech/…"
  	},
  	"visemes": [
  		{ "t": 0, "v": "aa", "w": 0.8 },
  		{ "t": 90, "v": "oh", "w": 0.6 }
  	],
  	"cues": [
  		{ "t": 0, "expression": "smile" },
  		{ "t": 1400, "gesture": "bow" }
  	],
  	"text": "Very good. Five minutes, starting now."
  }
  ```

  Times are milliseconds from the start of speech, from the synthesiser's phoneme timings.
  Visemes are mapped to the five VRM mouth shapes (`aa`, `ih`, `ou`, `ee`, `oh`).

- **Sync (vx).** The satellite plays the audio, so the client starts the timeline when its
  satellite enters the `responding` state, plus the same offset. If drift is visible, a client may
  play the speech itself from the `url` while its satellite's speaker is muted for replies.

## 12. Display clients

([ADR-009](adr/ADR-009-display-clients-and-surface-api.md))

A display client is anything that shows things and pairs with the Surface API: Skyhold through a
plugin in its own repository, or any other. Seneschal holds no client-specific knowledge; a
client says what it can do.

- **Pairing and connection.** The administrator pairs the client in the panel, saying what people call
  it and where it is: with a satellite, or in an area. Both can be changed later, and no two clients
  share a name. The panel gives one pairing code to paste into the client,
  which holds the core's address, a token and the certificate's fingerprint. The client connects
  out over WSS, completes the hello handshake (section 3.7), and declares its instance and its
  capabilities (`display`, `avatar`, `captions`, `media`, `ends_listening`, `reminders`). The core tells it where it
  is, and again when that changes: a client needs no Home Assistant IDs, and its place is set in one
  project only.
- **Commands.** The client declares what voice may do on it. For what any display may do, Seneschal
  has the words, and the client names the action: opening and closing apps, lists and cameras,
  searching, choosing from the screen and moving through it, following a recipe, what is playing and how
  loud, and ending an alarm ([ADR-032](adr/ADR-032-words-for-any-display.md)). For what is peculiar to it,
  the client declares an ID, an argument schema, sentence templates per locale, and the outcomes a result
  may carry. `core.skill.display` offers both as tools; a match invokes the command on the client, which
  checks it against its own rules and returns a result. The client decides which commands voice may use;
  Seneschal never reaches a client any other way.
- **Targeting.** A command goes to the client the request names ("on the kitchen screen", "in the
  kitchen"), else
  to the client paired with the requesting satellite, else to the client in the request's room.
  With several candidates, one that can do it now goes first, such as the one that plays; when that leaves
  several, the character asks. In a room with no display that has the command, the
  request goes on to other tools and Home Assistant, since "turn it up" may be for a speaker there, and
  is said in the same words whether or not the home has a display; only
  when nothing understands it does the character say that no display here can do it. A display may
  pass a request on in the same way: "stop" with nothing playing on it.
- **Ending a sound.** "Stop" and "be quiet" end an alarm on every display in the room at once, before
  they are for anything that plays, and before they end a conversation (section 3.3), whatever the character
  may do.
- **Questions.** A client may answer that several things fit, and name them. The character asks which
  (section 6.5), and the command is invoked again with the one chosen.
- **Who asked.** A command may say that it needs to know who asked, such as to open that person's own
  app. The client is then given their name, only if the administrator turned that on for it, and only
  with that command. While it is on, the client and its settings page can also list the people Seneschal
  knows, for its own settings. It is off by default, and proves nothing about who they are (section 7.3).
- **Context.** The client reports what it is showing, for commands of its own that are about it. What
  "close that" closes is for the client to know.
- **Dynamic content.** What a display shows changes, so its voice vocabulary can too, without
  reconnecting. The client may at any time add, change or remove commands, mark a command
  available or not on the current screen, and replace the values of the lists its sentences use.
  Seneschal applies each update before the next request; a command not available
  now gets the client's reason in the character's words. The lists hold the names of the client's apps,
  recipes and so on, for either kind of command. They keep matching exact where a
  wildcard would guess.
- **Choosing from the screen.** What is on the screen to choose from is a list of its own, in the
  order shown. People say one of these as they would to somebody looking at it: by name, by its place
  ("the second one") or by a part of its name ("the Halfords one"). A name counts however it was
  written or heard. When several things fit, the character asks which; when there is nothing at that
  place, it says how many there are.
- **Offers.** The client publishes actions it has ready, such as a recipe step's timer;
  `accept_offer` accepts the one that fits ("start the timer", "start the pasta timer", "start the
  twelve minute timer"), and the client carries it out. With several open that differ, the character
  asks which.
- **Replies.** A result's outcome key is a response-pack key, so what a display does is said in
  the character's words. A client names a key the characters already word (`core.timer.started`) or
  one of its own, which begins with its product's name (`skyhold.not_allowed`), so that no two products
  meet in one key. No character needs a line for those: it says its general line, such as
  that a display declines, with the client's words in it. The panel's Responses page offers them all the
  same, for an administrator who wants more. For what any display may answer, every shipped character
  has lines, and a client names it without declaring it: that an app or a recipe is open, a recipe's
  step, what a search found, that nothing is playing. A refusal, and a command that is not available, may
  name an outcome in the same way. A new client needs no change to Seneschal.
- **Assistant presence.** Avatar-capable clients receive the character, its state and its files,
  and performances from vx (section 11). Clients with the `media` capability can duck their media
  while the satellite listens or speaks. A client follows its own satellite, and those in its room that
  have no display of their own: with a satellite on the shelf, the display on the wall shows who is
  answering.
- **What was heard and said.** A client that can show text (`captions`) is sent a request's words as soon
  as they are known, and the reply's before it is spoken, so that people see that they were heard and
  what was misheard. It is on by default; the administrator can switch it off for a display (section 13).
- **Listening for more.** A client that can stop its own satellite listening says so
  (`ends_listening`). With a reply that asks nothing it is told how many seconds to give a person to begin
  to speak (`assistant.wait`), and ends the wait when nobody has (section 6.5). One that cannot tell
  whether someone is speaking must not say so.
- **Alarms and reminders** (v2). A client that can show them is told which reminder is due where it is, until somebody
  answers it, and what is coming, requests for later too, which can be changed there. The administrator can switch either off for a display
  ([ADR-034](adr/ADR-034-alarms-and-reminders-in-a-calendar.md)).
- **Offline clients.** Seneschal remembers what each pairing's client last said of itself and
  declared, so that the panel shows its commands and sets its voice settings while it is offline.
  The administrator can forget one, with its voice settings; one that has not connected for 30
  days (configurable, or never) is forgotten, and revoking a pairing forgets its client. Its
  commands are not offered to voice while it is offline.
- **Independence.** Seneschal works with no display client; a client works without Seneschal. A
  client's absence makes its commands `unavailable`.
- **Versions.** The Surface API stays at 0.x until the v1 release: clients and the core are
  upgraded together, and a 0.x change may break. It moves to 1.0 with v1, with the rules of section
  3.7 ([ADR-019](adr/ADR-019-api-versioning.md)).

What a client needs in order to do all this is in
[the Surface SDK's guide](../protocol/surface/README.md); how it does it is its own project's.

## 13. Security and privacy

([ADR-012](adr/ADR-012-security-model.md))

- **Network.** The Surface and Admin APIs are authenticated and run over TLS (a self-signed
  certificate generated on first start unless one is configured; clients pin it, by the fingerprint
  in their pairing code). Wyoming
  has no authentication, and a character endpoint does more than transcribe: it acts on what it is
  told. So endpoints bind to a configured address and accept connections only from the configured
  Home Assistant hosts; as a Home Assistant app (v2) they listen only on the internal network HA
  uses to reach apps. Companion services connect to the core over TLS with their own pairing token
  and pin its certificate, so request audio and embeddings cross the network only encrypted; a
  companion service on the core's host is paired through a volume only the two containers share.
- **Admin.** Local accounts with Argon2id hashes, sessions with CSRF protection, rate-limited
  sign-in, and optional TOTP and passkeys from v2 ([ADR-027](adr/ADR-027-two-step-sign-in.md)).
  Every admin change goes to the audit log.
- **Clients.** Each display client and companion service (speaker ID; the trainer from v2) gets its
  own pairing token, scoped to its API, shown once, stored hashed, revocable in the panel.
- **Words on displays.** A display that can show what was heard and said (section 12) is sent only what
  was said aloud on its satellite or in its room, where others could hear it anyway: nothing typed, and
  never who said it. The core keeps none of it for this, and the administrator can switch it off for
  each display.
- **Listening for more.** A satellite that listens for more after a reply (section 6.5) keeps its
  microphone open for some seconds, and what anyone says meanwhile passes through speech-to-text as a
  request does. What nobody understands is neither answered nor kept, except in a debug capture. The
  administrator can switch it off for each satellite.
- **Home Assistant.** Seneschal uses a dedicated non-administrator HA user's long-lived token. HA
  does not restrict a non-admin user to some entities, so Seneschal limits itself: delegated
  requests reach only entities exposed to Assist; direct tools control only what the administrator's
  list of patterns allows. A pattern is an entity ID with `*` for any text, and one with `!` in
  front denies and always wins. The default allows everything but locks, alarm panels, covers
  (which include garage doors and gates), valves and scripts; an empty list denies everything; and
  the panel warns while the list allows a domain the default denies. What is denied is left out of a
  room or a group. Steps that need an HA
  administrator (creating pipelines) use a one-time sign-in whose token is revoked and discarded.
  As a Home Assistant app (v2), Seneschal does not use the Supervisor's Home Assistant API access,
  which acts as an administrator; it uses the same non-admin user.
- **Voice matching is not authentication.** Recordings and synthetic voices can fool it, and
  anyone can say a name. No tool may treat a person, matched or claimed, as permission. A tool
  that needs proof uses HA's own mechanisms.
- **Person notes and relationships** (section 5.5) are personal information: encrypted at rest
  with the data key, kept with the person and deleted with them, and never in a world or character
  archive, a log or telemetry.
- **Voice data.** Enrolment recordings, wake-word recordings and voice profiles are biometric data.
  They are encrypted at rest with a data key, itself wrapped by a key kept outside the data
  directory; they stay in the core, can be exported and deleted per person, and are kept only while
  the person is enrolled. Request audio passes through the upstream STT and the speaker ID service
  to be processed and is kept by neither Seneschal component; the administrator chooses an upstream
  STT that keeps none either. Enrolment audio goes to the speaker ID service to be embedded;
  embeddings go only from the speaker ID service to the core, which keeps none except as enrolled
  voice profiles. From v2, wake-word recordings go to the paired trainer for a job, which deletes
  them after. Request audio is not stored by default; debug capture keeps it for a set time (default
  24 h) with a standing warning. Backups leave voice data out unless the administrator includes it
  (section 3.5), and Home Assistant's backups of the app (v2) leave out voice data and the key that
  wraps the data key.
- **Secrets.** Encrypted in the database with the data key; never in settings exports, logs,
  traces or backups in plain text.
- **Telemetry.** Exported spans and metrics, logs and the health summary carry no audio,
  transcripts, embeddings, match scores, people's names or IDs, secrets or tokens; no metric has
  a person label or records a room with a time. An allowlist test guards every exported attribute
  ([ADR-022](adr/ADR-022-observability.md)).
- **Module trust.** Only installed modules run. A module's manifest declares network hosts and HA
  access, which are shown before it is enabled. Enforcement of declared hosts is future work.
- **Supply chain.** Locked dependencies with hashes; a dependency register, checked against a
  licence report generated from the lock file; a secret scanner in CI; signed releases; container
  images built in CI.

**Retention** (defaults; each is configurable, and what the database keeps may also be kept
forever):

| Data                                                                        | Where               | Kept                                                                              |
| --------------------------------------------------------------------------- | ------------------- | --------------------------------------------------------------------------------- |
| Utterance ledger (transcript, person match)                                 | Memory              | 30 seconds                                                                        |
| Pending question (a waiting tool call)                                      | Memory              | 30 seconds, one turn; 5 minutes with the reply that asked it, to ask it again     |
| The last exchange on each satellite or chat, to report it or say it again   | Memory              | 5 minutes                                                                         |
| Messages and questions between rooms (`core.skill.calls`)                   | Memory              | 5 minutes, where each was said, to say it again                                   |
| From which room the last message in each came (`core.skill.calls`)          | Memory              | Half an hour, to send an answer there                                             |
| Where and when help was asked for (`core.skill.calls`)                      | Memory              | An hour, for "false alarm"                                                        |
| Reminders that were due, and which were answered (`core.skill.reminders`)   | Memory              | A day, for the displays                                                           |
| Speech cache (vx: reply audio and timings)                                  | Memory              | 10 minutes, within a size limit                                                   |
| Request traces (transcripts redacted)                                       | Database            | 7 days, at most 1,000 requests                                                    |
| Debug capture (request audio, full transcripts)                             | Database, encrypted | Off; 24 hours when on, at most a week, never forever; not in snapshots or backups |
| Feedback: a request, its reply and what was wanted, once someone reports it | Database, encrypted | 30 days, at most 1,000 reports; not in snapshots or backups                       |
| Match scores per person                                                     | Database            | 30 days                                                                           |
| What an offline display client last declared                                | Database            | 30 days without connecting, or never                                              |
| Person notes and relationships                                              | Database, encrypted | While the person is in Seneschal                                                  |
| Audit log                                                                   | Database            | 1 year                                                                            |
| Enrolment recordings and voice profiles                                     | Database, encrypted | While the person is enrolled                                                      |
| Wake-word recordings (v2)                                                   | Database, encrypted | Until deleted, or the person is removed                                           |
| Database snapshots                                                          | Data directory      | The last 7 daily                                                                  |

## 14. Fail-soft, health and performance

### 14.1 Fail-soft

| Failure                                      | Behaviour                                                                                                                                                                                                                                                                                                              |
| -------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Upstream STT down                            | The next upstream in order; with none, HA reports that it could not understand, and the panel shows why                                                                                                                                                                                                                |
| Upstream TTS down                            | The next upstream TTS server with the voice; with none, another voice for the same language on a server that answers; with none, the character's pre-rendered fallback line (a chime before one exists), and the reply shows as text in HA; HA's TTS cache is cleared once the character's voice is back (section 6.4) |
| Speaker ID down                              | Person `unknown`; tools that need a person ask who is speaking (section 6.5), and `voice` tools reply that they can't recognise voices just now                                                                                                                                                                        |
| Prefer handling commands locally switched on | HA answers what its own sentences match, in its own words; everything else reaches the character; the character is reported as misconfigured                                                                                                                                                                           |
| LLM slow or down (v2)                        | Template responder within the deadline                                                                                                                                                                                                                                                                                 |
| A skill down                                 | Its tools return `unavailable`; the character says so in its own words                                                                                                                                                                                                                                                 |
| HA WebSocket lost                            | Reconnect with backoff; delegation, timers and room lookups get `core.ha.unavailable`                                                                                                                                                                                                                                  |
| Display client disconnected                  | Its commands `unavailable`; other surfaces unaffected                                                                                                                                                                                                                                                                  |
| Character endpoint cannot start              | That character is down (its port is reported); other characters answer                                                                                                                                                                                                                                                 |
| The core down                                | Every character's pipeline fails and satellites give their error sound; HA does not fall back to another agent. The container restarts the core (section 14.2)                                                                                                                                                         |
| Trainer offline (v2)                         | Jobs wait in the queue; existing models keep working                                                                                                                                                                                                                                                                   |
| Settings import invalid                      | Nothing changes; the panel shows the errors                                                                                                                                                                                                                                                                            |

### 14.2 Health

The admin panel's **Overview** page says in plain words what needs attention, each with a link to where
it is put right: what was never set up apart from what stopped working, and what only waits for
another part, such as Home Assistant, with that part. Every module, companion service, upstream server
and connection is one tap away. Home Assistant does not mark the character endpoints' Wyoming entities
unavailable when the core is unreachable, so an outage shows there only as failed pipeline runs
([the HA document](integrations/home-assistant.md)). The core is therefore a single point of failure
for every character: it exits when it cannot recover, the container's restart policy starts it
again, and the image's health check (`/healthz`) reports a hung core to the container host. Home
Assistant's built-in RESTful sensor can poll the health summary (`/api/health`) with a monitoring
token, so that a dashboard or an automation shows or alerts on a degraded Seneschal
([ADR-022](adr/ADR-022-observability.md)). A character whose pipeline has
**Prefer handling commands locally** on is reported as misconfigured, from its pipeline's settings
or, while those cannot be read, from transcripts that never come back as conversation requests
(section 5.3). Metrics and
structured logs cover the rest.

### 14.3 Performance targets

Proposed, to be confirmed by spikes S1 and S9. Measured from the end of speech to the start of
reply audio at the satellite, for a request matched by a sentence template or delegated to HA.
On a desktop-class amd64 CPU, faster-whisper's small int8 model alone took 1.2 s for a short
command, and its base int8 model 0.6 s ([status](status.md#spike-results)). End to end in
containers on that CPU, with Home Assistant 2026.12, the p50 was 2.8 s with the small model,
2.0 s with base and 1.6 s with the upstream server's default ONNX model; about 1.1 s of each is
Home Assistant waiting to decide that speech has ended (0.7 s at its aggressive setting). The
small model cannot meet the Pi 5 target, so the targets assume the compose file's `fast` model.
Until S9 is run on a Pi 5 (non-blocking, section 16), `fast` is the upstream server's default
model, the fastest in that baseline, and the Pi 5 figures below are unverified. The `accurate`
model, chosen at install (section 3.6), has no latency target on a Pi 5.

| Setup                                                                            | p50   | p95   |
| -------------------------------------------------------------------------------- | ----- | ----- |
| Reference, all-local on a Pi 5 (8 GB): faster-whisper `fast` model, Piper, CAM++ | 2.5 s | 4.0 s |
| Core on a Pi, speech-to-text on a GPU host                                       | 1.0 s | 1.8 s |

Budgets inside that: speaker ID finished within 200 ms of the transcript, even on a Pi 4; routing
and responding under 50 ms; delegation to HA under 300 ms; synthesis of a ten-word reply under
400 ms on a Pi 5. The core stays under 250 MB resident at idle. The all-local set (core,
faster-whisper, Piper and the speaker ID service) stays under 2 GB on a Pi 5. faster-whisper on a
Pi 4 itself works, but much more slowly, and has no target.

## 15. Roadmap

- **v1 (MVP).** For one household first. Built in this order, each step usable on its own:
  1. The core skeleton, module host, settings, storage and health; character endpoints with
     `core.stt.wyoming` and `core.tts.wyoming`; HA delegation; one default character answering in its own
     words and voice; the container images, the compose file with optional upstream speech servers,
     and the satellite deployment.
  2. Several characters; template intents and responders with response packs;
     **Set up in Home Assistant**; wake-word and character assignment per satellite; rooms from
     devices; the clock and maths skills, with measurement conversions.
  3. Speaker enrolment and identification with the utterance ledger.
  4. Timers over Home Assistant's timer lists (starting in another room, the whole house).
  5. The Surface API at 0.x: display commands, context, offers, and the character's portrait and
     expressions with the assistant's state.
  6. The world: the shipped manor world, its calendar with holidays from Home Assistant, bridges, and
     `world` in each request's context for response packs (section 5.5).
  7. Throughout: the admin panel, settings export and import, and backups.
  8. Before the release, once the panel's design is settled: a documentation site for the people who
     use Seneschal, on GitHub Pages. It is built from Markdown in `docs/`, starting with
     [the install guide](install.md) and [the user guide](guide/index.md), and links to the design documents rather than holding them.
- **v2.** The Home Assistant app; importing and training wake words, with sample recording, and
  delivering them through Home Assistant; app skills (Music Assistant and Mealie (built), Paperless-ngx,
  Jellyfin, SparkyFitness); coins, dice and random choices (built); the weather and its forecast (built); the
  home's lists (built); calendars (built); alarms, reminders and requests for later, by voice and on displays (built); telling the administrator that a
  reply was wrong (built); messages, questions and an alert between rooms; ringing timers in several rooms
  (built); the `llm` kind with an LLM responder
  and tool calling, with the world's lore, person notes and guardrails; TOTP and passkeys for administrators;
  an optional custom Home Assistant integration for audio agents, once HA offers them in pipeline
  settings.
- **vx.** Avatar performances: speech at reply time through Seneschal's own Piper server
  (`tts.piper`), with visemes and cues on one timeline
  ([ADR-016](adr/ADR-016-speech-at-reply-time.md)); full VRM performances (expression and gesture
  maps, cue validation) for avatar clients; character memory (shared and per-character
  memories of the world and the household, with per-person consent, section 5.5); conversations
  started by Seneschal (follow-ups); two-way calls between rooms and to people, over SIP and then Matrix
  ([ADR-029](adr/ADR-029-calls-over-sip.md)); a second language.
- **Future.** Sandboxed modules with enforced network declarations;
  third-party modules, with a stable module API; a Debian package and a Python package; a
  character marketplace format.

## 16. Risk spikes

Results so far, with what each could and could not show, are on
[the status page](status.md#spike-results).

A spike, or part of one, marked **non-blocking** needs hardware that may not be to hand, such as
a Pi 5 or a display hub. It is run when that hardware is available and its result recorded on the
status page; until then, the design's figures for that hardware are reported there as unverified.
It holds up no ADR and not the v1 release.

| ID  | Question                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   | Unblocks                             |
| --- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------ |
| S1  | Piper and the speaker-embedding model (CAM++) on a Pi 4, a Pi 5 and an amd64 host, and the speaker ID service across the LAN: latency per request and memory                                                                                                                                                                                                                                                                                                                               | Section 14.3; Pi 5 part non-blocking |
| S2  | The Wyoming sequence on a character endpoint: speech-to-text, conversation and text-to-speech from one pipeline run; ledger correlation with two simultaneous requests; a delegated follow-up (HA's `continue_conversation`) under Seneschal's own conversation ID; HA's TTS cache after `tts.clear_cache`                                                                                                                                                                                 | ADR-001, ADR-004, ADR-006            |
| S3  | Two wake words on a Voice PE and on Linux Voice Assistant, each to its character, set through the select entities; run-time delivery of a custom model from `custom_wake_words/`                                                                                                                                                                                                                                                                                                           | ADR-004, ADR-011                     |
| S4  | Piper phoneme timings through piper-tts's alignment option, for stock and custom voices; deterministic durations                                                                                                                                                                                                                                                                                                                                                                           | ADR-016 (vx)                         |
| S5  | Avatar sync: the offset between the satellite's `responding` state and audible speech, and its drift                                                                                                                                                                                                                                                                                                                                                                                       | Section 11                           |
| S6  | Speaker identification accuracy for adults and children with 10 enrolment phrases, far-field, on short commands, enrolled through a satellite and through a browser (private recordings, never committed; scores only)                                                                                                                                                                                                                                                                     | Thresholds, criterion 3              |
| S7  | A microWakeWord model from 20 household recordings plus synthetic data: false accepts per hour against TV audio                                                                                                                                                                                                                                                                                                                                                                            | ADR-011                              |
| S8  | Home Assistant administrator sign-in for **Set up in Home Assistant**: create pipelines, then revoke the token                                                                                                                                                                                                                                                                                                                                                                             | ADR-004                              |
| S9  | The all-local set on a Pi 5 (8 GB), and the core alone and faster-whisper's `fast` model on a Pi 4: memory and CPU at idle and per request; end-to-end latency                                                                                                                                                                                                                                                                                                                             | ADR-013; Pi 5 part non-blocking      |
| S10 | Dropped with Speech-to-Phrase support. It was: Speech-to-Phrase with Seneschal's sentence templates added as custom sentences: coverage and accuracy for the Pi 4 profile                                                                                                                                                                                                                                                                                                                  | Section 7.1                          |
| S11 | Timer lists on Home Assistant 2027.1: delegated timer intents with device and satellite IDs; creating on another room's list; a simulated Wyoming satellite's list; behaviour across an HA restart and a satellite reconnect                                                                                                                                                                                                                                                               | ADR-008                              |
| S12 | The Home Assistant app (v2) announcing one Wyoming service per character to HA                                                                                                                                                                                                                                                                                                                                                                                                             | ADR-020                              |
| S13 | The satellite deployment on a computer (a Pi 5 or an amd64 host) that also shows something and plays media: wake-word reliability with and without PipeWire's echo cancellation; ducking; the timer list and the two wake-word selects; whether Home Assistant's Voice Support integration delays replies without wake-word verification                                                                                                                                                   | Section 3.6; non-blocking            |
| S14 | Request tokens in the text Home Assistant passes between stages: whether a short ID in zero-width characters survives unchanged from the speech-to-text result to the conversation request, and from the reply to the text-to-speech request (including streamed text-to-speech), and how it shows in the Assist dialog, the app's voice mode, the chat log and pipeline debug; whether a changed token makes HA's TTS cache miss; whether a non-admin user can read a pipeline's settings | Section 17                           |

## 17. Open questions

| Question                                                       | Guidance                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              | Resolve by            |
| -------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------- |
| Timers from the HA app's text chat                             | Ask for a room until Home Assistant's mobile app timer lists (in draft upstream) are released                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         | v1 build              |
| An optional custom Home Assistant integration for audio agents | Removes the utterance ledger (and, with performances in vx, the speech cache's matching), and authenticates the link; build once HA lists audio agents in pipeline settings                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           | v2                    |
| Request tokens between pipeline stages                         | S14 found that zero-width tokens pass Home Assistant 2026.12.2 and 2027.1 unchanged in both directions (also with streamed TTS), and that a changed token makes HA's TTS cache miss. A random, single-use ID hidden in the transcript would join speech-to-text to the conversation exactly, replacing the ledger's text matching (and, as a side effect, HA's own sentences no longer match it); a per-character voice generation hidden in the reply would replace `tts.clear_cache`. Not yet seen: how the Assist dialog, the app and screen readers show them. Bends section 6.3's clean-text rule, so it needs an ADR; today's ledger and `tts.clear_cache` stay as the fallback | Maintainer, after S14 |
| Network enforcement for module hosts                           | OS sandbox plus egress proxy; built before third-party modules are supported                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          | Future                |
| Recommended hardware for the LLM server                        | A separate machine by design; document tested options. The core does not change                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       | v2                    |

## 18. v1 acceptance criteria

1. With no LLM and no display client, a wake word on a Voice PE or a Linux Voice Assistant
   satellite runs a character's pipeline; "turn on the kitchen lights" works through HA
   delegation and is answered in the character's words and voice.
2. Two characters on one satellite answer to their own wake words, each in its own voice, after
   being assigned from Seneschal's panel.
3. An enrolled person is greeted by name; an unenrolled voice gets `unknown`. A tool that needs a
   person then asks who is speaking and runs for the name given; a tool that needs a voice match
   does not run; a name that contradicts a confident match to someone else is refused.
4. "Set a timer for five minutes" in the office creates a timer on the office satellite's timer
   list, shown on HA's timer list card; "how long on the kitchen timer?" in the office reads the
   kitchen's; "set a timer in the kitchen for ten minutes" from the office creates it on the
   kitchen's list. Seneschal stores none of them.
5. With a free-speech upstream STT, a display client paired with a room's satellite declares its
   commands; "open the pancake recipe" there invokes the client's command, and "start the timer"
   accepts the client's offer.
6. A display client paired with a satellite has the answering character's portrait, and shows that
   the character is `speaking` while the satellite plays the reply; the same reply in HA's text chat
   contains no cues. For this and for criterion 5,
   [the Surface SDK's example](../protocol/surface/examples/client.mjs) is enough: the release waits
   for no other project.
7. The all-local set runs on a small amd64 host with faster-whisper within the targets in
   section 14.3, and the core runs on a Raspberry Pi 4 with speech-to-text and text-to-speech on
   another host. The all-local set on a Raspberry Pi 5 (8 GB) is checked when one is available,
   and does not block the release (section 16).
8. Stopping an upstream STT or TTS server, or the speaker ID service, falls back as configured;
   disconnecting the display client makes its commands reply that the screen is unavailable;
   nothing else stops.
9. The admin panel can rename a character, change its lore, voice and avatar files, enrol a
   person, map a device to a room, assign wake words and characters to a satellite, and enable and
   disable a module, with every change in the audit log.
10. No secret appears in settings, exports, logs or traces; voice data is encrypted at rest and
    left out of backups unless included; every authenticated API refuses unauthenticated
    requests; character endpoints refuse connections from hosts not allowed.
11. The core installs and upgrades from the container image with the compose file, which can also
    start upstream speech-to-text and text-to-speech servers.
12. On Christmas Day, asked the date, the default character answers with its Christmas line, which
    names the day's event at the manor (the feast in the great hall), and with its usual line on an
    ordinary day. In 2027, when Christmas Day falls on a Saturday, a world reading HA's Holiday
    calendar for England gives Monday 27 and Tuesday 28 December as days off. The world exports and
    imports with nothing about the household in it.
