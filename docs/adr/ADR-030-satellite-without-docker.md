# ADR-030: The satellite straight from its makers

## Status

Proposed

Date: 2026-12-28

## Context

[ADR-020](ADR-020-packaging.md) point 4 runs Linux Voice Assistant from its makers' container image,
pinned by digest, on any Linux host. That suits a computer that has Docker already. It suits a display
hub less: Docker is a second root service and a large download, for one Python program.

The program does not need it. Its image is itself Debian 13, and everything it depends on is published
ready-built for 64-bit Intel and Arm. The makers publish each release as source on GitHub. There is no
package, and releases are not signed. Two of the last five needed changes from people who had set it up.

Skyhold has decided that its hub becomes a satellite this way, and that it gives the satellite its sound,
so that one place sets every level
([its decision](https://github.com/Chris-McQuiggan/Skyhold/pull/22)). It needs a script that a program
can run, whose output may end up in a log.

## Decision

1. **Two ways, one setup script.** The makers' image stays the way for a computer with Docker, as
   ADR-020 describes. On Debian and systems made from it, the script can instead fetch the same release
   from the makers' project, and what it depends on from the Python package index. Seneschal still writes
   no satellite code and publishes no satellite package.
2. **Root runs nothing that was downloaded.** Root installs Debian's packages, makes a user for the
   satellite, and writes its service. That user fetches, builds and runs the rest. It has no other rights:
   it reaches its own files, the network and one sound socket. While it runs it cannot change its own
   program, and while it fetches it cannot read its key.
3. **A tested release, and any other by choice.** The script names the release it was tested with, by the
   commit it was made from, and installs that one. The administrator can move to any other. The script then
   says that it was not tested.
4. **Always a way back.** The version before is kept. One that does not start is replaced by the one that
   ran, without being asked. Nothing updates by itself.
5. **The host may own the sound.** Given a socket, the satellite uses the speaker and microphone offered
   there, and the script changes no sound settings. Lowering other sound and cancelling echo are then the
   host's work.
6. **The key is shown only when asked for,** never as part of a setup, in either way of running it.

## Consequences

### Benefits

- A display hub becomes a satellite with no container service.
- Fixes reach a satellite when its makers publish them, with no release of Seneschal.
- The satellite can reach less than in the container, which runs as the user whose sound it shares.
- A hub can control every level, and lower its own sound at the right moment.

### Costs

- Two ways to test. CI sets up both, the second in a Debian 13 of its own, with virtual sound.
- Only the satellite's own release is fixed by its commit. What it depends on is whatever its makers allow
  at the time, so two computers set up on different days can differ.
- Releases are unsigned. Trust rests on GitHub and the Python package index, and the satellite does have
  the microphone.
- A release that changes its start script or its options may need a change here first. Going back covers
  the time until then.

## Alternatives Considered

### Only the container

One way to test, and the one its makers support. An appliance would carry Docker for one program.

### Only without Docker

One way to test as well. But it works only on Debian and what is made from it, and a computer that already
runs containers has no reason to change.

### A Debian package of the satellite

Easy to install and update, and it can be signed. Seneschal would then build and publish someone else's
program for two processors, and every fix would wait for that.

### Pinning everything it depends on, with checksums

Two computers would always be the same. The list would need renewing for every release, so moving to a
version that was not tested, which is the point of point 3, would not work.
