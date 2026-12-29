"""Metrics (ADR-022 point 2), served for Prometheus at `/metrics` when the administrator turns it
on, to a monitoring token.

They are recorded from the request spans as they end, so that what is measured is what is traced:
how long each step takes, requests per character and per outcome kind, fallback lines used, and
speaker ID results (known, unknown, too short); companion service connections as they are
welcomed; and each health component's state and each upstream server's availability, read when
scraped. Metric names start with
`seneschal_` and are 0.x (ADR-019). No metric has a person label, and none records a room
(ADR-022 point 5).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from urllib.parse import urlsplit

import seneschal_telemetry as telemetry
from opentelemetry.exporter.prometheus import PrometheusMetricReader
from opentelemetry.metrics import CallbackOptions, Observation
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, generate_latest
from pydantic import BaseModel, ConfigDict, Field

from seneschal import __version__

MONITORING_SETTINGS = "monitoring"
CONTENT_TYPE = CONTENT_TYPE_LATEST
#: Seconds: from a fast template match to a slow upstream server.
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)
STATES = ("ok", "degraded", "down")
#: A speaker_id span's outcome, as its result label.
SPEAKER_RESULTS = {
    "speaker.known": "known",
    "speaker.unknown": "unknown",
    "speaker.too_short": "too_short",
}


class MonitoringSettings(BaseModel):
    """Monitoring the administrator turns on (ADR-022); everything is off by default."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Serve `/metrics` for Prometheus, to a monitoring token.
    prometheus: bool = False
    #: An OTLP/HTTP receiver's base address, such as `http://collector.example:4318`, to push
    #: spans and metrics to; empty sends nothing. Takes effect at the next start.
    otlp_endpoint: str = Field(default="", max_length=500, pattern=r"^(https?://[^\s]+)?$")


class Metrics:
    def __init__(
        self,
        states: Callable[[], Mapping[str, str]],
        export: MetricReader | None = None,
        servers: Callable[[], Iterable[tuple[str, str, bool]]] = lambda: (),
    ) -> None:
        self._states = states
        self._servers = servers
        self.registry = CollectorRegistry(auto_describe=True)
        self._reader = PrometheusMetricReader(registry=self.registry, scope_info_enabled=False)
        self._provider = MeterProvider(
            resource=Resource.create(
                {
                    "service.namespace": telemetry.SERVICE_NAMESPACE,
                    "service.name": "seneschal-core",
                    "service.version": __version__,
                }
            ),
            metric_readers=[self._reader] if export is None else [self._reader, export],
        )
        meter = self._provider.get_meter("seneschal", __version__)
        self.step_duration = meter.create_histogram(
            "seneschal.step.duration",
            unit="s",
            description="How long each step of a request took",
            explicit_bucket_boundaries_advisory=BUCKETS,
        )
        self.requests = meter.create_counter(
            "seneschal.requests",
            description="Requests answered, by character and outcome kind",
        )
        self.fallbacks = meter.create_counter(
            "seneschal.fallbacks",
            description="Times a character's fallback line was spoken instead of speech",
        )
        self.speaker_results = meter.create_counter(
            "seneschal.speaker.results",
            description="Speaker ID results: known, unknown or too short, never who",
        )
        self.companion_connections = meter.create_counter(
            "seneschal.companion.connections",
            description="Companion services welcomed, by kind: more than one is a reconnection",
        )
        meter.create_observable_gauge(
            "seneschal.component.state",
            callbacks=[self._observe],
            description="1 for each component's current state: ok, degraded or down",
        )
        meter.create_observable_gauge(
            "seneschal.upstream.up",
            callbacks=[self._observe_servers],
            description="1 if an upstream server answered its module's last call, else 0",
        )

    def _observe_servers(self, _options: CallbackOptions) -> Iterable[Observation]:
        for module, server, up in self._servers():
            yield Observation(1 if up else 0, {"module": module, "server": server_label(server)})

    def _observe(self, _options: CallbackOptions) -> Iterable[Observation]:
        for component, state in self._states().items():
            for each in STATES:
                yield Observation(
                    1 if state == each else 0, {"component": component, "state": each}
                )

    def exposition(self) -> bytes:
        return generate_latest(self.registry)

    def shutdown(self) -> None:
        self._provider.shutdown()


def server_label(uri: str) -> str:
    """A server's address as a label: its scheme, host and port, never a user or password."""
    try:
        parts = urlsplit(uri)
        host = parts.hostname or ""
        port = f":{parts.port}" if parts.port is not None else ""
    except ValueError:
        return "invalid"
    if ":" in host:
        host = f"[{host}]"
    return f"{parts.scheme}://{host}{port}" if parts.scheme else uri.rsplit("@", 1)[-1]


class MetricsProcessor(SpanProcessor):
    """Records metrics from request spans as they end, into the core's current `Metrics`."""

    def __init__(self, metrics: Callable[[], Metrics]) -> None:
        self._current = metrics

    def on_end(self, span: ReadableSpan) -> None:
        if span.start_time is None or span.end_time is None:
            return
        self._metrics = self._current()
        attributes = span.attributes or {}
        seconds = (span.end_time - span.start_time) / 1e9
        self._metrics.step_duration.record(seconds, {"step": span.name})
        character = attributes.get("seneschal.character")
        character = character if isinstance(character, str) else ""
        if span.name == "conversation" and span.parent is None:
            outcome = attributes.get("seneschal.outcome")
            kind = "none"
            if isinstance(outcome, str):  # by what it is about: `ha` for `core.ha.done`
                kind = outcome.removeprefix("core.").split(".", 1)[0]
            self._metrics.requests.add(1, {"character": character, "outcome": kind})
        if span.name == "speaker_id":
            outcome = attributes.get("seneschal.outcome")
            if isinstance(outcome, str) and outcome in SPEAKER_RESULTS:
                self._metrics.speaker_results.add(1, {"result": SPEAKER_RESULTS[outcome]})
        if span.name == "tts" and attributes.get("seneschal.fallback") is True:
            self._metrics.fallbacks.add(1, {"character": character})
