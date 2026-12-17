# ADR-013: Hardware and deployment profiles

## Status

Accepted

Date: 2026-12-13; accepted 2026-12-16

## Context

The project should run all-local on hardware a household can leave on, and make use of more
capable machines when a household has them: an amd64 server or virtual machine, or a GPU in a
machine that may not always be on. The LLM is expected on a separate server. v1 is for one
household first, and must understand free speech for display commands such as "open the pancake
recipe".

Home Assistant's documentation puts Whisper at about 8 seconds per command on a Pi 4, and
Speech-to-Phrase, a closed-vocabulary recogniser built from HA's exposed names and sentence
templates, at under a second; Speech-to-Phrase has no open-ended slots. On a desktop-class amd64
CPU, a whole request took 2.8 s at the median with faster-whisper's small int8 model and 1.6 s
with the upstream server's default ONNX model (spike S9 baseline), so a Pi 5 needs a smaller or
faster model than small int8. Piper was designed to run on a Pi 4.
A speaker embedding model such as CAM++ is small enough for a Pi 4's CPU, to be measured.

## Decision

1. **The core has no ML dependencies** and ships for arm64 and amd64. Its budget, even on a Pi 4:
   under 250 MB resident at idle with the admin panel, excluding the speaker ID service and the
   upstream speech servers (to be confirmed by spike S9).
2. **The reference all-local host is a Pi 5 (8 GB) or a small amd64 host.** On it,
   speech-to-text is the upstream faster-whisper server with the compose file's `fast` model
   (chosen by spike S9 on a Pi 5; until that non-blocking part is run, the upstream server's
   default model), and Piper and the speaker ID service run beside the core, all
   within 2 GB. The administrator may choose the `accurate` model at install instead, trading
   speed for accuracy ([ADR-020](ADR-020-packaging.md)).
3. **The Pi 4 is a core host, with speech-to-text elsewhere.** The core runs on it. Its
   speech-to-text runs on another host: a GPU or amd64 host, or the Home Assistant host through
   Home Assistant's own Whisper app. An administrator may instead run faster-whisper's `fast`
   model on the Pi 4 itself, accepting much slower replies, with no latency target. Every profile
   has a free-speech speech-to-text; closed-vocabulary recognisers such as Speech-to-Phrase are
   not supported.
4. **Profiles** are presets in the setup wizard and the compose file, not separate builds:

   | Profile               | Core                 | Upstream STT                                                                                                    | Upstream TTS                                                    | Speaker ID service                     | LLM (v2)        |
   | --------------------- | -------------------- | --------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------- | -------------------------------------- | --------------- |
   | `all-local` (default) | Pi 5 or amd64        | faster-whisper, same host                                                                                       | Piper, same host                                                | Beside the core                        | Separate server |
   | `remote-speech`       | Pi 4, Pi 5 or larger | faster-whisper on another host (a GPU host, or the Home Assistant host); a local fallback where the host allows | Piper on another host or the same, with a fallback on the other | Beside the core, or on the speech host | Separate server |

5. **Seneschal's images are CPU only.** Speaker ID runs well on a CPU; GPU acceleration matters for
   speech-to-text, which is the upstream server's (its own CPU or CUDA images).
6. **The LLM is always a separate server** reached as an OpenAI-compatible HTTP endpoint.
   Seneschal does not package or manage the LLM.
7. **Trainer jobs** (v2) run wherever a trainer is started, fastest with a GPU
   ([ADR-011](ADR-011-wake-word-training.md)); it may be a machine that is only on sometimes.

## Consequences

### Benefits

- The reference install understands free speech, so display commands and v2's LLM work there.
- GPUs and speech servers can be added, upgraded or moved without touching the core.
- The core still fits a Pi 4, so an existing board can host it with speech elsewhere.
- No CUDA images for Seneschal to build or test.

### Costs

- An all-local install needs a Pi 5 or an amd64 host; on a Pi 4 alone, speech-to-text is much
  slower.
- Every household needs a host that can run a free-speech model at a usable speed.
- A host shared with Home Assistant itself (the Home Assistant app, v2) has less room; S9
  measures it.
- The `remote-speech` profile depends on the network between the core and the speech hosts.

## Alternatives Considered

### Pi 4 as the reference

The most common existing board, but too slow for free-speech recognition, which display commands
("open the pancake recipe"), free-form maths and v2's LLM need.

### A closed-vocabulary profile with Speech-to-Phrase

Fast on a Pi 4, and was proven with Seneschal's sentences exported to it (spike S10). But it hears
only the phrases it was built for: wildcards, free-text display commands and the LLM never work
there, and anything outside its vocabulary is an empty transcript. Supporting it means exporting
sentences in Home Assistant's YAML format, following its own lists, and a second speech path to
test, while upstream development has moved to a rewrite and the server needs an administrator
token of its own. Administrators with only a Pi 4 can run speech-to-text on the Home Assistant
host or accept a slower model.

### Everything on one GPU machine

Simplest to start, but ties the always-on core to a machine and GPU that will change.
