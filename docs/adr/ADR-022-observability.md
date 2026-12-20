# ADR-022: Observability

## Status

Accepted

Date: 2026-12-16; accepted 2026-12-16; point 3 amended on 2026-12-20: log lines, spans and
metrics also carry `service.namespace`, and the core is `seneschal-core`

## Context

Each request crosses Home Assistant, the core, the speaker ID service (possibly on another host),
upstream Wyoming servers and Home Assistant again, within a few seconds. The design's latency
budgets (design 14.3) and spikes S1 and S9 need per-stage timings; administrators need to see why
a request failed or was slow; and the health of the core should be visible where the household
already looks, in Home Assistant.

The design already keeps a trace per request in SQLite, shown on the panel's **Traces** page,
with transcripts redacted. Most households run no observability stack, but some run Grafana,
Prometheus, Tempo or Jaeger. Requests carry biometric and personal data (audio, transcripts,
embeddings, people's names) that must never leave the core's control (design 13), and a person's
recognition over time amounts to presence tracking, which [ADR-007](ADR-007-room-from-device.md)
rules out.

Home Assistant and the Wyoming servers emit no OpenTelemetry, so their time appears only as gaps
between Seneschal's own spans.

## Decision

1. **Traces with OpenTelemetry.** The core and the companion services create spans with the
   OpenTelemetry API: one trace per request, with a span for each step (speech-to-text, speaker ID,
   the utterance ledger, intent, each tool, delegation to Home Assistant, the responder,
   text-to-speech) and each call to another service.
   - **Locally, always.** A span processor of the core's own writes spans to the request trace
     store in SQLite, which the panel's **Traces** page reads, with the retention of design 13.
     No collector is needed.
   - **Across the companion connection.** The trace context travels in each request to a companion
     service (W3C `traceparent`). A companion service sends its finished spans back to the core over
     its existing connection, so it needs no exporter or network settings of its own.
   - **Export, off by default.** The administrator may add an OTLP endpoint (HTTP with protobuf)
     in the panel; spans then go there as well.
2. **Metrics with OpenTelemetry.** Counters and histograms: request latency per stage, requests
   per character and per outcome kind, speaker ID results as totals (known, unknown, too short),
   fallbacks used, upstream server and Home Assistant availability, companion service reconnections.
   - Served as a Prometheus endpoint, `/metrics`, by the core's own HTTP server, and optionally
     sent by OTLP. Both are off by default.
   - Metric names start with `seneschal_` and are 0.x: they may change between releases until
     the project's APIs reach 1.0 ([ADR-019](ADR-019-api-versioning.md)).
3. **Structured logs with a defined schema.** JSON lines on standard output through Python's own
   logging and a formatter of the project's own, so that a line leads to its trace. OpenTelemetry
   log export may follow later.
   - **Field names follow OpenTelemetry's log data model and semantic conventions**, not a
     vendor's: `timestamp`, `severity_text`, `body`, `trace_id`, `span_id`, `service.namespace`
     (always `seneschal`), `service.name` (`seneschal-core` or `seneschal-speaker-id`),
     `service.version`, and for errors
     `exception.type`, `exception.message` and `exception.stacktrace`. Elastic's Common Schema has
     been merging into these conventions, so Elastic and common log shippers read them.
   - **Seneschal's own fields** use a `seneschal.` prefix: `seneschal.module`,
     `seneschal.character`, `seneschal.outcome`, `seneschal.health`, and others added to the
     schema as needed. Spans and metric attributes use the same names.
   - (Amended 2026-12-20.) The resource of the spans and metrics the core sends carries the same
     `service.namespace`, `service.name` and `service.version`, so a collector can group a
     service's logs, spans and metrics and tell Seneschal's services from others. The core's
     `service.name`, `seneschal` before, is `seneschal-core`, so that it names the service and not
     the namespace.
   - **One JSON Schema for a log line**, in `protocol/telemetry/`, with no additional fields
     allowed. The test suite validates every line it logs against it, which also enforces the
     export rules in point 5: a field that is not in the schema fails the build.
   - The schema is 0.x, like the metric names.
4. **Health that Home Assistant can read.**
   - `/healthz`: unauthenticated liveness for the container health check; it says only whether
     the core is up.
   - `/api/health`: a JSON summary (overall state; each module, companion service, upstream server
     and the Home Assistant connection with `ok`, `degraded` or `down` and a reason), which Home
     Assistant's built-in RESTful sensor can poll. No custom integration is needed.
5. **What leaves the core.** Exported spans, metrics, logs and the health summary carry IDs,
   timings, module and character names, outcome keys, health states and error types. They never
   carry audio, transcripts, embeddings, match scores, people's names or IDs, secrets or tokens.
   No metric has a person label, and no metric records a room together with a time. Redacted
   transcripts and match scores stay in the local trace store only, as before. A test checks
   every exported attribute against an allowlist, and every log line against the log schema.
6. **Access.** `/metrics` and `/api/health` need a monitoring token, issued in the panel, shown
   once, stored hashed, revocable, and valid for nothing else. Home Assistant's RESTful sensor
   and Prometheus send it as a bearer token.
7. **Not included.** No error tracker that sends data off-site (exceptions are recorded on spans,
   and any OTLP receiver can take them); no continuous profiler (py-spy is documented for
   developers); no bundled Grafana, Prometheus or tracing backend.

## Consequences

### Benefits

- A standard trace model instead of an in-house one, with spans that follow a request into the
  speaker ID service on another host.
- The latency budgets and spikes measure the same spans that run in production.
- Households with Grafana, Prometheus, Tempo or Jaeger connect Seneschal without code; others
  see the same traces in the panel.
- Home Assistant can show Seneschal's health on a dashboard and alert on it, with no custom
  integration.
- Logs, traces and metrics share IDs and attribute names, so one request can be followed through
  all three, in Grafana, Elastic or the panel, without mapping per installation.

### Costs

- Four runtime dependencies, about a few megabytes in the core and the speaker ID service.
- Every new span attribute and metric must pass the export allowlist; a slip there would leak
  personal data off the host.
- Home Assistant and the Wyoming servers remain gaps in each trace.
- Metric names are a contract for anyone who builds dashboards on them, even at 0.x.

## Alternatives Considered

### Keep the in-house trace format

No dependencies, but the same span model written by hand, no standard export, and no context
across the companion service connection without inventing one.

### Elastic Common Schema for logs

Well supported by Elastic and its shippers, but a second naming scheme beside the OpenTelemetry
names that spans and metrics already use, and ECS is merging into OpenTelemetry's conventions
anyway. Elastic's `ecs-logging` library would also be a dependency.

### Prometheus client alone, without OpenTelemetry

Simple metrics, but traces would still need a separate model, and two instrumentation styles in
one codebase.

### OTLP export over gRPC

The most common OTLP transport, but gRPC is a heavy dependency on a Pi; OTLP over HTTP carries
the same data.

### Sentry or a similar error tracker

Good exception reports, but it sends data off-site by default, and exceptions on spans already
reach any OTLP receiver the administrator chooses.

### A health sensor through a custom Home Assistant integration

Richer entities, but Seneschal has no custom integration in v1
([ADR-001](ADR-001-home-assistant-assist-backbone.md)), and the built-in RESTful sensor suffices.
