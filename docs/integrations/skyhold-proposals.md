# Proposals for Skyhold

[Skyhold](https://github.com/Chris-McQuiggan/Skyhold) plans a provider-neutral voice assistant
for its v2, reached through a plugin, with the hub as the assistant's microphone and speaker.
These are suggestions for how Skyhold could work with Seneschal, written up for Skyhold's own
process (its ADRs, its plugin document approval and its maintainer's decision). Nothing here
changes Skyhold by itself, and Seneschal depends on none of it: Seneschal speaks a generic Surface
API ([ADR-009](../adr/ADR-009-display-clients-and-surface-api.md)) that any display can use. The
plugin, if built, is Skyhold's and lives in Skyhold's repository. Until Seneschal's v1 release, the
API stays at 0.x, and the plugin and Seneschal are upgraded together; v1 brings 1.0 and its
compatibility rules ([ADR-019](../adr/ADR-019-api-versioning.md)).

## P1. A `voice` plugin kind and voice exposure

- A plugin of kind `voice` has its command requests evaluated as the `voice` channel, not
  `plugin`, under the instance's grants.
- Voice exposure is decided per command, so that Skyhold alone decides what voice may do: opening
  and closing widgets, returning home, the timer commands, recipe navigation, and opening web
  widgets. Skyhold's admin-set command exposure (its ADR-037) then lets an administrator open or
  close each one for voice.
- The plugin declares Skyhold's voice-exposed commands to Seneschal over the Surface API, each with
  an argument schema and sentence templates per locale that Skyhold owns, so that Seneschal needs
  no Skyhold command IDs or sentences.
- As the screen changes, the plugin updates its commands' availability and its sentence lists'
  values (the recipes on screen, in order), so that what can be said follows what is shown.
- The plugin reports what is shown (for "close that") and Skyhold's open offers, such as
  `timers.suggest` recipe-step timers, so that accepting one by voice starts its timer with the
  offer's origin.
- The plugin answers each command, and each accepted offer, with an outcome key from a
  character's response pack where one fits (`timer.started` for a timer it starts), or keys of
  its own (`widget.opened`, `media.paused`) with a neutral line, which Seneschal's administrator
  can word for each character.
- A `voice` plugin may ask for media ducking while the room's satellite listens or speaks.

## P2. Timers from Home Assistant's timer lists

([Seneschal ADR-008](../adr/ADR-008-timers-in-home-assistant.md))

Home Assistant keeps voice timers in timer lists, one per satellite, which every satellite,
dashboard and automation can see ([from 2026.12, and for every kind of satellite from
2027.1](home-assistant.md#timers)). If Skyhold's timers lived there too, every room's
timers would be visible and controllable everywhere, with no timer service in Seneschal. The
suggestion keeps every timer feature Skyhold has today.

- **Source.** Skyhold's timer service gains Home Assistant's timer list for the hub's own
  satellite as its backing store, through the Home Assistant plugin, following the pattern
  Skyhold's ADR-023 set for lists: the external service is authoritative, and the core owns the
  shape, the commands and the configuration. The built-in local service stays the default when
  no Home Assistant timer list is configured.
- **Everything else unchanged.** Touch start, pause, add time and cancel, the alarm takeover,
  sounds, notifications, `timers.suggest` offers and the MQTT timer topics work as today; commands
  are routed to Home Assistant's timer list actions.
- **Other rooms.** Skyhold can show other satellites' timers (an option), read from their timer
  lists.
- **Offline.** The core keeps a copy of its own satellite's list:
  - running timers keep counting and ringing while Home Assistant is unreachable, and can be
    dismissed locally;
  - a timer started while disconnected runs locally and is created in Home Assistant with its
    remaining time on reconnection; local changes and dismissals are sent then;
  - Home Assistant holds timer lists in memory, so after a Home Assistant restart Skyhold creates
    its running timers again;
  - only the hub's own satellite's list is copied, so no timer is restored twice.
- **Ringing.** The satellite and the panel both know a timer finished; Skyhold decides which plays
  (for example the panel's alarm, with the satellite's own sound off), under its one-audible-source
  rule.

## P3. The avatar as a glance element

([Seneschal ADR-010](../adr/ADR-010-avatar-vrm-and-performances.md))

- The avatar is an element of the ambient layout, like the clock or weather, not a fixed dock
  slot. Its recommended zones are stretch and adult, and the default layout places it in the
  stretch zone at the top of the screen. There it is visible from across the room, holds no
  controls (the stretch zone allows none that exist only there), and stays on screen when an app
  takes the adult zone.
- It shares its band with other glance elements through slots, and can be moved, resized or
  removed in edit mode like any element.
- It binds to an `assistant.presence` capability (character, state and portrait; a performance
  stream later, when Seneschal offers performances) that the plugin provides from Seneschal's
  Surface API messages, so the element is first-party renderer code and no plugin UI runs in the
  renderer. A VRM renderer would use three.js and
  `@pixiv/three-vrm` (both MIT), registered in Skyhold's own licence report.
- The dock keeps a small assistant indicator (state only) in the shared zone, where any future
  control such as tap-to-talk would go.
- Off by default on a Pi 5 until a frame-time spike passes; a portrait-only mode is always
  available.

## P4. Plugin sandboxing (the container question)

Skyhold's plugins run as one Electron utility process each, under Node's permission model: writes
are confined, reads are not, and the network is not restricted, which is why third-party plugins
are unsupported. Moving plugins into stronger isolation is the right direction. The question is
whether that should be OCI containers.

| Option                                  | Isolation                                                           | Cost on a Pi 5 appliance                                                                                            |
| --------------------------------------- | ------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| Today: Electron utility process         | Writes only                                                         | None                                                                                                                |
| OS sandbox (bubblewrap or systemd unit) | Filesystem, network, process, memory (namespaces, seccomp, cgroups) | No images. Runs plain Node rather than Electron's. Linux only, which suits the kiosk; `dev-stub` keeps today's host |
| Rootless Podman containers              | The same, plus image-level reproducibility                          | Images to build, sign, ship in the `.deb` and update. Container start time. Podman on every dev machine             |

The isolation that matters comes from the same kernel features either way. The missing piece in
both cases is **network enforcement**: each sandboxed plugin gets no network except a socket to a
small egress proxy in the shell, which allows only the hosts in its manifest's `network` (and
`lan`). That proxy is needed whether or not containers are used.

**Recommendation:** a Skyhold ADR for an OS-sandbox plugin host with the egress proxy, behind the
existing `SdkConnection` boundary so that the core does not change. Keep rootless containers as a
possible second host for heavy or untrusted third-party plugins later, once there are any. The
manifest's `network` and `memory` declarations become enforced limits. The media path
(ADR-019) moves from a `MessagePort` to a socket, which needs its own measurement on a Pi 5.

## P5. The hub as a satellite

**Decided (Skyhold's ADR-048).** An administrator can make the hub a satellite from Skyhold's admin
remote. Skyhold ships a reviewed copy of [Seneschal's setup](../../packaging/satellite/README.md) and runs
it [without Docker](../../packaging/satellite/README.md#without-docker)
([ADR-030](../adr/ADR-030-satellite-without-docker.md), proposed). The hub owns the sound: it offers the
satellite one speaker and one microphone (`--sound-from`), sets its volume, lowers media and alarms while
it listens or speaks, and cancels echo. `--status`, `--check`, `--update`, `--back` and `--key` serve its
page. The proposal was:

- The hub acts as an ordinary Home Assistant satellite, so that any assistant built on Home
  Assistant Assist (Seneschal or another) can use it: Linux Voice Assistant as its own service
  beside Skyhold (Skyhold's plugins may not start processes), with its own Home Assistant device.
  Seneschal's satellite deployment (a compose file running Linux Voice Assistant's upstream image,
  tuned for a hub, with [a setup script](../../packaging/satellite/README.md)) is one way: Skyhold can
  ship it in its image or start it beside itself (Seneschal design 3.6). The script needs nothing
  from Skyhold: it finds the kiosk's user from the screen's session, and its echo cancellation
  follows the audio output chosen in Skyhold.
- As an ESPHome-protocol satellite it gets a timer list in Home Assistant (P2), two wake words and
  two assistants.
- Skyhold's audio rules (one audible source, ducking) apply to the satellite's listening and
  speaking.
- When pairing with Seneschal, the plugin names this satellite's Home Assistant device, so that
  replies to it also reach the panel: the answering character and its state now, and performances
  once Seneschal offers them.
