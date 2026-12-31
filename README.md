# Seneschal

A local voice assistant for a household, built on Home Assistant Assist. It speaks through
characters you create, knows which room a request came from and who asked, and controls Home
Assistant and your self-hosted apps. It runs on hardware you own: everything on a Raspberry Pi 5
or a small amd64 machine, or the assistant itself on a Raspberry Pi 4 with speech on a faster
machine, and later a local LLM on a separate server.

## Status

In development, with no release yet. [The status page](docs/status.md) says what is built and what
has been checked.

- [Installing Seneschal](docs/install.md)
- [The user guide](docs/guide/index.md): what you can say, characters, voices, displays and privacy
- [The design](docs/seneschal.md), and [the decisions](docs/adr/) behind it

## Highlights

- Works with standard Home Assistant satellites (Voice PE, ESPHome, Linux Voice Assistant), and
  needs no custom integration in Home Assistant.
- One or more characters with their own name, lore, voice, wake words and avatar, all set by the
  admin from their own files.
- Works without an LLM from day one; a local LLM later changes the wording, not the system.
- Room from the device that heard you; person from your voice, or your name when you say it. No
  cameras, no tracking.
- Timers live in Home Assistant, so every satellite and display sees every timer.
- Displays such as [Skyhold](https://github.com/Chris-McQuiggan/Skyhold) can offer their own voice
  commands and show the character.
- Modules for everything: speech, voices, intents, replies, skills and surfaces can be added,
  removed or replaced.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and the [code of conduct](CODE_OF_CONDUCT.md). Report
security problems privately, as [the security policy](SECURITY.md) describes.

## Licence

[AGPL-3.0-or-later](LICENSE).
