# Core on a Raspberry Pi 4

The core and the speaker ID service on a Pi 4, with speech-to-text and text-to-speech on another
host (criterion 7). Start with [the preparation](README.md#before-each-checklist).

## Checks

- [ ] The images install and start on the Pi's 64-bit system, and **Overview** is healthy.
- [ ] "Turn on the kitchen lights" works through a satellite, answered in the character's words and
      voice.
- [ ] The core uses under 250 MB when idle.
- [ ] For 20 commands to the home, speaker ID finishes within 200 ms of the transcript (the `listen`
      trace), and Seneschal's own steps `intent` and `respond` take under 50 ms together.
- [ ] End to end: p50 at most 1.0 s and p95 at most 1.8 s, when speech-to-text is on a GPU host.
- [ ] With the speech host switched off, the satellite speaks the character's fallback line, and
      **Overview** names the server. It recovers by itself once the host is back.
- [ ] After the Pi loses power and restarts, everything comes back without help.
- [ ] After a day in use, **Overview** is healthy and the core's memory has not kept growing.

## Results

| Date | Version | Hardware | Idle memory | p50 | p95 | Passed | Notes       |
| ---- | ------- | -------- | ----------- | --- | --- | ------ | ----------- |
|      |         |          |             |     |     |        | Not yet run |
