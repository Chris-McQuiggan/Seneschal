# microWakeWord Trainer Module

The canonical requirements are in [the design](../seneschal.md) (section 7.4) and
[ADR-011](../adr/ADR-011-wake-word-training.md); this document adds module-specific detail. Keep
shared contracts (outcomes, tools, the module API) provider-neutral; put only this module's behaviour
here.

## Purpose

Makes a wake word for a character's own phrase, from generated voices and the household's recordings,
for every satellite that runs microWakeWord models.

Importing a finished model, and giving models to satellites, are the core's work and need no trainer.
They are described here because they share the same page and checks.

## Status

Draft, awaiting approval

## Manifest summary

| Field             | Value                                                                                                                                                 |
| ----------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- |
| ID                | `trainer.microwakeword`                                                                                                                               |
| Kinds             | `trainer`                                                                                                                                             |
| Module API        | 0 (internal)                                                                                                                                          |
| Isolation         | `companion`: the `seneschal-trainer` service, started when wanted, on any machine with Docker                                                         |
| Resources         | 8 GB of memory; most of an hour on a desktop CPU (spike S7), less with an NVIDIA GPU                                                                  |
| Tools             | None                                                                                                                                                  |
| Outcomes          | None                                                                                                                                                  |
| Network           | Connects out to the core (WSS, paired), and to the project's release (HTTPS) to download the voice model that generates samples                       |
| Home Assistant    | None                                                                                                                                                  |
| Secrets           | None                                                                                                                                                  |
| Locales           | `en` at first                                                                                                                                         |
| Runtime libraries | microWakeWord, TensorFlow and a sample generator: heavy, and only in the trainer's image. Each needs approval and an entry in the dependency register |

## User experience

A **Wake words** page in the panel, for administrators:

1. **New wake word.** The administrator types the phrase and picks the character. The page warns when a
   phrase is short, common in speech or close to another character's.
2. **Recordings** (optional). Each person records the phrase 10 to 30 times, in the browser or through a
   satellite. Recordings of the room and the television can be added, to teach it what to ignore.
3. **Train.** The job waits until a trainer is running. With none paired, the page shows the command that
   starts one. The page shows how far a job has got, and it can be cancelled.
4. **Report.** Wrong wakes per hour, phrases missed out of those tried, how often similar phrases woke it,
   and what it was trained with. Each number says how much audio it came from.
5. **Approve or discard.** Only an approved model is offered to satellites.
6. **Give to satellites**, by the ways in design 7.4: Home Assistant's folder, ESPHome Device Builder, or
   by hand.

**Import** takes a `.tflite` model and its JSON manifest, and joins the steps at 5. Its report says that
nothing is known about how well it works.

The page says plainly that a phrase may need several tries, as microWakeWord's own project does.

## Configuration

The trainer's environment:

- `SENESCHAL_CORE_URL`, `SENESCHAL_CORE_FINGERPRINT` and `SENESCHAL_PAIRING_TOKEN`: from the panel, as
  for the speaker ID service.
- A folder mounted at `/data/extra`, optional: background noise, music and speech of the
  administrator's own. Each data set has a text file that says its licence, and the trainer leaves out
  any without one.

For each job, optional:

- `samples`: how many voices to generate. Default 3000.
- `target_wakes_per_hour`: how many wrong wakes to accept when choosing the cutoff. Default 0.5.

## Integration

[microWakeWord](https://github.com/OHF-Voice/micro-wake-word) (Apache-2.0). A job:

1. generates the phrase in many voices, and similar-sounding phrases as examples of what is not it, which
   spike S7 showed are needed;
2. mixes in the recordings, keeping a fifth of each person's aside for the report;
3. trains the model and converts it for small devices;
4. measures it on the audio kept aside and picks the cutoff;
5. sends the model, its manifest and the report to the core.

**The manifest** is version 2 of microWakeWord's (`type: micro`, `wake_word`, `trained_languages`, and
`micro` with `probability_cutoff`, `sliding_window_size` and `tensor_arena_size`), as ESPHome and Home
Assistant read it. Home Assistant pairs a `.json` with the `.tflite` of the same name.

**Checks on every model**, imported or trained: the manifest fits that format, the model is a TensorFlow
Lite file of at most 1 MB, and the names in it are safe file names. The core loads no ML library, so it
never runs a model. An import is therefore checked for form and not for how well it works.

**The wire** between the core and the trainer is internal (design 4.3): a job, its recordings, progress,
and the result. A connection that drops does not stop a job. A trainer that restarts begins the job again.

## Privacy

- Recordings are biometric data. The core keeps them encrypted, for as long as the person is in
  Seneschal, and they are exported and deleted with that person (design 13).
- A job sends the trainer only that phrase's recordings, over TLS. The trainer deletes them when the job
  ends, is cancelled or fails, and at its next start if it was stopped.
- A model trained on someone's voice does not contain recordings, but it is kept when the person is
  deleted. The panel says so and offers to train again without them.
- Recording a child needs an administrator to confirm it, as enrolment does.
- Logs hold no phrases tied to people and no audio.

## Health and fallback

| Health       | Examples                                       | Behaviour and fallback                                    |
| ------------ | ---------------------------------------------- | --------------------------------------------------------- |
| Not reported | No trainer was ever paired, or none is running | Jobs wait; that is normal                                 |
| `degraded`   | The last job failed                            | The page says why; the job can be tried again             |
| `down`       | A trainer of another version connected         | It is refused, and the panel says which version is needed |

Satellites keep the wake words they have whatever happens here.

## Building it

In this order, each useful alone:

1. Import, approval, and giving models to satellites through Home Assistant's folder or by hand.
2. Recording phrases.
3. The trainer.
4. ESPHome Device Builder, and one-click delivery from the Home Assistant app.

## Still to decide

- **The voice that generates samples.** microWakeWord's documentation uses Piper's sample generator. The
  licences of the generator, its voice model and that model's training data must be checked before any of
  them is used (ADR-015).
- **How many wrong wakes are too many.** 0.5 an hour is a starting point. A satellite beside a television
  may need far fewer.

## Future work

- Learning from wrong wakes that people report.
- Languages other than English.

## Definition of done

- [ ] An imported model reaches a Linux Voice Assistant satellite and wakes it.
- [ ] A malformed manifest, an oversized model and an unsafe file name are refused.
- [ ] A job with no recordings and no extra data trains a model and gives a report.
- [ ] No recording is left on the trainer after a job ends, fails, is cancelled or is interrupted.
- [ ] A model that is not approved is never offered to a satellite.
- [ ] Deleting a person deletes their recordings.
- [ ] The numbers in a report are measured on recordings that were not used in training.
- [ ] Tried on a Voice PE, and beside a television for a day, with the wrong wakes written down.
