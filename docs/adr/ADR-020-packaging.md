# ADR-020: Packaging and installation

## Status

Accepted

Date: 2026-12-13; accepted 2026-12-16; point 4 amended on 2026-12-28: a display hub that controls
its own sound sets up its own satellite

## Context

Households install self-hosted software in different ways: Home Assistant OS users install Home
Assistant apps; others run Docker or Podman, often beside other services; some run plain Debian
or Raspberry Pi OS; developers run from a checkout. Every installation needs upstream Wyoming
speech-to-text and text-to-speech servers, which an installer should be able to set up, on the
core's host or another. The core must contain no ML library; the speaker ID service does. v1 is for
one household first, and each route is release work to build, test and document.

## Decision

1. **Two container images in v1, released together.** The core and the speaker ID service are
   Python wheels built with `uv`, and the admin panel is built into the core's wheel. The image
   `seneschal` runs the core and contains no ML library; `seneschal-speaker-id` runs the speaker ID
   companion service ([ADR-003](ADR-003-module-system.md)). Both are for amd64 and arm64, run as an
   unprivileged user with a health check, and are CPU only
   ([ADR-013](ADR-013-deployment-profiles-and-hardware.md)).
2. **A compose file** runs both images: the core with its data volume, and with the key that wraps
   the data key as a secret outside that volume; and the speaker ID service, which pairs with the
   core by itself through a volume only the two share, so a single-host install needs no pairing
   step. To run the speaker ID service beside an upstream STT on another host, the administrator
   starts `seneschal-speaker-id` there (for example in the same compose file as faster-whisper) with
   the core's address and a pairing token, which the panel shows as a snippet to paste, and removes
   the local one. Optional profiles add upstream speech servers from their projects' own images:
   faster-whisper on CPU or CUDA, and Piper's Wyoming server. The profiles are optional: the setup
   wizard also finds servers already on the LAN, on any host.
   - The faster-whisper profile's model is chosen at install with one setting in the compose file's
     environment file: `fast` (the default) or `accurate`, or any model name the server accepts.
     `fast` is the model that meets the Pi 5 target (spike S9 on a Pi 5 chooses it, and until then
     it is the server's default model); `accurate` is a larger one, best on a GPU host. Changing it
     is an edit and a restart of that container. The core neither chooses nor switches upstream
     models: the panel shows the model each server reports.
3. **The Home Assistant app (v2)** is a thin wrapper of the same images:
   - Its one container runs the core and the speaker ID service, paired through the app's private
     storage.
   - Character endpoints listen on HA's internal app network, one port per character. The
     Supervisor keeps one discovery message per app and service, so it cannot announce one
     endpoint per character: a second announcement replaces the first (spike S12). The app
     therefore announces none; **Set up in Home Assistant** adds each character's Wyoming entry,
     through HA's manual Wyoming flow with the app's host name and the character's port, using
     the administrator sign-in it already needs for pipelines, and removes the entry of a deleted
     character. HA titles each entry with the character's name. The panel also shows these as
     manual steps.
   - The panel is available through HA's ingress to HA administrators, and on its own address.
   - It does not use the Supervisor's Home Assistant API access (`homeassistant_api`), which acts
     as an administrator; it uses Seneschal's non-admin HA user
     ([ADR-012](ADR-012-security-model.md)).
   - HA's backups of it leave out voice data and the key that wraps the data key
     (`backup_exclude`).
   - It maps Home Assistant's configuration folder so that it can deliver wake-word files
     ([ADR-011](ADR-011-wake-word-training.md)).
   - Speech comes from Home Assistant's own Whisper and Piper apps, or from
     servers elsewhere; the setup wizard finds them. Their models are chosen in their own
     settings.
4. **A satellite deployment (v1).** A second compose file runs Linux Voice Assistant's upstream
   image (Apache-2.0), pinned by digest, as an ordinary Home Assistant satellite on any Linux host
   with a microphone and speaker: host networking, a fixed device name,
   the host's PipeWire or PulseAudio socket, and noise suppression, with a guide to PipeWire's
   echo cancellation. Seneschal builds no satellite image and writes no satellite code. (Amended
   2026-12-28.) A display hub that controls its own sound sets up its satellite itself, in its own
   project: only the hub knows what else it is playing, and what its screen shows of the satellite. To
   Seneschal it is a satellite like any other.
5. **Deferred:** a Debian package and a Python package, for running the core outside a container
   (design 15, Future). Developers run the core from a checkout with `uv`.
6. **Releases** are built in CI on a version tag: wheels and images, with signed checksums (as
   Skyhold signs its releases). Installing and upgrading from the image with the compose file are
   tested in CI. The panel reports a newer release; installing it is an image pull (or, from v2,
   the HA app store).

## Consequences

### Benefits

- One route to build, test and document in v1, which runs on any Linux host with Docker or
  Podman.
- The HA app reuses the images, so adding it later adds a wrapper, not a build.
- The core's image has no ML library, and speaker ID can move to a stronger host without
  reinstalling the core.
- Upstream speech servers can sit beside the core or on any other host, chosen per server.
- A Linux computer becomes a satellite from a tested file, with no satellite code to maintain.

### Costs

- Home Assistant OS users wait for v2, or run the images on another host.
- Two images to build, sign and test, and two containers even on one host.
- Hosts without Docker or Podman are not served until the deferred packages exist.
- The compose profiles and the satellite deployment track other projects' images and their
  options; a change in Linux Voice Assistant's options needs a Seneschal release.
- A display hub's project repeats part of the satellite's setup. (Amended 2026-12-28.)
- The HA app (v2) shares the host with Home Assistant, which leaves less room on a small board
  (spike S9).

## Alternatives Considered

### Four routes in v1: the HA app, container images, a Debian package and a Python package

Covers every common way of running Home Assistant-adjacent software from the start, but four
routes to build, test and document before the first household uses any of them.

### The Home Assistant app first

Reaches Home Assistant OS users, the largest group, but ties the first release to an
administrator sign-in for adding every character (the Supervisor's discovery announces only one
service per app, S12), and to sharing a small board with Home Assistant.

### Seneschal's own satellite

One process could share the hub's microphone and speaker with its display directly, but it means
owning wake-word detection, audio processing and the ESPHome protocol, which Linux Voice
Assistant already provides.

### Leaving the satellite to each client

Less for Seneschal to test, but every display client would solve the same audio settings, and a
plain Linux host would have no tested route. (Amended 2026-12-28.) A hub that controls its own sound
has to solve them anyway, so point 4 leaves it to such a hub, and only to that.

### An apt repository

Standard `apt upgrade`, but a repository to host and sign; revisit with the deferred Debian
package.
