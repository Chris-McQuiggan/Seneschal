# ADR-018: aiohttp for HTTP and WebSockets

## Status

Accepted

Date: 2026-12-13; accepted 2026-12-16

## Context

The core serves the Admin API and the admin panel's static files over HTTPS, the Surface API
over WSS, and approved wake-word models over HTTPS. It is a client of Home Assistant's WebSocket
API, of app APIs (v2) and of an OpenAI-compatible LLM server (v2). It runs Wyoming servers
(character endpoints) and Wyoming clients (upstream STT and TTS), and announces the character
endpoints on the LAN. It must stay light on a Pi 4, typed under pyright strict, and
validate with Pydantic at every boundary ([ADR-002](ADR-002-python-strictly-typed.md)).

## Decision

1. **aiohttp** (Apache-2.0) for every HTTP and WebSocket server and client in the core: one
   library for both directions, asyncio-native, typed, mature on arm64, and the library Home
   Assistant itself is built on.
2. Requests and messages are validated by Pydantic models in a thin, shared helper; JSON Schemas
   for `protocol/` and the admin panel are generated from the same models.
3. **Wyoming** with the `wyoming` library (MIT), for character endpoints and upstream clients.
4. **LAN announcement** with `zeroconf` (LGPL-2.1-or-later), advertising each character endpoint
   as a Wyoming service.
5. The admin panel's TypeScript types are generated from the JSON Schemas at build time.

## Consequences

### Benefits

- One HTTP dependency for everything; low memory.
- Familiar to Home Assistant contributors.

### Costs

- No automatic OpenAPI documentation; the JSON Schemas take its place.
- Routing and validation helpers are ours to write.
- An LGPL dependency, which is compatible but must stay a separate, replaceable library.

## Alternatives Considered

### FastAPI or Starlette with uvicorn

Generated OpenAPI and dependency injection, but more dependencies, more memory, and a separate
HTTP client still needed.

### Litestar

Well typed, but a larger framework than a single-household service needs.
