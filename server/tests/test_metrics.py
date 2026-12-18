"""Metrics for Prometheus (ADR-022 point 2)."""

from __future__ import annotations

import pytest

from seneschal.core.metrics import server_label
from tests.test_admin_api import Api
from tests.test_monitoring import health
from tests.test_permissions import ask


async def scrape(api: Api, token: str | None) -> tuple[int, str]:
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    async with api.http.get(f"{api.base}/metrics", headers=headers, ssl=False) as r:
        return r.status, await r.text()


async def test_metrics_are_off_until_turned_on(api: Api) -> None:
    _, out = await api.call("POST", "/api/admin/monitoring-tokens", {"name": "Prometheus"})
    token = out["token"]
    status, _ = await scrape(api, token)
    assert status == 404
    status, settings = await api.call("GET", "/api/admin/settings/monitoring")
    assert settings["value"] == {"prometheus": False, "otlp_endpoint": ""}
    status, _ = await api.call(
        "PUT", "/api/admin/settings/monitoring", {"value": {"prometheus": True}}
    )
    assert status == 200
    status, _ = await scrape(api, None)
    assert status == 401
    status, _ = await scrape(api, "wrong")
    assert status == 401
    await ask(api, "isabeau", "what is two plus two")
    status, text = await scrape(api, token)
    assert status == 200
    assert 'seneschal_requests_total{character="isabeau",outcome="maths"' in text
    assert 'seneschal_step_duration_seconds_count{step="tool"} 1.0' in text
    assert 'component="home_assistant",state="ok"' in text
    (target,) = [line for line in text.splitlines() if line.startswith("target_info{")]
    assert 'service_namespace="seneschal"' in target
    assert 'service_name="seneschal-core"' in target
    names = {
        line.split("{")[0].split(" ")[0]
        for line in text.splitlines()
        if line and not line.startswith("#")
    }
    ours = {n for n in names if not n.startswith(("python_", "process_", "target_info"))}
    assert ours
    assert all(n.startswith("seneschal_") for n in ours), ours
    assert "person" not in text
    status, out = await health(api, token)
    assert status == (503 if out["status"] == "down" else 200)


async def test_the_monitoring_section_is_in_the_settings_export(api: Api) -> None:
    r = await api.http.get(f"{api.base}/api/admin/settings/export", ssl=False)
    assert "monitoring" in (await r.json())["settings"]


@pytest.mark.parametrize(
    ("uri", "label"),
    [
        ("tcp://192.0.2.1:10300", "tcp://192.0.2.1:10300"),
        ("tcp://user:secret@whisper.example:10300", "tcp://whisper.example:10300"),
        ("tcp://[2001:db8::1]:10200", "tcp://[2001:db8::1]:10200"),
        ("tcp://piper.example", "tcp://piper.example"),
        ("tcp://piper.example:notaport", "invalid"),
        ("user@piper.example", "piper.example"),
    ],
)
def test_a_server_label_never_holds_credentials(uri: str, label: str) -> None:
    assert server_label(uri) == label
