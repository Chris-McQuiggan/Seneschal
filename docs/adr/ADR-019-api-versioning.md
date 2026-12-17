# ADR-019: API versioning

## Status

Accepted

Date: 2026-12-13; accepted 2026-12-16

## Context

Seneschal has several contracts with different owners on the other side: display clients in other
repositories (the Surface API), modules (the module API), the bundled admin panel (the Admin API),
the speaker ID service (an internal wire format), administrators' files (settings exports, response
packs and character archives), and external protocols it does not own (Wyoming, Home Assistant's
WebSocket API). v1 is for one household first: one display client, built-in modules only, and a
companion service released with the core.

## Decision

1. **0.x until the v1 release.** An owned API stays at version `0.MINOR` while v1 is being
   built. A 0.x change may break; the core and its consumers are upgraded together, and the
   handshake requires the same 0.x version on both sides.
2. **From 1.0**, an API carries a version `MAJOR.MINOR`, independent of Seneschal's release
   version. The Surface API moves to 1.0 with the v1 release, once v1 is feature complete. The
   module API stays internal, at 0.x, until third-party modules are supported.
   - A **minor** version only adds: optional fields, new message types or tools a peer may ignore,
     new outcome keys.
   - Anything else is a **major** version: removing or renaming, changing a meaning or a type,
     making something optional required.
   - **No support period is promised** for an older major. Each release's notes say which majors
     the core accepts, and the panel names clients on a major it no longer accepts.
3. **Tolerant readers.** Receivers ignore unknown fields and unknown message types (logged at debug
   level), and validate the fields they know strictly, from 0.x on.
4. **Handshake** (Surface API). The client's first message, `hello`, lists the versions it speaks,
   and its name and version. The core answers `welcome` with the chosen version and its own
   version, or `incompatible` with the versions it supports, then closes. During 0.x the versions
   must match exactly. From 1.0 the core chooses the highest common major and the lower of the two
   minors, and each side uses only features up to the agreed minor.
5. **Schemas.** JSON Schemas are generated from the Pydantic models into
   `protocol/<api>/v<major>/` (`v0` during 0.x), with a changelog. CI checks that the committed
   schemas match the models and, from 1.0, that nothing in a major changed incompatibly against
   the last release.
6. **Module API.** `seneschal.api` is internal during 0.x: a manifest names the version it was
   written for, and the core starts only modules written for its own. From 1.0 it follows semantic
   versioning: a manifest names the major and the lowest minor it needs, and deprecated names stay
   for the rest of the major, with warnings.
7. **The companion wire format** is internal: the core and its companion services are released
   together, so it carries no compatibility promise. A companion service reports its version when it
   connects, and the core refuses any other, saying why in the panel.
8. **Admin API.** Private to the panel bundled with the same release, so it carries no
   compatibility promise; its paths start with `/api/v1/` so a public API can be added later.
9. **Settings exports and character archives** carry a version; older ones are migrated on
   import ([ADR-014](ADR-014-admin-panel-and-config.md)). Character folders and archives carry
   one `schema_version`, in `meta.json`, and packs carry none of their own (amended by
   [ADR-024](ADR-024-character-folders-and-archives.md)).
10. **External protocols** are tracked, not versioned by us: the core declares the lowest Home
    Assistant version it supports (2027.1) and checks it on connecting, and uses the `wyoming`
    library version that Home Assistant ships.

## Consequences

### Benefits

- Nothing is spent on compatibility while v1 is being built, and interfaces can still change
  while the built-in modules and the first client show what they need.
- 1.0 marks the project's own readiness, not an outside event such as a second client.
- Tolerant readers and the handshake are there from the start, so moving to 1.0 adds rules, not
  machinery.
- Breaking changes are visible in review and, from 1.0, caught by CI.

### Costs

- During 0.x a display client cannot be upgraded on its own schedule.
- From 1.0, compatibility checks to maintain in CI. Whether an older major keeps working after a
  new one is decided per release, so clients cannot count on a fixed window.

## Alternatives Considered

### Full versioning from the start

Clients could upgrade on their own schedule from the start, but compatibility rules would bind
APIs whose shape is still changing during v1.

### 1.0 when a second consumer appears

Avoids compatibility work for a single client, but ties stability to an outside event rather than
the project's readiness. v1 being feature complete is when the APIs are meant to be stable.

### A promised support window for older majors

Clients could plan upgrades, but it is a commitment a small project cannot guarantee. Release
notes say what each release accepts instead.

### Version in the URL only

Fine for request and response APIs, but WebSocket APIs negotiate once per connection and need a
handshake anyway.
