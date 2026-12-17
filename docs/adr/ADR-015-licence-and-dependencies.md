# ADR-015: Licence and dependency policy

## Status

Accepted

Date: 2026-12-13; accepted 2026-12-16

## Context

The project must be suitable for open source and match Skyhold, which is AGPL-3.0. Voice stacks
mix licences: Piper's maintained package is GPL-3.0, python-zeroconf is LGPL, models have their
own terms (including the terms of the data they were trained on), and some avatar runtimes are
proprietary. Installers may also set up separate servers (upstream speech-to-text and
text-to-speech servers) that Seneschal does not include.

## Decision

1. Seneschal is **AGPL-3.0-or-later**, including any later Home Assistant integration.
2. Every runtime dependency, bundled model and asset is listed in a **dependency register**
   (`docs/dependencies.json`) with its licence, purpose, a replacement note (what we would use
   instead), and status (`proposed` until the maintainer approves it). The register lists direct
   dependencies; a licence report generated from the lock file (`uv.lock`) lists every transitive
   one. CI is to fail on an unregistered or unapproved direct dependency, or on any dependency
   whose licence is not allowed (not yet set up). GPL-3.0 and LGPL dependencies are compatible
   with AGPL-3.0; proprietary or non-commercial ones are not allowed in what ships.
3. **Models** record the model's own licence and, where known, the licence of the data it was
   trained on.
4. **Separate servers an installer can set up** (faster-whisper, Piper's Wyoming
   server) are listed in the register's `deployment` section: they are not part of
   Seneschal, but their licences are still checked and shown to the administrator.
5. Models and voices the admin supplies are their responsibility; the panel shows a file's
   embedded licence metadata where it has one (VRM, Piper voice cards).
6. Everything Seneschal ships for its default character (name, packs, portrait) is original or
   under a licence allowing redistribution. Its voice is a stock Piper voice that the character
   names and the TTS server downloads; the register records that voice's licence and, where
   known, its training data's.

## Consequences

### Benefits

- Consistent with Skyhold; network use of modified versions must share source.
- Every licence an installation ends up with is known before it ships.

### Costs

- Some companies will not embed AGPL code.
- Model licences, and their training data's, take research to establish.

## Alternatives Considered

### Apache-2.0 or MIT

Easier to embed, but inconsistent with Skyhold and offered no benefit the project needs.
