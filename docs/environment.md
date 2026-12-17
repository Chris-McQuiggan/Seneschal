# Environment

Target hosts, runtimes and external services. Profiles are defined in
[ADR-013](adr/ADR-013-deployment-profiles-and-hardware.md); installation routes in
[ADR-020](adr/ADR-020-packaging.md).

## Hosts

Roles, not a particular installation. Roles may share a machine.

| Role            | Reference hardware                                                                                          | OS                                                                | Notes                                                                                                                                                             |
| --------------- | ----------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Core            | Raspberry Pi 5 (8 GB) or a small amd64 host for all-local; a Raspberry Pi 4 or larger with speech elsewhere | Any Linux with Docker or Podman; Home Assistant OS as an app (v2) | No GPU needed; arm64 and amd64 images; the speaker ID service runs beside the core by default                                                                     |
| Upstream STT    | The core's host, or another machine; optionally with an NVIDIA GPU                                          | Any that runs the chosen Wyoming server                           | faster-whisper on a Pi 5, an amd64 host, a GPU or the Home Assistant host; on a Pi 4, much slower. The speaker ID service may run here instead of beside the core |
| Upstream TTS    | The core's host, or another machine                                                                         | Any that runs the chosen Wyoming server                           | Piper's Wyoming server, or Home Assistant's Piper app; CPU is enough                                                                                              |
| Trainer (v2)    | Optional. Any machine with Docker and 8 GB of memory; an NVIDIA GPU is faster                               | Linux, or Windows with WSL2                                       | On demand; pulls jobs from the core; no inbound port                                                                                                              |
| LLM server (v2) | A separate machine                                                                                          | Any                                                               | OpenAI-compatible endpoint (llama.cpp server, Ollama, vLLM)                                                                                                       |
| Satellites      | Voice PE, other ESPHome voice devices, Linux Voice Assistant hosts, display hubs                            | ESPHome; Debian                                                   | Two wake words each; a timer list each in Home Assistant                                                                                                          |
| Display clients | For example a Skyhold hub                                                                                   | The client's own                                                  | Connect to the Surface API                                                                                                                                        |

## Runtimes

- Python 3.12 or later, managed with `uv`.
- Node.js LTS and pnpm, for the admin panel build only.
- Docker or Podman, with Compose, for the container image and the trainer image; developers can
  run the core from a checkout without them.

## External services

| Service                 | Used for                                                                  | Access                                                                                                                                  |
| ----------------------- | ------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| Home Assistant 2027.1+  | Satellites, pipelines, registries, delegation, timer lists, announcements | Its Wyoming integration calls the core; the core uses its WebSocket API as a non-admin user ([details](integrations/home-assistant.md)) |
| Upstream STT            | Speech-to-text                                                            | Wyoming over TCP on the LAN                                                                                                             |
| Upstream TTS            | Text-to-speech                                                            | Wyoming over TCP on the LAN                                                                                                             |
| Music Assistant         | Music (v2)                                                                | Through HA, then its own API                                                                                                            |
| Mealie                  | Recipes, meal plans, lists (v2)                                           | REST API token                                                                                                                          |
| Paperless-ngx           | Documents (v2)                                                            | REST API token                                                                                                                          |
| Jellyfin                | Films and series (v2)                                                     | API key                                                                                                                                 |
| SparkyFitness           | Personal fitness logging (v2)                                             | API key per person                                                                                                                      |
| ESPHome Device Builder  | Firmware delivery of wake-word models (v2, optional)                      | Through Home Assistant's ESPHome firmware update entities                                                                               |
