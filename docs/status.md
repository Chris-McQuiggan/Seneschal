# Status

What is built, what is not yet verified, and what is deferred. Scope is in
[the design's roadmap](seneschal.md#15-roadmap).

## Built

ADRs 001 to 022 were accepted on 2026-12-16 and ADR-023 to ADR-025 on 2026-12-17, and the
module documents approved ([modules](modules/README.md)); the design is in review.

Roadmap steps 1 and 2, in progress on `dev`, tested with fakes only unless noted:

- The module API (`seneschal.api`): outcomes with typed facts, manifests, health, the request
  context, and the `stt`, `tts` and `skill` interfaces.
- Storage (ADR-017): SQLite on one thread, WAL and full sync, migrations after a snapshot,
  integrity check with restore from the latest snapshot, read-only for a newer schema, a daily
  snapshot with the last 7 kept by default. Settings validated on read and write, every change in
  the audit log. Retention runs hourly: expired sessions, and match scores and audit entries past
  their periods (30 days and a year by default), are deleted. The `retention` settings, on the
  Privacy page, set the audit log's, match scores' and request traces' periods, and how many
  request traces and snapshots are kept, each of which may also be kept forever.
- Settings export and import (ADR-014 point 3, roadmap step 7): **Export settings** on the
  panel's **Backup** page downloads every settings section, the core's and each module's, as one
  JSON file with a `version` and no secrets. **Import settings** is a dry run first: each section
  of the file is checked on its own and shows what it would change, every problem in it, or that
  this install has no such section. The administrator edits a section's JSON and checks again, or
  skips it; **Apply** takes only the chosen sections, is refused while one of them has a problem
  or if the settings changed after the dry run, and stores them in one transaction. Each is then
  put to use, and one that cannot be is reported and takes effect at the next start. A module
  restarts with its new settings, and one that had failed to start is tried again. Version 1 is
  the only format, so no migration exists yet.
- A release check: once a day, starting a minute after start, the core asks the project's latest
  release (GitHub's releases API by default; the address is a setting, so a Forgejo mirror works)
  and compares versions. The **Updates** card on the **Overview** page shows this version, the
  newer release with a link to its notes, when it last checked and why a check failed, and has
  **Check now** and a switch for the daily check, which is on by default. A newer release adds a
  notice to `/api/health`; a failed check is shown on the card only. Nothing is downloaded or
  installed, and the request carries only the core's version in its User-Agent.
- Backup and restore (ADR-017 point 7, design 3.5, roadmap step 7): **Download a backup** on the
  **Backup** page makes a zip of a database snapshot, the characters, the world and any wake-word
  models. In the snapshot the data key is wrapped by a key derived from the passphrase (Argon2id),
  so every secret needs the passphrase; voice profiles, match scores, sessions and the setup code
  are deleted and the file vacuumed. **Restore** validates the archive (manifest, paths, size,
  schema, integrity, the passphrase), rewraps the data key for this install and stages it; the
  next start swaps it in before the database opens, migrating an older schema, and keeps the data
  it replaced, which **Undo** stages back. Once a restore or an undo is staged, the panel offers
  to restart Seneschal now (`POST /restart`: the process starts itself again). A settings
  import with a section that could not be put to use offers the same restart. A module that
  failed to start shows **Restart module** (`POST /modules/{id}/restart`, without restarting the
  core) and **Restart Seneschal** on the Overview page. Voice profiles are
  included only when the administrator ticks **Include voice profiles** for that backup; they
  stay sealed with the data key, which the passphrase wraps.
- Monitoring (ADR-022 points 4 and 6): `/api/health` serves the health summary to a bearer
  monitoring token (200, or 503 while the health is `down`), made on the **Connection** page, shown
  once, kept hashed and revocable; the
  panel's session does not open it and the token opens nothing else. A token's last use is
  written at most once a minute. Not checked against Home Assistant's RESTful sensor.
- Structured logs (ADR-022 point 3): the core and the speaker ID service write JSON lines on
  standard output, or text with `SENESCHAL_LOG_FORMAT=text`, following
  [the log schema](../protocol/telemetry/README.md) (0.1), which allows no other field. Both test
  suites check every line they log against it. Lines carry no trace or span ID until tracing is
  built. Checked in the core's container image. A line logged during a request carries its
  `trace_id` and `span_id`.
- Request traces (ADR-022 point 1): each request through a character endpoint is an OpenTelemetry
  trace with spans for `listen` (with `stt` and `speaker_id`), `conversation` (with `speaker`,
  `intent`, `tool` or `delegate`, and `respond`) and `tts`, each written to the database every two seconds by the core's own span
  processor and shown on the panel's **Request history** page. Only allow-listed attributes are kept
  (character, module, tool, outcome, route, fallback, error type): no transcript, name or score.
  Kept for 7 days and at most 1,000 requests by default, both set in the `retention` settings and
  each of which may be never. Home Assistant reaches speech-to-text, conversation and
  text-to-speech on separate connections, so a spoken request is three traces, not one. The
  speaker ID service gets the `listen` span's trace context with each stream and sends back its
  own spans, `speaker_id.embed` and `speaker_id.model`, over its connection; the core takes only
  those names, for traces it handed out, with the same attribute allowlist. The voice match's span
  says known, unknown or too short, never who. The two hosts' clocks are not reconciled, so the
  service's spans can look shifted against the core's when they differ.
- Debug capture (design 13), off by default: the panel's **Request history** page turns it on and sets how
  long each recording is kept (24 hours by default, 1 to 168). While it is on, each request's full
  text, and the audio of a spoken one, are kept encrypted beside the request's trace, which shows
  them; every page of the panel warns, and all recordings can be deleted at once. At most about a
  minute of audio per request and 1,000 requests are kept. Recordings are left out of snapshots,
  backups and the copy a restore replaces; nothing is recorded while someone enrols through a
  satellite; the audit log records each time text or audio is read, and every deletion. The setting is
  not in the settings file, so importing one never starts recording. Tested against fake speech
  servers; not on a real satellite.
- Metrics (ADR-022 point 2): `/metrics` for Prometheus, off until turned on in the panel's
  **Monitoring** card, to a monitoring token. Recorded from the request spans: each step's
  duration (`seneschal_step_duration_seconds`), requests by character and outcome kind
  (`seneschal_requests_total`), fallback lines spoken (`seneschal_fallbacks_total`), speaker ID
  results (`seneschal_speaker_results_total`, by known, unknown or too short), companion services
  welcomed (`seneschal_companion_connections_total`, by kind: more than one is a reconnection), and
  each health component's state (`seneschal_component_state`), and each upstream speech server's
  availability (`seneschal_upstream_up`, by module and server: 1 if it answered its last call). A
  server's label is its scheme, host and port, never credentials in its address. Not checked
  against a real Prometheus.
- OTLP export (ADR-022 points 1 and 5): given an OTLP/HTTP address in the **Monitoring** card, the
  core pushes spans as they finish and metrics every minute, from the next start. A span leaves
  with only the allow-listed attributes, no events and no status description, so an exception's
  message never leaves. Headers the receiver needs, such as an API key, are a secret in the vault.
  When the address or the headers change, the panel offers a restart. While export is set up,
  health has an `export` part, degraded when the receiver refused the last spans or metrics or the
  headers could not be used. Tested against a fake receiver in the test suite, decoding what it
  received; not against a real collector.
- The module host: built-in modules found by entry point, manifests checked, one module's failure
  kept to itself, health per module.
- The Home Assistant WebSocket client, reconnecting with backoff.
- `core.skill.homeassistant`: delegation with the device, satellite and Seneschal's own conversation
  ID; direct service calls behind the administrator's list of patterns, which leaves what is denied
  out of a room or a group; state reads. What was done has an outcome for each action
  (`core.ha.done.turned_on`), from asking Home Assistant what it understood (ADR-026), so the
  shipped characters answer commands, music included, in their own words, and put them round
  Home Assistant's answers to questions and what it did without naming it (`core.ha.done.other`,
  `core.ha.query_answer.other`). The recognition was tried on a production HA; the whole path runs against a real
  one in CI (below).
- What Home Assistant could misread is not left to its looser matching, which unlocks a door for "don't
  unlock the front door": a request is recognised first and sent when all of it is accounted for, in Home
  Assistant's words or one part at a time ("turn off the kitchen and hall lights"). Of any other, the
  character says why nothing was done. The panel's checks show the same. English; tried with several hundred
  requests on a Home Assistant development version with invented devices, not on a home in use.
- `core.stt.wyoming` with failover that replays the utterance, and `core.tts.wyoming` with voice lookup,
  failover before the first audio and volume.
- Character endpoints over Wyoming with the address allow-list, the plain responder, the default
  character, a generated fallback chime, `/healthz` and the health summary.
- The pre-rendered fallback line: each character's `core.voice.unavailable` line is rendered once its
  voice can speak, kept as `fallback.wav` and rendered again when the voice or packs change; the
  chime plays only before a line exists.
- The substitute voice: when no server can speak in a character's voice, another installed voice
  for its language speaks the reply. After a substitute or fallback audio, Home Assistant's TTS
  cache is cleared once the character's voice speaks again. Tested with fake servers only.
- The core's image (`packaging/Dockerfile`, 223 MB on amd64, no ML library) and the compose file
  with `whisper` and `piper` profiles (`packaging/compose.yaml`). CI's `image` job
  (`scripts/image_test.sh`) installs the core with the compose file from the image of the branch
  a pull request targets, then upgrades it in place to the pull request's image: it must become
  healthy, keep its install (the same certificate) and log no traceback.
- The core against a real Home Assistant in CI (`scripts/ha_test.sh`, the `home-assistant` job,
  ADR-021 point 3), with a pinned 2027.1 development image until 2027.1 is released. It is set up
  through **Set up in Home Assistant**, with a non-admin user for the core, then asked through its
  pipelines by text, by audio and through a simulated Wyoming satellite: commands, questions,
  music on a player that can search, timers on the satellite's list, and what Home Assistant cannot
  find, each checked to be said in the character's words. The speech servers are fakes, and the
  player is a test one, not Music Assistant's.
- The release workflow (ADR-020 point 6, [releasing](releasing.md)): on a `v<version>` tag that
  matches every released package's version, it builds the wheels with the panel inside and both
  images natively for amd64 and arm64, names the images by digest in `IMAGES`, writes a compose
  file that runs them, signs `SHA256SUMS` with an Ed25519 key from the `release` environment and
  publishes, through a draft release on GitHub or Forgejo. The helpers are tested with a fake
  forge, and `openssl` checks their signature. The key pair (`packaging/release-key.pub`) and the
  `release` environment, which only `v*` tags may use, are set up. The workflow passes actionlint
  but has not run: no release has been made.
- The satellite deployment (`packaging/satellite/`): Linux Voice Assistant 2.2.1 pinned by digest,
  host networking, the host's audio socket, noise suppression and ESPHome API encryption on. One
  command (`packaging/satellite/setup`) sets it up on a Debian computer beside whatever the computer
  already shows: it shares the sound of the user signed in at the screen, cancels the echo of
  whichever speaker is in use, and starts again when that user's session or Docker restarts. CI
  runs it (`scripts/satellite_test.sh`, the `satellite` job) for a kiosk-like user with a virtual
  microphone and speaker: its encrypted API answers, and it records from the right microphone,
  after restarts too. Debian 13's packages are checked in a container. Not verified: a real
  microphone, how well echo cancellation works, and the whole setup on Debian 13 (CI's machine is
  Ubuntu).
- Zeroconf announcement of each character endpoint as a `_wyoming._tcp` service; it can be
  switched off and given an address (for the Home Assistant app, which announces nothing).
- `core.responder.templates`: response packs with conditions, weights, repeat avoidance, English fact
  formatting and fallback to the parent key, the plain responder and `_default`; the default
  character ships an English pack. Cues are parsed and never reach Home Assistant or TTS; the first that the
  character has a picture for is the reply's mood on displays.
- `core.intent.templates` on hassil, with sentences from each module and the administrator's
  `sentences/<locale>/`, and the router: a matched sentence runs that tool, anything else goes to
  Home Assistant. The `area` and `floor` lists hold each name and alias from Home Assistant's
  registries, in any case, and an area's aliases answer "which room?" too. A sentence that two
  tools share is reported as a problem. Claims, answers and
  display clients' sentences are described below.
- `core.skill.clock`: the time, date and day of the week in Home Assistant's time zone, in character;
  the time in other cities and countries, and how long it is until a day or a time.
- `core.skill.maths`: exact spoken arithmetic and conversions (length, mass, volume with UK and US
  measures, temperature with gas marks, speed, area, and volume to weight for five ingredients),
  rounded only for speech.
- `core.skill.random`: a coin, up to 20 dice of up to 1,000 sides, a whole number between two others, or
  one of the things someone names, drawn with the system's secure randomness. English; not tried on
  a satellite, where speech-to-text decides whether "3d6" and the commas between choices arrive.
- A greeting, politeness and the character's name around any request: "Good morning, Isabeau, could you tell
  me the time, please?". So may its reason be: "it's dark in the kitchen, turn on the lights", "we're out of milk,
  add it to the shopping list". English only; tried with a Home Assistant development version with invented
  devices.
- `core.skill.chat`: 29 kinds of small talk, tried only after Home Assistant did not understand the
  request or could not be reached, in each shipped character's own lines, and up to 200 entries of
  the administrator's own from the **Phrases** page. English. That a household's sentence trigger
  on "good night" still runs is tested with a fake Home Assistant only.
- `core.skill.feedback`: "that's not what I meant" reports the last request on that satellite or chat,
  with its reply and what was wanted, to the panel's **Feedback** page, encrypted and for 30 days by
  default; a report opens the request's trace, tries the sentence or starts a phrase from it. It may
  notify a device through Home Assistant's `notify.send_message`, which is tested with a fake only.
  English; not tried on a satellite.
- `core.skill.calls`, stage 1: messages for a room, two rooms, a floor, a person (whose room is asked for)
  or all; answers to them ("tell them I'm coming"); questions whose answer comes back; quiet times; and the
  household alert, for help or a fire, which any character raises for anyone and which can be cancelled for
  ten seconds. "Help me" is asked about first. "Call 999" and every other two or three digit number get only
  the advice to ring from a phone, and nobody is phoned. Set up on the panel's **Messages and help** page, with
  a test for each phone. A message on a simulated Wyoming satellite is tested in CI. Not tried on hardware: an
  announcement and a question on a real satellite, and whether a phone sounds while it is silenced. English.
- Rooms from Home Assistant's area, floor, device and entity registries, read as the non-admin
  user and followed through their update events: a request's room is its device's area, else its
  satellite entity's, unless the administrator set another room for the device in the panel.
- The pipeline check: each character's Assist pipelines, found by the original names of its
  Wyoming entities, are read as the non-admin user every five minutes; Prefer handling commands
  locally switched on, another speech-to-text or voice, or no pipeline at all degrade that
  character's health with the reason, and so does a pipeline that uses the character's
  speech-to-text with another conversation agent. While the pipelines cannot be read, a character
  whose last three transcripts were never taken by a conversation request within 30 seconds is
  degraded too, until the next one arrives; speaker ID is not needed for this. While they can be
  read, missed transcripts do not count: a cancelled run and an automation's sentence trigger,
  which Home Assistant handles before any agent, look the same.
- The core's image builds for arm64 too: under QEMU emulation on amd64 it started, connected to
  Home Assistant, read the rooms, rendered the fallback line and answered `/healthz`. Not run on
  a Pi.
- Admin access ([ADR-023](adr/ADR-023-admin-access.md)): the first account through a
  single-use setup code written to the data directory, Argon2id passwords, sign-in limits,
  sessions with CSRF tokens and an origin check, and the audit log for every account and session
  change. The data key, wrapped by a key file outside the data directory, encrypts secrets; Home
  Assistant's token is one. A self-signed certificate is made on first start, and the panel, the
  Admin API and `/healthz` share one HTTPS port. Settings from the environment fill in a new
  install only. The forms work with password managers: standard `autocomplete` tokens and field
  names, the account's name in the password change, and `/.well-known/change-password`. Checked in
  headless Chromium for the markup and the redirect; not yet with a real password manager.
- Acceptance criterion 9's audit log, in tests: each change it names writes its entry, and so does
  every other request the tests make that adds, runs or deletes something.
- Acceptance criterion 10's refusals, in tests read from the running core's own routes: every
  Admin API route except setup and signing in answers 401 (or 403 for a change from another
  origin) without a session, and `/api/health`, the Surface API and the companion endpoint answer
  401 without their tokens. A character endpoint closes a connection from a host not allowed. Over
  a whole run (sign-in, enrolment, a spoken request, a backup), no secret and no request audio is
  in the logs at any level, the Admin API's answers, the traces, the backup or the data directory.
- The Admin API's first part: setup, sessions, health, the core settings with Home Assistant's
  token (applied without a restart), accounts, passwords, the audit log and the certificate's
  fingerprint; the core serves the built panel.
- The admin panel (`admin/`, Vue 3, Vuetify, vue-router and vue-i18n in British English): the first
  account, signing in, **Overview**, **Connection** (Home Assistant's address and token, the allowed
  hosts, announcement, the certificate's fingerprint),
  **Accounts** and the **Audit log**, built into the core's image. Its TypeScript types are
  generated from the Admin API's JSON Schemas. Checked in headless Chromium against the image, light
  and dark, wide and narrow; not yet in other browsers or with a screen reader.
- The panel's **Rooms and satellites** page: each satellite Home Assistant has, online or not, with its room, and
  each wake word with the character (pipeline) answering it. Wake words and assistants are set
  through the satellite's select entities as the non-admin user, then read back, with the
  satellite's configuration, and set again up to three times if they did not hold. A room set for a
  device applies to Seneschal's own tools only. The slots are found by the selects' translation
  keys. Checked on 17 December 2026 against the Home Assistant 2027.1 development image with Linux
  Voice Assistant 2.2.1 in a container (no real audio), in the panel in headless Chromium: two wake
  words and two assistants set as the non-admin user settled at the first try, and the room override
  applied. Not on a Voice PE or other ESPHome hardware. Each also shows the display
  clients that said it is theirs, connected or not, with what they can do.
- **Set up in Home Assistant** on the panel's **Setup** page: an HA administrator signs in through
  Home Assistant's own sign-in, with the panel as the client; with that sign-in the core adds each
  character's Wyoming entry HA lacks (confirming HA's discovery, or at the address the
  administrator gives), creates each character's pipeline or updates the one it made before, with
  Prefer handling commands locally off, then revokes the sign-in. Pipelines made by hand are left
  alone. The panel also lists the steps to do it by hand. Checked on 17 December 2026 in headless
  Chromium against the 2027.1 development image: HA's sign-in page, the return to the panel, an
  entry added by address, pipelines created then updated on a second run, hand-made ones untouched,
  and no token left in HA. The run also reloads the entry of a renamed character so HA shows its
  new name, and removes a deleted character's entry and Seneschal's pipeline once the administrator
  confirms. The Setup page starts by asking where speech runs, in plain words (ADR-013 point 4):
  **On this computer** (`all_local`: the compose file's `whisper` and `piper`, or servers on the
  host itself) or **On another computer** (`remote_speech`: its name or address, Home Assistant's
  to start with, with this computer's servers kept as the fallback unless unticked). **Look for
  them** asks each address what it offers (`POST /speech/profile`) and lists what answered, in
  order; for anything missing it says what to do: the compose command for this computer, or for
  Home Assistant's host that its Whisper and Piper apps need their ports entered under Network.
  **Use these** saves both server lists, leaving a list alone when nothing was found for it. It says first which
  servers in use now that would take out. The
  Speech page, linked from there, stays for adding and reordering by hand. Tested with fakes;
  Home Assistant's app settings wording was read in its frontend's source, not checked
  against a real install.
- The panel's **Characters** page: list, add, edit and delete characters (name, pronouns,
  description, language, accent colour, lore, and a voice chosen from those the TTS servers list,
  with speaker, volume and a spoken preview). An added character's endpoint starts at once on a free
  port and a deleted one's stops; a changed voice clears HA's TTS cache. A rename keeps the old
  program names until setup runs again, so the pipeline check still finds the character. The last
  character cannot be deleted. Checked on 17 December 2026 in headless Chromium against the 2027.1
  development image and Piper in a container: the voice list, a spoken preview, a character added
  and listening, renamed, deleted, then offered for removal on the Setup page. A voice Piper had not
  downloaded, or a Piper just restarted, missed the three-second first-audio limit; Piper
  (wyoming-piper) then failed to notice the closed connection and spun at full CPU until restarted.
  The preview now waits up to 60 seconds (replies keep the module's limit): a voice Piper had never
  used, on a freshly restarted Piper, was downloaded and spoken in about six seconds.
  **Check voice** on a character asks every server that offers its voice to speak it, so each has it
  downloaded and loaded, and shows each server's result. Seneschal also readies every character's
  voice on start, when a character's voice changes, and when a server that could not be reached
  comes back. **Responses**, per character, edits each locale's response pack, as lines grouped with
  their condition and weight or as JSON. Every outcome the modules declare is listed with its facts
  and what it says or falls back to. Each line previews, as markup and as spoken, and plays in the
  character's voice, with sample facts the administrator can change or leave out, or with real facts
  fetched by running a read-only tool (never one that changes anything). The page lists every name a
  line or condition can use, with what it gives, and flags misspelt names. A pack that would not
  load is not saved; a saved one is used at once. A new locale starts empty or from Seneschal's
  shipped lines; a character with no pack for a language says the plain lines. **Permissions**, in a
  character's editor, turn off skills or single tools; a request that needs one is refused in the
  character's words, naming the characters that may help. **Export** downloads a character as an
  archive of its folder (`meta.json` with the schema version and optional credits, `character.json`,
  `lore.md`, an optional `LICENCE`, its packs; ADR-024); **Import** shows what an archive holds,
  then adds it as a new character or replaces the one with its ID. **Sharing**, in a character's
  editor, sets the credits and licence. Portraits (`portrait.webp`, WebP, at most 1 MiB) live in
  the folder and travel in archives; the page shows them, and **Portrait and expressions**, in a character's
  editor, uploads one, also while the character is being added, or removes one. It takes a JPEG,
  PNG or WebP image; the browser shrinks and converts what is not already a WebP of at most 1 MiB.
  Safari cannot write WebP, so there only such a WebP can be chosen. **Expressions**, below it, lists what the
  assistant does and the moods of the character's lines, with how many lines have each, and takes a picture
  for any of them (`portraits/<name>.webp`, at most 16;
  [ADR-031](adr/ADR-031-mood-and-state-portraits.md)). None ships: the five characters have their portraits
  only.
- The shipped cast: Isabeau (the default, created at the first start), Peregrine, Bramblewick, Verity and
  Tumbletoe, each with lore, an English pack, a portrait and a stock Piper voice; the **Characters** page
  offers the ones not in use. Each says a Christmas line naming the feast in the great hall on
  Christmas Day (acceptance criterion 12, in tests). Their VCTK speakers were chosen from the
  dataset's notes, not heard.
- The secret scanner ([ADR-012](adr/ADR-012-security-model.md) point 12): CI's `secrets` job runs
  gitleaks, pinned by version and SHA-256, over the whole history; it found nothing when added.
- The licence check (SEN003, [ADR-015](adr/ADR-015-licence-and-dependencies.md)) in
  `scripts/lint.sh` and `pnpm check`: every direct runtime dependency has an approved entry in the
  dependency register, and every entry and package Seneschal ships (29 Python packages from
  `uv.lock`, 71 that reach the panel's build) is under a licence compatible with AGPL-3.0-or-later.
  `--report` prints each package's licence.
- The speaker ID service, `seneschal-speaker-id` (roadmap step 3, first part): its own image, with
  sherpa-onnx and Silero VAD, which downloads the CAM++ speaker model on first start and checks its
  SHA-256. It connects out to the core over WSS on the panel's port, pinning the core's certificate,
  with a pairing token stored hashed. On one host the compose file starts it beside the core, which
  pairs it through a shared volume, with a new token at each start; a service on another host is
  paired on **Speech**, which shows its token once. The core refuses a service of another
  version or a second one of the same kind, and shows its health once a pairing is in use. Checked
  on 17 December 2026 in containers on amd64: both ways of pairing connected, and a speech sample of
  about six seconds gave the same 512-value embedding twice while silence came back too short. Not
  yet: matching people, enrolment and the People page; not run on a Pi or arm64.
- People and identification (roadmap step 3, second part). The panel's **People** page adds,
  renames and removes people. It enrols a voice in the browser from at least three prompted
  sentences, each embedded by the speaker ID service. Only the voice profile is kept: the centroid
  of the embeddings, encrypted with the data key and bound to its person and speaker model. The
  recordings themselves are not kept. Each request's audio goes to the speaker ID service as
  speech-to-text hears it. The embedding is matched by cosine similarity, with a threshold and a
  margin set on the page. The utterance ledger joins the person to the conversation request. A
  follow-up keeps its person unless a confident match replaces them. Responders can say the
  person's name as `{person}`, and the default character's pack does. Match scores are kept for 30
  days and shown per person. A profile made with another speaker model matches nobody and is marked
  for enrolling again. Tested end to end with a stand-in speaker model through a character
  endpoint.
- Enrolment through a satellite, export and child confirmation (roadmap step 3, third part). The
  People page can start an enrolment through an online satellite: the person says the wake word and
  the sentence shown, the reply asks for the next, and after five the profile is made by itself.
  A sentence too unlike the prompt, or one the speaker ID service could not embed, is asked for
  again. Its embedding is held only while that enrolment lasts, at most 30 minutes. A person can be
  marked as a child; enrolling a child's voice, in the browser or through a satellite, needs the
  administrator's password each time, and the audit log records that it was confirmed. The page
  downloads everything kept about a person, as JSON: their details, voice profile and match
  scores. Tested end to end with a stand-in speaker model; not tried on a real satellite.
- Saying who you are, and asking (roadmap step 3, last part). "It's Sam", "this is Sam" or "I'm
  Sam", before or after a request, names the speaker when the voice does not; a voice that
  confidently matched someone else is kept, and the character says so first. A claim lasts for the
  conversation's follow-ups and never feeds a voice profile. A tool that needs a person (`any`)
  and has none asks "Who's asking?", or "Is that Sam or Alex?" when the voice was too close to
  call, and runs once answered; the question waits 30 seconds and one turn. A `voice` tool takes
  no claim. The People page sets what each tool needs. No shipped tool needs a person yet; the
  administrator can make one need it. Tested end to end with a stand-in speaker model; English
  claims only.
- Timers (roadmap step 4, first part), `core.skill.timers`. "Set a timer for ten minutes in the
  kitchen" starts it on the timer list of a kitchen satellite through `timer_list.create_timer`,
  from any room, and the reply names the room. Without a room, Home Assistant starts the timer on the
  satellite that was asked; a text request from the Home Assistant app is
  asked "which room?" and runs once answered. Sentences name rooms from Home Assistant's
  areas, and follow their changes. Seneschal stores no timer data. Checked live on 18 December
  2026 against the 2027.1 development image with two simulated Wyoming satellites, as the
  non-admin user: a timer named from the hall landed on the kitchen's list, the hall's own request
  was left to Home Assistant, and a request with no device asked for a room. While Home Assistant
  is reconnecting a satellite, its timer list cannot be read, so that room briefly has none. The
  Rooms and satellites page chooses which satellite holds the timers of a room with several; otherwise the first
  by name does. The Rooms and satellites page says that Home Assistant forgets timers when it restarts, so that
  they no longer ring unless the satellite is Linux Voice Assistant or its display client keeps a
  copy (design 10.1).

- Timers asked for in people's own words, in `core.skill.timers`: "time the eggs for six minutes", "no,
  fifteen", "five more minutes", "cancel that", "pause the other one", "is the pasta ready?", "cancel my
  timers". The timer that is meant is found on the satellites' lists, it is asked which when several fit, and
  Home Assistant's own agent does it, told in a sentence that finds that timer alone. A running
  timer is cancelled, paused or changed by its ID, so that this can be done to one of several that nothing tells
  apart. Tried by typed requests with five simulated satellites and the 2027.1
  development image, with timers, names and rooms made up at random: none changed that was not meant. Not
  tried by speech, nor with a real satellite.

- Ringing timers in several rooms (v2), in `core.skill.timers`: "set a ten minute timer and ring it in
  the study too", in two rooms, on a floor, everywhere or here; "tell me when the timer is done"; "only ring
  it here"; and "stop" for every room. In each other room the satellite says which timer has finished,
  then rings through its own **Timer ringing** switch, or repeats the words when it has none. Rooms nobody
  named are left out in their quiet times. The end-to-end tests announce a finished timer on a second
  simulated satellite; the switch is tested only against a fake, and nothing has been heard on a real
  satellite.

- Music Assistant (v2), `core.skill.music_assistant`: some music, artists, albums, playlists, radio
  stations, audiobooks and podcasts by name, similar music and more of what plays, shuffling, the queue,
  playing in a room, on a floor or everywhere, moving music between rooms, a sleep timer, favourites and
  what is playing, in the character's words. "My book" is the one that person was in, and the character
  asks when it cannot tell. It is off until switched on; the panel's **Music** page chooses speakers and,
  for each person, the Music Assistant user whose playlists and place in a book are used. "Play Abba"
  stays with Home Assistant where a room has one player it can choose. Tried by text with Music Assistant
  2.11.3 and the development version of Home Assistant 2027.1: three silent speakers, two groups, two
  users and a small library of files. Not tried with a streaming service, real speakers or speech.

- Mealie (v2), `core.skill.mealie`: what is planned to eat today or this week, planning a recipe or a meal
  without one, finding recipes by name or by what is in them, reading out what a recipe or a planned
  meal needs, and putting that, or a whole week's, on the shopping list, in the character's words. It
  knows "it" for what was last spoken of, and asks about names that are only similar. It is off until
  switched on; its list is chosen on the **Skills** page. Tried by text with Mealie 3.33.0; not with a large
  cookbook or speech.

- The weather (v2), `core.skill.weather`: what it is like and what it will be, today, on a day, in a part of
  one, at the weekend or this week; whether it will rain, snow, freeze or be windy, with the reason; when that
  starts and stops; whether an umbrella, a coat or sun cream is needed; how warm, windy or humid it is; and when
  the sun rises and sets. "And on Friday?" is about the last question. It is on from the start and uses the
  forecasts of the home's weather entities, also for the other places that the home has one for. Tried by text
  with the forecasts of six weather services and the development version of Home Assistant 2027.1; not with
  speech.

- The home's lists (v2), `core.skill.lists`: putting things on the shopping list, a to-do list or any other, several at
  once and for a day; what is on a list, whether something is, and what there is to do today; ticking things off,
  taking them off and clearing a list, which is asked about first. What people buy goes on the shopping list and what
  is to be done on the to-do list where nobody says which. "Undo that", "no, oat milk" and "no, the packing list" put
  right what was just done. A person can have a to-do list of their own, for "my list". It is on from the start, and
  works with every list that Home Assistant has. Tried by text with Home Assistant's own shopping list, a local list
  and Mealie's, through the development version of Home Assistant 2027.1; not with speech.

- Lights, heating and fans by how they are (v2), `core.skill.devices`: dimmer and brighter, a warmer or cooler white,
  the heating a degree up or down, and a fan faster or slower, in the room, another, on a floor or by name; "it" for
  what was just spoken of, to turn it off or on, or give it a value or a colour; everything in a room or at home off;
  and "undo that". It is on from the start, and changes only what is exposed to Assist and what direct tools may
  control. Tried by text with the demo devices of the development version of Home Assistant 2027.1; not with speech,
  nor with real lights or heating.

- The home's calendars (v2), `core.skill.calendar`: what is on today, on a day, in a part of it, this week or in a month,
  for everyone or one person; what is next; when and where something is; whether a day is free; and putting something
  on, with a question for a day or time that was not said. "And on Friday?", "no, at five" and "undo that" go on from
  there. A calendar can be one person's, and private: then only that person's voice hears it. It does nothing until the
  administrator chooses calendars on the Skills page. Tried by text with a local calendar and two that cannot be
  written to, through the development version of Home Assistant 2027.1; not with speech, nor with Google or CalDAV.

- Alarms, reminders and requests for later (v2), `core.skill.reminders`: setting one, once or on days of the week, for this
  room, another, a person or everyone; which there are; cancelling and moving one, or only its next time; "no, half
  past" and "cancel that"; and after a reminder "done", or saying it again later. They are events in one Home Assistant
  calendar, which the one-time sign-in can make, so they can be changed there too. An alarm becomes a timer of the
  room's satellite a minute before, and "snooze" has it ring again. Tried by text, and at their real times, with
  simulated satellites and a local calendar on the development version of Home Assistant 2027.1; not with speech or a
  real satellite. A display that can show them is sent each reminder that is due in its room, until somebody answers it
  there, on another display or by voice, and everything that is coming, which can be added to, changed and cancelled
  there. The **Displays** page switches either off. Tried with that same Home Assistant and Skyhold's
  core on the same computer, not on a display's own hardware. "Turn off the lights at ten" and "play the radio at eight
  every morning" are done at their time as if they had been said in that room then, with what the character may do; what
  nobody would understand is refused at once, and what did not work is said. Displays show those too, and can change
  and cancel them. Tried with the same Home Assistant and simulated satellites.

- Display clients (roadmap step 5, first part): the Surface API at 0.2 in
  [`protocol/surface/`](../protocol/surface/README.md), with its JSON Schemas, models and a
  reference client. The panel's **Displays** page names a display and pairs it with a satellite
  or an area, all of which can be changed later, and gives one code to paste into it. The display connects over
  WSS with its token, pinning the core's certificate, says who it is and what it can do, and is
  told where it is. One that speaks none of the core's versions, or a second connection on one
  pairing, is refused with the reason. Revoking a pairing disconnects its client. Tested through
  the reference client, and through an example client in Node that is written from the SDK's guide
  alone. Skyhold's plugin is the first real display client. It was tried on a development machine with
  typed requests, for apps, what plays, its volume and what sounds, and not with speech.
- Display voice commands (`core.skill.display`): 33 actions that any display may do have Seneschal's own
  sentences ([ADR-032](adr/ADR-032-words-for-any-display.md)), which a client declares by ID:
  apps, lists, cameras, searching, choosing from the screen and moving through it, recipes, what is playing,
  its volume, and ending an alarm. English only. Over 200 ways of saying them, and requests that must
  stay Home Assistant's, are tested as text; none was tried with real speech. "Open the lasagne", "what's on the
  shopping list" and "what's for dinner" reach a display only when Home Assistant does not understand them. A
  recipe's step and ingredients are said with their amounts in full. Those for what is playing and
  how loud also work for a speaker, put to Home Assistant in sentences it has; tried in text with Home
  Assistant 2026.12.4 and a stand-in for a speaker. A client's own commands
  become tools with its sentences. Either is aimed at the client named, else the one with the requesting
  satellite, else the one in the room, and among several at one that can do it now. "Stop" ends a sound
  on every display in the room before it is for anything that plays. The client's lists match at run time, however a name is written or heard. What is on its
  screen can be said by name, by place ("open the second one") or by a part of a name ("the Halfords
  one"), and the character asks which when several fit;
  an unavailable command gets the client's reason or outcome, and so does a refusal; context fills "close that"; "start the timer"
  or "start the pasta timer" accepts the targeted client's offer. A client's outcome keys are response-pack keys: one the
  characters already word, or its own, which the Responses page offers for wording. Every shipped
  character words the 42 replies that any display may give, which need no declaring. A client is told who asked only with a command that needs it, and only when
  that is switched on for it on the **Displays** page. A request tries every tool its words match, best first: in a room with no display
  that has the command, and for "stop" with nothing playing on the display, it goes on to the other tools
  and Home Assistant, and only when nothing understands it does the character say so. A display may ask which
  of several things was meant itself, answered in the same ways. Stale updates
  are dropped and limits enforced. A client
  that drops keeps its commands for a minute, answering that it is unavailable. Tested through the
  reference client. When several displays could, the character asks which, and the answer ("the
  hall one") sends it there. The **Displays** page lists a client's commands, with their
  sentences and whether they are available now, and switches any off for voice, while it is
  connected or remembered: what a client last declared is kept for the panel, forgotten when the
  administrator says so, when its pairing is revoked, or after 30 days without connecting
  (configurable, or never).
- The assistant's presence (`core.surface.display`): display clients are told
  which character is answering on their satellite, or on one in their room that has no display of its own,
  and what the assistant is doing, from the satellite's state in Home Assistant and the core's own work,
  with `speaking` delayed by a per-client offset. Clients that show text are sent what was heard and said,
  which the **Displays** page switches off for each. The core follows satellites with one
  `subscribe_entities` subscription, which a non-admin user may make (checked live). Tested with
  the reference client and a fake Home Assistant. The offset is set on the **Displays**
  page. `assistant.character` names the character's portrait, which avatar clients fetch over
  HTTPS with their token (design 11); its path changes with the portrait. It is sent as a request arrives and
  with its answer, again when the
  character changes and when a client connects, and `assistant.no_character` when it is deleted. It carries the
  character's expressions too, and `assistant.state` the mood of what is being said, in replies and in
  announcements (ADR-031). Tested through the
  reference client. Not yet: the 100 ms target measured on hardware.
- The world (roadmap step 6, first part): `world/` in the data directory, seeded with the
  Veilhaven (its lore, and world events: the Christmas feast, the Easter egg hunt, Midsummer lantern night and
  the three-day harvest fair), loaded and checked file by file, its problems on the
  health page. The calendar works out each day from its rules (fixed days, nth or last weekdays,
  days from Easter, dated days, lengths, and weekend substitutes), with the household's holidays
  read once a day from the Home Assistant calendar the world names (`calendar.get_events`), such as
  the Holiday integration's, which includes one-off holidays; checked live against the Holiday
  integration in the 2027.1 development image, and its weekend substitutes become days off. A
  calendar that cannot be read leaves the last holidays read, and the world degraded. Bridges map
  the season (in the hemisphere of Home Assistant's latitude, or the one the `world` settings
  name), the time of day, real days and world events to world facts, and, in their format, where
  the sun is and the moon's phase; `world` carries the next sunrise and sunset for packs. Holiday
  IDs come from the calendar's event names, with no code for any language. Each request's context
  carries `world`, which pack conditions read. The weather bridge follows Home Assistant's
  `weather` entities (one `subscribe_entities` subscription, only while a bridge names one), and
  the sun and moon bridges and sunrise and sunset follow the entities they name (`entity_ids`). An
  entity not in Home Assistant gives nothing; one that is there with no value degrades the world.
  The **World** page edits the world's name, credits, lore, calendar (the holiday calendar, and
  days and events by rule) and bridges (offering HA's weather and sun entities and moon sensors,
  whatever their names), and the home's hemisphere, shows today and the coming 60
  days, exports and imports the world as an archive, and restores the shipped world. A world whose
  files stop loading leaves the last one in use, with the problem on the page and the health page.

- The panel's **Skills** page: every installed module with what its manifest declares (kinds,
  version, tools, the hosts it may contact, its Home Assistant access, secrets, resources and
  languages) and its health, with a restart for one that failed to start. Each module can be
  switched off and on at once (acceptance criterion 9): one that is off is not started, so its
  tools and sentences go and its kind falls back as when it is down, it reports no health, and
  its settings are kept. The choice is the `modules` settings section, so it travels in settings
  exports, and each switch is in the audit log. Each module's settings are edited in a form built
  from its settings model's JSON Schema: switches, numbers, text, choices and ordered lists (one
  item per line, such as the speech servers), with JSON for anything else. A setting another
  page edits is a link to that page, and allowing what direct tools are denied by default shows a warning. Settings that do not
  validate, such as a speech server that is not `tcp://host:port`, change nothing and each
  problem shows beside its field; saved ones restart the module
  with them, and the form says if it is off or did not start.
- Sentences on the **Skills** page: every tool's sentences and where they come from, the
  administrator's own (checked before they are saved, matched at once, in the audit log and in
  backups). Tried in headless Chromium.

- Ending a conversation (design 6.5): "never mind" and "forget it" at any time, and "stop",
  "cancel" or "no thanks" while the character is listening for more, end it with a line of the
  character's own and run nothing, without asking Home Assistant. They end learning a voice from a
  satellite too. The **Phrases** page says when a request would do so. English only; not tried on a
  satellite.
- Several requests in one sentence (design 6.6): "turn off the lights and play some jazz", "set a timer for the
  eggs for five minutes and one for the rice for ten" and the like are taken apart and answered in turn, when all
  of it is understood. An emergency comes first, an answer may have requests after it, and "never mind" or
  "that's all" may end a request. The **Phrases** page shows each request of a sentence. English only. Tried by
  text with a development version of Home Assistant 2027.1, Music Assistant and Mealie: of over a thousand
  sentences with one request, none is cut. Not tried with speech.
- Saying the last reply again (design 6.5): "say that again", "sorry, what?", "I didn't catch that" and the
  like repeat it word for word for five minutes, and a question waits for its answer again. "Read that
  again" is for an open recipe, or for what was read out last. The **Phrases** page says when a request
  would do so. English only; not tried on a satellite.
- Listening for more after a reply (design 6.5, [ADR-033](adr/ADR-033-listening-for-more.md)), so that the
  next request needs no wake word: set for each satellite on the **Rooms and satellites** page, and by default only where
  the satellite's own display can end the wait and nothing plays in the room. What nothing takes then
  gets no answer. Whether a request came then or after the wake word is told from the satellite's states.
  Tested with a simulated satellite and display, whose states follow Home Assistant's source; not tried on a
  satellite.
- The panel's **Phrases** page: phrases of the administrator's own and what each is treated as
  (design 9.1), with what it would do; trying a request, which names the phrase, the tool and
  arguments, or what Home Assistant makes of it, without running it; and what Home Assistant
  understands, as examples and as every sentence built into it. The examples are tested against
  Home Assistant's own sentences. Tried in headless Chromium.

- The panel's **Speech** page: the speech-to-text and text-to-speech servers in the order they are
  tried, each marked when it failed the module's last call, with the module's health, and the
  speaker ID service's health. Servers are added (`tcp://host:port`), moved and removed, and saved
  into the module's settings, which restarts it. **Check** asks a server with Wyoming's `describe`
  what it offers: its programs, their languages, and how many models or voices are installed.
  **Test** has a speech-to-text server transcribe a sentence in a character's own voice, and shows
  what it heard and how long it took; not yet tried with a real server.
  Tested with fake Wyoming servers. The servers are edited here only: the **Skills** page links
  to it. **Find servers** looks on the LAN for three seconds: Wyoming services announced over zeroconf (as servers started with `--zeroconf` are), the compose file's
  `whisper` and `piper` services, and Home Assistant's host on ports 10300 and 10200, where its
  Whisper and Piper apps answer once their ports are published. Each answer is asked what it
  offers, Seneschal's own character endpoints are left out, and each found server can be added to
  the kind it offers. A server found by several addresses is listed once, by its host name if it
  has one, and is not offered again when it is already in use under another. The Setup page points to it. Tested with fake servers announced over
  zeroconf on one machine; servers announced from other machines were not tried.

Checked live on 16 December 2026 against the Home Assistant 2027.1 development image, with
Whisper and Piper in containers, on amd64 only: the image, and the compose stack, answered an
audio request (transcript, delegation, speech) and text requests through a real Assist pipeline;
the cache clear after fallback audio worked, and HA discovered an announced character and offered
it for confirmation; the satellite deployment started against a virtual audio server and Home
Assistant added it with its encryption key, after refusing a wrong one
([spike notes summary](#spike-results), S15 below). Nothing has run on a Pi or a real satellite.

Revised on 2026-12-13 after a design review: v1 is for one household first, installed from one
container image; speech comes from upstream Wyoming servers on any host; speaker ID uses
sherpa-onnx; settings live in the database; the Surface API stays at 0.x; displays get a portrait
with the assistant's state; and Home Assistant 2027.1 is the lowest supported version.

Revised on 2026-12-16: the speaker ID service became a separate, paired service in its own image, on
the core's host by default or beside the upstream STT, so the core's image has no ML library;
Seneschal's own file formats are plain JSON; a maths skill with measurement conversions joined v1;
observability uses OpenTelemetry (ADR-022); and Speech-to-Phrase and the closed-vocabulary Pi 4
profile were dropped: every install has a free-speech speech-to-text, and a Pi 4 core uses one on
another host or a slower model on the Pi. A person may also say who they are, and a tool that needs
a person asks when the voice is not enough (design 6.5 and 7.3). v1 ships a satellite deployment,
Linux Voice Assistant's image with its settings chosen (design 3.6, spike S13).
**Prefer handling commands locally** is now a setup requirement (off), not a choice per character,
and spike S14 tests hidden request tokens between pipeline stages.

Revised on 2026-12-17: a character's folder and its archive share one layout with a schema version
in `meta.json` (ADR-024). Characters share one world (ADR-025, design 5.5): shared lore, a calendar
with holidays from Home Assistant and a repeating background story, and bridges from real facts, for
response packs in v1 (roadmap step 6); person notes, relationships and guardrails with the LLM in
v2; memory in vx; none of it built yet. Prose such as lore is Markdown in files of its own: a
character's lore is in `lore.md`, which is built.

## v1 acceptance criteria

Where each of [the design's criteria](seneschal.md#18-v1-acceptance-criteria) stands. "In CI" means
in tests on every pull request; those against a real Home Assistant use a simulated satellite and
simulated speech servers. What only hardware or people can show has a checklist under
[qualification](qualification/README.md), and none of those has been run.

| #   | Criterion                               | In CI                                                                                                            | Still to show                                                                 |
| --- | --------------------------------------- | ---------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| 1   | A character answers through a satellite | Against a real Home Assistant                                                                                    | [Real satellites](qualification/satellites.md)                                |
| 2   | Two characters on one satellite         | Two characters' words and voices, against a real Home Assistant; assigning both to one satellite, against a fake | [Real satellites](qualification/satellites.md)                                |
| 3   | People, known and unknown               | With a fake speaker ID service                                                                                   | [Real voices and rooms](qualification/satellites.md)                          |
| 4   | Timers in Home Assistant's lists        | Starting one in a named room and asking about it, against a real Home Assistant                                  | [Real satellites](qualification/satellites.md)                                |
| 5   | A display's commands and offers         | With the reference client                                                                                        | [A real satellite with any display](qualification/satellites.md)              |
| 6   | The portrait speaks with the satellite  | With the reference client; no reply holds a cue                                                                  | [A real satellite with any display](qualification/satellites.md)              |
| 7   | All-local, and a core on a Pi 4         | Nothing                                                                                                          | [All-local](qualification/all-local.md), [a Pi 4](qualification/core-pi-4.md) |
| 8   | Whatever stops, the rest goes on        | Each server, the speaker ID service and a display stopped in turn, all fakes                                     | [All-local](qualification/all-local.md)                                       |
| 9   | What the panel changes is audited       | Every change the criterion names                                                                                 | Nothing                                                                       |
| 10  | Secrets, voice data and refusals        | Every route, and a whole run searched for secrets and audio                                                      | Nothing                                                                       |
| 11  | Installing and upgrading                | The image and the compose file: the core installed, then upgraded in place                                       | The other services, in [all-local](qualification/all-local.md)                |
| 12  | Christmas, days off and the world       | The Christmas lines, the 2027 days off, and exporting and importing the world                                    | Nothing                                                                       |

Besides these, v1 waits for the panel's design, the documentation site (roadmap step 8) and a first
tagged release, which is also the first run of the release pipeline.

## Next

1. The maintainer finishes reviewing the design.
2. The spikes that need hardware or people, each now with a container baseline below: S3 on real
   satellites (wake words, false accepts), S5 on a real speaker and display, S6 on real voices and
   rooms, S7 with household recordings and TV audio, S9 on a Pi 5 and a Pi 4 (including which
   speech-to-text model meets the Pi 5 target), S13 on a computer that also plays media. The Pi 5
   parts and S13 are non-blocking (design 16): they run when the hardware is available. The ADRs
   were accepted before these ran; a result that contradicts one leads to a new ADR that supersedes
   it.
3. v1 in the order of [the roadmap](seneschal.md#15-roadmap).

## Spike results

Run on 13 and 14 December 2026 on a desktop-class amd64 development machine, against throwaway
Home Assistant containers (2026.12.2, and the development image 2027.1.0.dev202612130220) and,
for S12, a Home Assistant OS virtual machine (2026.12.2), with simulated character endpoints and
satellites, synthetic speech and public recordings. Nothing
here was measured on a Raspberry Pi, a real satellite, a real microphone or a household's
voices; the rows marked "baseline" are starting points for the hardware runs, not results.

| Spike                       | Result                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| S1 (amd64 only)             | Speaker ID (sherpa-onnx, CAM++, Silero VAD): 10–45 ms per command, about 140 MB. Piper through its Wyoming server: first audio of a ten-word reply in about 0.1 s. faster-whisper small int8: 1.2 s per short command; base int8 0.6 s; tiny int8 0.3 s. The small model's time suggests the Pi 5 target in design 14.3 is at risk; S9 on a Pi 5 decides.                                                                                                                                                                                                                                                                                                                                              |
| S2 (done in software)       | The Wyoming sequence works as the design assumes; the conversation request arrives 2–3 ms after the transcript, and simultaneous requests correlate except identical text on one endpoint (then `unknown`, as designed). Delegation under Seneschal's own ID works; the owner rule is already in 2026.12.2; a ULID chosen by the caller is replaced; HA's own agent never asks for a follow-up, but the shared ID resolves "turn it off". HA's TTS cache and a non-admin `tts.clear_cache` behave as documented. All three entities stay available while the endpoint is down.                                                                                                                         |
| S3 (partly, no hardware)    | Linux Voice Assistant 2.2.1 in a container, with virtual audio: the non-admin user sets two wake words and two characters through the select entities, and each synthesised wake word reached its own character. Once, HA and the satellite disagreed after setting four selects at once; Seneschal reads the configuration back. A model placed in `custom_wake_words/` is offered only after HA restarts (HA reads the folder once); selecting it as the non-admin user made the satellite download it. Real microphones, false accepts and the Voice PE not tested.                                                                                                                                 |
| S4 (done, stock voices)     | Alignments work on stock voices when both loading and synthesis ask for them; timings sum exactly to the audio. `noise_w_scale` 0 fixes durations; the waveform varies unless `noise_scale` is 0 too. Custom voices not tried.                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| S5 (baseline)               | Linux Voice Assistant with a virtual sound card: HA marks the satellite `responding` within about 20 ms of the reply becoming audible (one case 90 ms), and leaves it about 190 ms after the audio ends. A virtual sink cannot show drift; real speakers, the display hop and the Voice PE not tested.                                                                                                                                                                                                                                                                                                                                                                                                 |
| S6 (baseline)               | CAM++ on public read speech (LibriSpeech), households of four plus unenrolled guests, with simulated rooms: at most 1% guests accepted and 1% people confused, 95 to 99% of clean 1 to 2.5 s clips identified, but 45 to 80% of far-field ones; the rest are `unknown`, not wrong. Threshold about 0.45, margin 0.05 to 0.1. Enrolling through the satellite did not help in simulation. No children, no real rooms.                                                                                                                                                                                                                                                                                   |
| S7 (baseline)               | A microWakeWord model for a new phrase, trained on a CPU without a GPU in about 50 minutes from 3000 synthetic clips and the published negative sets, with no household recordings: 3.7% false rejects and no false accepts in 5.3 hours of held-out speech at its chosen cutoff. Delivered through HA to Linux Voice Assistant, it woke on 6 of 6 phrases in two unseen voices and never in 10 minutes of read speech, but on 6 of 12 similar-sounding phrases, so adversarial negatives are needed. Linux Voice Assistant renames a downloaded wake word, and HA's select then shows no wake word until it is chosen again. The augmentation data limits such models to non-commercial personal use. |
| S8 (done)                   | The administrator sign-in, pipeline creation and revocation work; revoking ends the access token at once. The panel must be reached by a host name or a private address.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| S9 (baseline)               | End of speech to first reply audio, through HA 2026.12.2, a prototype core and upstream servers limited to 4 CPUs: p50 2.8 s with faster-whisper small int8, 2.0 s base int8, 1.7 s tiny int8, 1.6 s the upstream default ONNX model, 1.8 s Speech-to-Phrase. HA's end-of-speech wait is 1.1 s of each (0.7 s at the satellite's aggressive setting, 1.7 s relaxed). Speaker ID 40 ms, HA's agent under 10 ms, first TTS audio under 130 ms; the ledger matched every request. Core with speaker ID about 100 MB. arm64 images exist for every server; no Pi timings.                                                                                                                                  |
| S10 (done, synthetic)       | Since dropped: Speech-to-Phrase is no longer supported (ADR-013). Speech-to-Phrase 1.4.3 takes Seneschal's templates as custom sentences in HA's intents format. Synthetic speech: 14 of 14 and 12 of 14 phrases right with two voices; anything else gives an empty transcript, never a wrong command. Wildcard templates are never heard. Upstream has moved to a rewrite.                                                                                                                                                                                                                                                                                                                           |
| S11 (done, simulated)       | On the 2027.1 development image, Wyoming-protocol satellites have timer lists; voice, delegated and cross-room timers, the subscription and registry reads all work as the non-admin user. Lists survive a satellite reconnect but HA does not resend running timers to it; they are lost on an HA restart.                                                                                                                                                                                                                                                                                                                                                                                            |
| S12 (done, virtual machine) | On Home Assistant OS (HA and the Supervisor 2026.12.2), a local app announced two character endpoints through the Supervisor's discovery: the second replaced the first, so one app can announce only one Wyoming service. Adding each endpoint through HA's manual Wyoming flow with an administrator's token worked, titled by character; accepting the discovery as well duplicated an endpoint. The HA app therefore announces nothing and **Set up in Home Assistant** adds its characters. `backup_exclude` kept files out of the app's backup.                                                                                                                                                  |
| S14 (done)                  | On HA 2026.12.2 and the 2027.1 development image, a token of zero-width characters passes unchanged from the transcript to the conversation request and from the reply to the text-to-speech request, as prefix or suffix, also with streamed text-to-speech (HA sent the whole reply as one chunk). A changed token makes HA's TTS cache miss; the same token hits. A non-admin user can read pipelines, including the local-handling setting. With local handling on, a token-prefixed transcript is not matched by HA's sentences and reaches the character. Not seen: how the Assist dialog, the app, satellites and screen readers show the characters                                            |
| S15 (implementation check)  | The core's image against HA's 2027.1 development image with Whisper and Piper in containers: an audio request was transcribed, delegated with Seneschal's own conversation ID and spoken; text requests and a follow-up worked. Found and fixed: the TTS voice lookup timed out on Piper's large voice list. Confirmed: HA replays cached fallback audio for the same text until `tts.clear_cache`, which the core now calls once a server is back With the core on the same Docker network as HA, its zeroconf announcement produced a Wyoming discovery awaiting confirmation, titled by character.                                                                                                  |

## Unverified assumptions about Home Assistant

Every Home Assistant behaviour the design relies on is listed, with what it was checked against,
in [the Home Assistant document](integrations/home-assistant.md#facts-the-design-relies-on).
Those checked only against the development branch, and those marked for a spike, are to be
confirmed before relying on them.

## Deferred

- **To v2:** the Home Assistant app; importing and training wake words, with sample recording;
  TOTP and passkeys for administrators (built,
  [ADR-027](adr/ADR-027-two-step-sign-in.md)); app skills (Music Assistant and Mealie built); ringing
  timers in several rooms (built); the LLM.
- **To vx:** avatar performances, with speech synthesised at reply time, the speech cache and
  Seneschal's own Piper server (`tts.piper`,
  [ADR-016](adr/ADR-016-speech-at-reply-time.md)).
- **To the future:** a Debian package and a Python package; a stable
  module API for third-party modules.

## Needs a display's own project

Skyhold's voice plugin, its hub as a satellite, its timers from Home Assistant's timer lists and
the character on its screen are planned in
[Skyhold's repository](https://github.com/Chris-McQuiggan/Skyhold). Seneschal depends on none of
them, and no real display client exists yet.
