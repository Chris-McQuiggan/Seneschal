# Speech on a GPU Host

faster-whisper with a larger model on a host with an NVIDIA GPU, and the core on another. Start with
[the preparation](README.md#before-each-checklist).

## Checks

- [ ] faster-whisper loads its model on the GPU (`nvidia-smi` lists the process during a request).
- [ ] **Find servers** on the panel's **Speech** page finds it from the core's host, by one address.
- [ ] For 20 commands to the home, end to end: p50 at most 1.0 s and p95 at most 1.8 s.
- [ ] Free speech is heard well: 20 different requests, with names of rooms, devices and music, need
      at most two corrections.
- [ ] With a second speech-to-text server listed after it, switching the GPU host off uses the
      second for the next request, and **Overview** says so.
- [ ] The speaker ID service, moved to this host with a pairing token from the panel, connects, and
      an enrolled person is still recognised.

## Results

| Date | Version | GPU class and model | p50 | p95 | Passed | Notes       |
| ---- | ------- | ------------------- | --- | --- | ------ | ----------- |
|      |         |                     |     |     |        | Not yet run |
