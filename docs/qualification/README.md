# Hardware Checklists

Checks a person runs on real hardware, because neither a development machine nor CI can show them
([ADR-021](../adr/ADR-021-testing.md) point 8). They follow the v1 acceptance criteria in
[the design](../seneschal.md#18-v1-acceptance-criteria).

| Checklist                                          | Hardware                                                    | Holds up a release |
| -------------------------------------------------- | ----------------------------------------------------------- | ------------------ |
| [Core on a Raspberry Pi 4](core-pi-4.md)           | A Pi 4, with speech on another host                         | If one is to hand  |
| [All-local on one host](all-local.md)              | A small amd64 host, and a Pi 5 (8 GB)                       | amd64 only         |
| [Speech on a GPU host](gpu-speech-host.md)         | A host with an NVIDIA GPU, and the core elsewhere           | If one is to hand  |
| [Satellites](satellites.md)                        | A Voice PE, and a Linux Voice Assistant host or display hub | If one is to hand  |

Hardware that is not to hand is recorded as **not yet run**, and holds up nothing.

## Before each checklist

1. Install a released version, or an image built from the commit under test, with
   [the compose file](../../packaging/compose.yaml).
2. Finish the panel's **Setup** page: Home Assistant, the speech servers, and the character's
   pipeline.
3. Open **Health**. Everything set up is healthy.

## Measuring

- **End to end:** in Home Assistant, open the pipeline's debug view after a request. It gives each
  stage's time. Add the time Home Assistant waits to decide that speech has ended, or time the
  request with a recording from another device: from the end of speech to the start of the reply.
- **Inside Seneschal:** the panel's **Traces** page gives each step's time.
- **Memory:** `docker stats --no-stream`, once idle for ten minutes and again after the requests.
- Make 20 requests, of the kind the checklist names. Sort the times: p50 is the 10th, p95 the 19th.

## Recording a result

Add a row to the checklist's own **Results** table, with a pull request.

- Name hardware by its class ("a Pi 4 (4 GB)", "an 8-core amd64 host"), never a particular
  installation, person, address or device name (ADR-012).
- Give scores and times only. Never attach a recording, a transcript or a screenshot that shows
  someone's home.
- Record a failure as it is, with an issue. A result is never edited later: a new run is a new row.
