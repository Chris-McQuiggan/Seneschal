"""OTLP export, cut to what may leave the core (ADR-022 points 1 and 5)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from aiohttp import web
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.trace import StatusCode

from seneschal.core.export import ExportStatus, HeadersError, allowed, parse_headers
from seneschal.core.metrics import Metrics
from tests.test_admin_api import Api, free_port
from tests.test_permissions import ask


async def test_spans_leave_the_core_cut_to_the_allowlist(api: Api) -> None:
    received: dict[str, list[bytes]] = {"/v1/traces": [], "/v1/metrics": []}
    keys: list[str | None] = []

    async def take(request: web.Request) -> web.Response:
        received[request.path].append(await request.read())
        keys.append(request.headers.get("X-Api-Key"))
        return web.Response(content_type="application/x-protobuf", body=b"")

    app = web.Application()
    app.router.add_post("/v1/traces", take)
    app.router.add_post("/v1/metrics", take)
    runner = web.AppRunner(app)
    await runner.setup()
    port = free_port()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    core = api.core
    assert "export" not in core.health().components
    try:
        status, _ = await api.call(
            "PUT",
            "/api/admin/settings/monitoring",
            {"value": {"prometheus": False}, "otlp_headers": "X-Api-Key: k-123"},
        )
        assert status == 200
        await core._start_export(f"http://127.0.0.1:{port}/")  # pyright: ignore[reportPrivateUsage]
        with core.tracing.tracer.start_as_current_span(
            "probe", attributes={"seneschal.character": "x", "seneschal.transcript": "secret"}
        ) as span:
            span.add_event("exception", {"exception.message": "it was Ada"})
            span.set_status(StatusCode.ERROR, "it was Ada")
        await ask(api, "seneschal", "what is two plus two")
        await asyncio.to_thread(core.tracing.provider.force_flush)
        await asyncio.to_thread(core.metrics.shutdown)
        assert core.health().components["export"].state == "ok"
    finally:
        core.metrics = Metrics(lambda: {})
        await runner.cleanup()
    assert received["/v1/traces"]
    assert set(keys) == {"k-123"}
    assert received["/v1/metrics"]
    spans: list[Any] = []
    for body in received["/v1/traces"]:
        request = ExportTraceServiceRequest()
        request.ParseFromString(body)
        for resource in request.resource_spans:
            for scope in resource.scope_spans:
                spans.extend(scope.spans)
    names = {s.name for s in spans}
    assert {"probe", "conversation", "tool"} <= names
    probe = next(s for s in spans if s.name == "probe")
    assert [a.key for a in probe.attributes] == ["seneschal.character"]
    assert not probe.events
    assert probe.status.message == ""
    assert b"Ada" not in b"".join(received["/v1/traces"])
    assert b"two plus two" not in b"".join(received["/v1/traces"])


def test_allowed_keeps_ids_and_timings() -> None:
    provider = TracerProvider()
    span = provider.get_tracer("t").start_span("y", attributes={"seneschal.tool": "a", "b": 1})
    span.end()
    assert isinstance(span, ReadableSpan)
    copy = allowed(span)
    assert copy.context == span.get_span_context()
    assert (copy.start_time, copy.end_time) == (span.start_time, span.end_time)
    assert dict(copy.attributes or {}) == {"seneschal.tool": "a"}
    provider.shutdown()


async def test_headers_are_a_secret_shown_only_as_set(api: Api) -> None:
    status, out = await api.call("GET", "/api/admin/settings/monitoring")
    assert out["otlp_headers_set"] is False
    status, out = await api.call(
        "PUT",
        "/api/admin/settings/monitoring",
        {"value": {"otlp_endpoint": "http://collector.example:4318"}, "otlp_headers": "nope"},
    )
    assert status == 422
    assert "Line 1" in out["error"]["message"]
    status, out = await api.call(
        "PUT",
        "/api/admin/settings/monitoring",
        {"value": {}, "otlp_headers": "Authorization: Bearer t\nX-Org: 7"},
    )
    assert status == 200
    assert out["otlp_headers_set"] is True
    assert "Bearer" not in str(out)
    status, out = await api.call(
        "PUT", "/api/admin/settings/monitoring", {"value": {}, "otlp_headers": ""}
    )
    assert out["otlp_headers_set"] is False


def test_headers_parse_one_a_line() -> None:
    assert parse_headers("A: 1\n\n b-c :  two words ") == {"A": "1", "b-c": "two words"}
    with pytest.raises(HeadersError, match="Line 2"):
        parse_headers("A: 1\nbad header: x")


def test_export_health_names_what_failed() -> None:
    status = ExportStatus()
    assert status.health().state == "ok"
    status.record("spans", ok=False)
    status.record("metrics", ok=True)
    health = status.health()
    assert health.state == "degraded"
    assert health.reason == "the OTLP receiver did not accept the last spans"
    status.record("metrics", ok=False)
    assert "metrics or spans" in status.health().reason
    status.record("spans", ok=True)
    status.record("metrics", ok=True)
    assert status.health().state == "ok"
    status.problem = "secrets are locked, so export runs without its headers"
    assert status.health().reason == status.problem


async def test_a_receiver_that_refuses_shows_in_health(api: Api) -> None:
    async def refuse(_request: web.Request) -> web.Response:
        return web.Response(status=400)

    app = web.Application()
    app.router.add_post("/v1/traces", refuse)
    app.router.add_post("/v1/metrics", refuse)
    runner = web.AppRunner(app)
    await runner.setup()
    port = free_port()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    core = api.core
    try:
        await core._start_export(f"http://127.0.0.1:{port}")  # pyright: ignore[reportPrivateUsage]
        with core.tracing.tracer.start_as_current_span("probe"):
            pass
        await asyncio.to_thread(core.tracing.provider.force_flush)
        await asyncio.to_thread(core.metrics.shutdown)
        health = core.health().components["export"]
    finally:
        core.metrics = Metrics(lambda: {})
        await runner.cleanup()
    assert health.state == "degraded"
    assert "did not accept the last metrics or spans" in health.reason
