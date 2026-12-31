# All-local on One Host

The core, the speaker ID service, faster-whisper with the `fast` model, and Piper, on one host
(criterion 7). Start with [the preparation](README.md#before-each-checklist). Run it on a small amd64
host, and on a Raspberry Pi 5 (8 GB) when one is available; the Pi 5 run holds up no release.

## Checks

- [ ] The compose file's `whisper` and `piper` profiles start both servers, and the panel's
      **Setup** page finds them.
- [ ] "Turn on the kitchen lights" works through a satellite, answered in the character's words and
      voice.
- [ ] For 20 commands to the home, end to end: p50 at most 2.5 s and p95 at most 4.0 s.
- [ ] A reply of about ten words is synthesised in under 400 ms (the `tts` trace).
- [ ] The four containers together use under 2 GB.
- [ ] Two satellites asked at the same moment are both answered, each correctly.
- [ ] With speech-to-text stopped, a request fails as the design says and **Overview** names the
      server; with text-to-speech stopped, the character speaks its fallback line; with speaker ID
      stopped, commands still work and the person is unknown.
- [ ] The host stays cool enough not to slow down through 100 requests in a row.

## Results

| Date | Version | Hardware | Memory in use | p50 | p95 | Passed | Notes       |
| ---- | ------- | -------- | ------------- | --- | --- | ------ | ----------- |
|      |         | amd64    |               |     |     |        | Not yet run |
|      |         | Pi 5     |               |     |     |        | Not yet run |
