# ADR-009: Display clients through a generic Surface API

## Status

Accepted

Date: 2026-12-13; accepted 2026-12-16; points 2, 3, 5, 6 and 7 amended on 2026-12-28: the
administrator says where a display is, in the panel; Seneschal has the words for what any display may
do ([ADR-032](ADR-032-words-for-any-display.md)); a display can pass a request on, or ask which of
several things was meant; a display shows the satellites in its room, and what was heard and said, and
may end its own satellite's listening ([ADR-033](ADR-033-listening-for-more.md)); and what a display
needs of its own project is written there

## Context

Voice should be able to control what a display shows ("open the pancake recipe", "close that"),
accept what it offers ("start the timer"), and drive an avatar on it. Skyhold is one such display
and plans a provider-neutral assistant reached through a plugin in its own repository; others may
follow. Seneschal and each display must work without the other, and Seneschal should not depend
on any display's specifics (its command IDs, layouts, zones or docks). A display decides for
itself what voice may do on it.

## Decision

1. **One generic API.** This repository owns the **Surface API**: JSON Schemas in
   `protocol/surface/` and a reference client. It stays at 0.x until the v1 release, and clients
   and the core are upgraded together. At 1.0, with v1, it gains compatibility rules and a
   conformance kit a client can run in its own CI
   ([ADR-019](ADR-019-api-versioning.md)).
2. **Outbound, paired, declared.** A display client connects to the core over WSS with a pairing
   token and declares its instance and its capabilities (`display`; `avatar`; `media`, for a client
   that plays media and can duck it). (Amended 2026-12-28.) Where it is, with which satellite or in
   which area, the administrator says when pairing it and can change later, and the core tells the
   client: the setting is in one place, and a client needs no Home Assistant IDs. Everything a
   client needs in order to connect is one code to paste.
3. **Clients declare their own voice commands**: ID, argument schema, sentence templates per
   locale, and result outcomes. `core.skill.display` registers them as tools for that client. A
   matched command is invoked on the client, which checks it against its own rules and returns a
   result. Seneschal holds no client-specific command IDs or sentences and never reaches a client
   any other way (for example through its MQTT topics). (Amended 2026-12-28.) What any display may do
   has sentences of Seneschal's, and a client declares it by name alone
   ([ADR-032](ADR-032-words-for-any-display.md)). Words such as "stop"
   may be for a display, a timer or a speaker, and only each of them knows whether it has anything
   to do with them. So a client may answer that a request was not for it: Seneschal goes on to its other tools
   that understand the words and then to Home Assistant, and says the client's answer only when nothing else
   understands them. A client may also ask which of several things was meant; the character asks, and the
   answer goes back to the client.
4. **Context and offers.** A client reports what it shows (for "close that") and the actions it
   has ready (offers, such as a recipe step's timer), which voice can accept. Because what it
   shows changes, a client may update its commands, their availability and its sentence lists'
   values at any time while connected, and Seneschal applies each update before the next
   request.
5. **Presence.** Avatar-capable clients receive the character, the assistant's state and the
   character's files, and performances from vx ([ADR-010](ADR-010-avatar-vrm-and-performances.md)).
   (Amended 2026-12-28.) A client is told what happens on its own satellite, and on those in its room
   that have no display of their own, since a room's display is where people look. One that can show
   text is also sent what was heard and what the character says, so that a mishearing is plain. That is
   on unless the administrator switches it off for the display. It covers only what was said aloud
   there, never who said it, and nothing is kept.
6. **Display hubs as satellites.** A display that also listens is an ordinary HA satellite plus a
   display client paired with it; how it is a satellite is its own business. (Amended 2026-12-28.)
   One that can stop its satellite listening says so, and people can then go on without the wake word
   ([ADR-033](ADR-033-listening-for-more.md)).
7. **No client code here.** A client's integration lives in its own repository, with what that
   project decides about it. (Amended 2026-12-28.) This repository holds no plans for a client: what
   one needs of Seneschal is in the Surface SDK's guide.

## Consequences

### Benefits

- Each project works without the other; the contract between them is versioned and tested.
- A client's own permission model stays in charge of what voice can do on it.
- New displays need no change to Seneschal.

### Costs

- Clients write and maintain sentence templates for what is peculiar to them. (Amended 2026-12-28.)
- During 0.x the core and its client are upgraded together; from 1.0, releases must agree on a
  Surface API version range.
- Dynamic tools (registered at run time) need the same validation and permission checks as
  declared ones.

## Alternatives Considered

### A Skyhold-specific skill with Skyhold's command IDs

Simpler for one client, but couples Seneschal to Skyhold's internals and breaks when they change.

### Seneschal drives displays over MQTT directly

Bypasses each display's own exposure rules, and gives no path for performances or offers.

### A stable 1.0 Surface API from the start of v1

Any client could rely on it at once, but it would fix the contract, and a conformance kit for it,
before the first client has shown what it needs.
