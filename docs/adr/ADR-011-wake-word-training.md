# ADR-011: Wake words: assigning, importing, training and delivering

## Status

Accepted

Date: 2026-12-13; accepted 2026-12-16

## Context

Each character needs a wake word, and the administrator should be able to change wake words from
Seneschal: choose among the ones a satellite already has, add existing models, or train a phrase
of their own from the household's recordings. Detection runs on satellites: microWakeWord on
ESPHome devices such as the Voice PE, microWakeWord or openWakeWord in Linux Voice Assistant.
Training is quickest on a GPU, which may be in a machine that is not always on; a desktop-class
CPU also works, in under an hour (spike S7).

ESPHome-protocol satellites expose their wake word 1 and 2 and assistant 1 and 2 as select
entities, which a non-admin HA user can set ([ADR-004](ADR-004-characters-as-pipelines.md)).

Delivery is the hard part. ESPHome devices compile their models into firmware: the
`micro_wake_word` component accepts a model by name, URL or local path, so a new model means a
new build and an over-the-air update. ESPHome Device Builder builds and installs firmware, and
Home Assistant's ESPHome integration shows firmware update entities that ask it to do so. Home
Assistant also offers microWakeWord models placed in its `custom_wake_words/` folder to
ESPHome-API satellites for download, but reads that folder only when it starts, so a new model
is offered after Home Assistant's next restart. Linux Voice Assistant downloads a model when its
wake word is selected, and the option's name changes once it has. Whether
ESPHome firmware on the Voice PE does the same is not yet confirmed (spike S3). Writing into
Home Assistant's configuration folder needs file access, which a Home Assistant app has and a
WebSocket client does not.

## Decision

1. **Assign (v1).** The panel's **Devices** page sets each ESPHome-protocol satellite's wake
   words and the character answering each, through its select entities.
2. **microWakeWord** is the model format for imported and trained models, since every satellite
   type can run it.
3. **Import (v2).** The administrator adds a model file with its JSON manifest; the panel checks
   it before offering it.
4. **Train (v2).** A trainer (`trainer/`, the `seneschal-trainer` image) connects out to the core,
   pulls queued jobs, and uploads the model with its training report. It needs no inbound port and
   can be stopped between jobs. A GPU is faster, but a desktop-class CPU with 8 GB of memory trained
   a model in under an hour (spike S7). A job combines synthetic positives from Piper voices, the
   household's recordings (10 to 30 per person), synthetic adversarial negatives (similar-sounding
   phrases, which S7 showed are needed), and optional negative recordings. **Seneschal ships no
   training data sets.** Room noise, music, reverberation impulse responses and negative speech for
   augmentation are data sets the administrator supplies, confirming that their licences allow the
   use; the trainer works without them, with weaker models. Each model's report names the data sets
   it was trained with. The report gives false accepts per hour on held-out negatives and false
   rejects on held-out household recordings. A model is offered to satellites only after the
   administrator has read the report and approved it; approval is a step inside the household's own
   install, and nothing is published anywhere. Recording samples comes with training (v2), so that
   no voice recordings are kept before they have a use.
5. **Delivery (v2)**, each step opt-in per satellite and confirmed by the administrator:
   - **Delivery through Home Assistant** (preferred where the satellite supports it): the model
     pair goes into Home Assistant's `custom_wake_words/` folder. The Home Assistant app writes
     it directly; other installs show the files and the folder to copy them to. Home Assistant
     offers the model only after it restarts, and only an HA administrator may restart it, so
     the restart is always the administrator's decision, made as easy as possible: the panel
     gathers delivered models into one pending restart, says what a restart interrupts (every
     device, automation and voice request for about a minute), and offers **Restart Home
     Assistant**, which signs the administrator in through HA's own sign-in (as **Set up in Home
     Assistant** does), runs HA's configuration check, restarts only if it passes, and revokes
     the token. The Home Assistant app does the same, since it does not use the Supervisor's
     administrator access ([ADR-012](ADR-012-security-model.md)). The administrator may instead
     restart HA in their own time; the panel notices the new wake words when HA comes back and
     carries on. The administrator then assigns the wake word as in step 1. Linux Voice
     Assistant renames a wake word once it has downloaded it, and Home Assistant's select then
     shows no wake word, so Seneschal selects it again under its new name, matching by the wake
     word's name, and reads the configuration back.
   - **Firmware delivery through ESPHome Device Builder**: the core serves approved models at
     stable, versioned URLs with the JSON manifest ESPHome expects, and generates a package file
     per satellite (`esphome/seneschal/<device>.yaml`) with the `micro_wake_word` models. The
     Home Assistant app writes it into Device Builder's folder when Device Builder runs as an HA
     app; otherwise the panel shows it to copy. The administrator adds one `packages:` include to
     the device's configuration once; after that, each approval offers **Install** for each affected
     device, which presses its firmware update entity. Seneschal never edits a device's own
     configuration and never installs firmware without confirmation.
   - **Manual**: the admin panel shows the model URLs and the configuration snippet.
6. The admin panel warns about weak phrases (under three syllables, common words, close to another
   character's phrase).
7. Recordings sent to the trainer are deleted there when the job ends
   ([ADR-012](ADR-012-security-model.md)).

## Consequences

### Benefits

- Everyday changes (which wake word, which character) need no HA administrator and no reflash.
- One format for every satellite.
- Where run-time delivery works, no reflashing at all; elsewhere one click per device after a
  one-time include.
- Training from household voices reduces false rejects for children and accents.

### Costs

- File delivery is automatic only from the Home Assistant app; other installs copy files once
  per model.
- Firmware builds take minutes per device and can fail; the panel shows each device's result.
- A model delivered through Home Assistant is offered only after Home Assistant restarts, which
  interrupts the whole home for about a minute.
- The administrator finds and supplies the augmentation and negative data sets. The ones
  microWakeWord's training notebook downloads carry mixed licences, and the notebook calls models
  trained with them fit for non-commercial personal use only (spike S7); whether that suits a
  household is the administrator's call, not Seneschal's. Models trained without them are weaker.
- The voice model that generates synthetic clips is a model like any other and needs an entry in
  [the dependency register](../dependencies.json) before v2.
- Home Assistant may later check wake words a second time on the server, from audio a satellite
  sends ahead of the command. It checks nothing yet, and a later check might cover only its stock
  wake words; custom ones work without it ([the HA document](../integrations/home-assistant.md)).

## Alternatives Considered

### Seneschal runs the ESPHome compiler itself

It would have to own each device's configuration and secrets, duplicating Device Builder.

### Calling Device Builder's HTTP API directly

Not a documented, stable API; the firmware update entities are.

### Setting wake words through HA's satellite API

`assist_satellite/set_wake_words` needs an HA administrator, and does not choose the assistant.

### openWakeWord on the server

The Voice PE detects wake words on the device and does not stream to a server model.
