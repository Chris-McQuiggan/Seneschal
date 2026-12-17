# ADR-002: Python, strictly typed

## Status

Accepted

Date: 2026-12-13; accepted 2026-12-16

## Context

Strong types and correct date handling are required (Skyhold uses TypeScript with Temporal). The
core must run on a Raspberry Pi 4.

The core is mostly asynchronous network I/O: Wyoming endpoints, Home Assistant's WebSocket API,
the Surface and Admin APIs. Its latency budgets (design 15: routing and responding under 50 ms)
do not need a compiled language, and model work runs in other processes. What ties the core to a
language is the libraries it embeds:

- **hassil**, Home Assistant's sentence-template matcher, which exists only in Python. The template
  intent module must match sentences exactly as Home Assistant does, since modules, clients and
  administrators write templates in its format; a port would have to follow every upstream
  change.
- **wyoming**, the protocol's reference library. The protocol is simple enough to reimplement, but
  the library tracks Home Assistant's changes.

Other components run in their own processes and weigh less: the speaker ID service
(sherpa-onnx, which also has Go, C and Node bindings), the v2 trainer (microWakeWord and
TensorFlow, Python only), and upstream speech servers such as Piper, which Seneschal reaches over
Wyoming and never imports. The Home Assistant voice ecosystem, where contributors are likely to
come from, works in Python.

## Decision

- Python 3.12 or later for the core and its companion services. A later Home Assistant integration
  follows Home Assistant's own Python version and dependency pins instead.
- **Types are enforced, not optional:** pyright in strict mode on every package in CI, no
  untyped definitions, `Any` only behind a reviewed `# pyright: ignore` with a reason.
- **Pydantic v2 at every boundary:** settings and their JSON exports, manifests, API messages,
  stored records. Nothing crosses a boundary as an untyped dict. JSON Schemas for the admin panel
  and for `protocol/` are generated from these models.
- **Dates and times use `whenever`** (MIT, inspired by Temporal): `Instant` for moments,
  `ZonedDateTime` for local display, `TimeDelta` for durations. The standard `datetime` is
  allowed only at library edges and converted at once. Stored instants are epoch milliseconds,
  as in Skyhold.
- `uv` for environments and locking, `ruff` for linting and formatting, `pytest` with coverage
  gates.

## Consequences

### Benefits

- hassil and wyoming are used as Home Assistant uses them, with no port to maintain.
- One language for the core and its companion services.
- Strict pyright plus Pydantic gives compile-time and runtime checking close to TypeScript's.
- `whenever` gives Temporal's model (instant versus zoned versus plain) with DST-safe arithmetic.

### Costs

- Python is slower and heavier than Go or Rust; the core must stay disciplined (asyncio, no ML
  imports) to stay light on a Pi 4.
- Strict typing of some ML libraries needs stub files or typed wrappers.

## Alternatives Considered

### TypeScript

The strongest alternative: Skyhold and the admin panel are TypeScript, so the core, the panel and
the shared protocol types would be one language, with Temporal for dates and Zod for validation.
But hassil and the Wyoming library would have to be ported and kept in step with Home Assistant,
and the trainer would stay Python. The protocol types are already shared without it: the panel's
types are generated from the Pydantic models' JSON Schemas.

### Go

A small static binary suits a Pi 4. But hassil would stay Python, so the project would be two
languages with an IPC boundary inside every request that uses templates.

### Rust

`ort` and candle can run ONNX and Whisper models, but hassil and wake-word training cannot leave
Python. Same two-language cost as Go, with a steeper learning curve for contributors.
