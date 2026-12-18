from __future__ import annotations

from typing import Any

import aiohttp
import pytest

from tests.test_admin_api import Api


async def health(api: Api, token: str | None) -> tuple[int, Any]:
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    async with api.http.get(f"{api.base}/api/health", headers=headers, ssl=False) as r:
        assert r.headers["Cache-Control"] == "no-store"
        return r.status, await r.json()


async def test_health_needs_a_monitoring_token(api: Api) -> None:
    status, out = await health(api, None)
    assert status == 401
    assert out["error"]["code"] == "unauthorised"
    status, _ = await health(api, "not-a-token")
    assert status == 401
    # Signed in to the panel, which is not enough.
    status, out = await api.call("POST", "/api/admin/monitoring-tokens", {"name": "HA sensor"})
    assert status == 201
    token = out["token"]
    assert out["monitoring_token"]["last_used_ms"] is None
    status, out = await health(api, token)
    assert status == (503 if out["status"] == "down" else 200)
    assert "home_assistant" in out["components"]
    status, tokens = await api.call("GET", "/api/admin/monitoring-tokens")
    assert [t["name"] for t in tokens] == ["HA sensor"]
    assert tokens[0]["last_used_ms"] is not None
    assert "token" not in tokens[0]


async def test_a_revoked_token_stops_working(api: Api) -> None:
    _, out = await api.call("POST", "/api/admin/monitoring-tokens", {"name": "Prometheus"})
    token, token_id = out["token"], out["monitoring_token"]["id"]
    status, _ = await api.call("DELETE", f"/api/admin/monitoring-tokens/{token_id}")
    assert status == 204
    status, _ = await health(api, token)
    assert status == 401
    status, _ = await api.call("DELETE", f"/api/admin/monitoring-tokens/{token_id}")
    assert status == 404
    actions = [r[2] for r in await api.core.audit.recent()]
    assert {"monitoring.issue", "monitoring.revoke"} <= set(actions)


async def test_a_token_opens_nothing_else(api: Api) -> None:
    _, out = await api.call("POST", "/api/admin/monitoring-tokens", {"name": "x"})
    async with (
        aiohttp.ClientSession() as fresh,
        fresh.get(
            f"{api.base}/api/admin/health",
            headers={"Authorization": f"Bearer {out['token']}"},
            ssl=False,
        ) as r,
    ):
        assert r.status == 401


async def test_the_status_code_follows_the_health(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, out = await api.call("POST", "/api/admin/monitoring-tokens", {"name": "HA sensor"})
    summary = api.core.health()
    for state, code in (("ok", 200), ("degraded", 200), ("down", 503)):
        monkeypatch.setattr(
            api.core, "health", lambda s=state: summary.model_copy(update={"status": s})
        )
        status, body = await health(api, out["token"])
        assert (status, body["status"]) == (code, state)
