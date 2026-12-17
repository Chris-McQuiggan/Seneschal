# Satellite deployment

This compose file runs [Linux Voice Assistant](https://github.com/OHF-Voice/linux-voice-assistant)
(LVA), unchanged, on a Linux host with a microphone and a speaker. It is tuned for a display hub,
where a display client plays media on the same speaker. Seneschal adds no code to the satellite: the
file only chooses settings (design 3.6). Home Assistant adds the satellite as an ESPHome device, and
the satellite is then given its characters like any other.

Not yet measured on a hub: wake-word reliability while media plays, with and without echo
cancellation, and ducking (spike S13).

## Install

1. The host needs Docker with the compose plugin, and PipeWire (with its PulseAudio server) or
   PulseAudio running as the user who owns the audio session.
2. Copy `env.example` to `.env` and set `CLIENT_NAME` and the user's IDs and runtime directory
   (`id -u`, `id -g`, `echo $XDG_RUNTIME_DIR`).
3. Run `docker compose up -d`.
4. Read the API encryption key once it exists:

   ```sh
   docker compose exec satellite cat /app/configuration/encryption.key
   ```

5. In Home Assistant, accept the discovered ESPHome device (or add it under **Settings > Devices
   & services > ESPHome** with the host's address and port 6053) and enter the key when asked.
6. Choose the satellite's Assist pipeline, that is its character, on the device page.

The key stays in the `configuration` volume. Removing that volume creates a new key, which Home
Assistant then has to be given again.

## Echo cancellation

A microphone without its own audio processor hears the speaker. PipeWire's echo canceller removes
what is played through its sink from what its source records. Add a file such as
`~/.config/pipewire/pipewire.conf.d/echo-cancel.conf` for the audio user:

```text
context.modules = [
  { name = libpipewire-module-echo-cancel
    args = {
      library.name = aec/libspa-aec-webrtc
      source.props = { node.name = aec_mic node.description = "Echo-cancelled microphone" }
      sink.props = { node.name = aec_sink node.description = "Echo-cancelled speaker" }
    }
  }
]
```

Restart PipeWire (`systemctl --user restart pipewire pipewire-pulse`), then:

- make `aec_sink` the default output (`wpctl set-default <id>`, with the ID from `wpctl status`),
  so that everything on the host, the display client's media included, plays through it;
- set `AUDIO_INPUT_DEVICE=aec_mic` in `.env` and run `docker compose up -d` again.

The canceller only removes sound that passes through `aec_sink`. Media played by another device
in the room is not cancelled; noise suppression helps there.

## Updating

The image is pinned by digest. Read LVA's release notes, put the new release's digest in
`LVA_IMAGE_DIGEST` in `.env`, and run `docker compose up -d`.
