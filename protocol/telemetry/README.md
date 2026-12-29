# Seneschal telemetry

The structured log line the core and the speaker ID service write, as
[ADR-022](../../docs/adr/ADR-022-observability.md) point 3 describes. This folder holds the Python
package `seneschal_telemetry` (the `LogLine` model, its JSON formatter and a test recorder) and
[the JSON Schema](log-line.schema.json) generated from the model: draft 2020-12, with an `$id` at
the file on the release branch and the schema's version in its title.

## A log line

One JSON object per line on standard output. With `SENESCHAL_LOG_FORMAT=text` a service writes
plain text instead, for a developer.

| Field                                                         | Holds                                                              |
| ------------------------------------------------------------- | ------------------------------------------------------------------ |
| `timestamp`                                                   | RFC 3339 in UTC, with milliseconds                                 |
| `severity_text`                                               | `DEBUG`, `INFO`, `WARN`, `ERROR` or `FATAL`                        |
| `body`                                                        | The message                                                        |
| `trace_id`, `span_id`                                         | The request's trace and span, as hex, while one is current         |
| `service.name`, `service.version`                             | `seneschal-core` or `seneschal-speaker-id`, and its version        |
| `service.namespace`                                           | Always `seneschal`                                                 |
| `exception.type`, `exception.message`, `exception.stacktrace` | For an error with an exception                                     |
| `seneschal.logger`                                            | The Python logger, such as `seneschal.core.app`                    |
| `seneschal.module`                                            | The module a line is about, by ID                                  |
| `seneschal.character`                                         | The character a line is about, by ID                               |
| `seneschal.outcome`                                           | An outcome key                                                     |
| `seneschal.health`                                            | `ok`, `degraded` or `down`                                         |

No other field is allowed. Field names follow OpenTelemetry's log data model and semantic
conventions, so common log shippers read them. Seneschal's own fields are added to a log call by
their full names: `log.info("started", extra={"seneschal.module": "core.skill.clock"})`.

## The rules it keeps

A log line never holds audio, transcripts, embeddings, match scores, people's names or IDs,
secrets or tokens (ADR-022 point 5). The schema has no field for any of them, and both test suites
check every line they log against it, so a field that is not in the schema fails the build. The
message (`body`) is free text: a log call must not put any of them there either.

## Versions

The schema is 0.1 and may change between releases until Seneschal's APIs reach 1.0
([ADR-019](../../docs/adr/ADR-019-api-versioning.md)). After changing `LogLine`, run
`uv run python scripts/telemetry_schema.py`; a test fails while the committed schema is out of date.
