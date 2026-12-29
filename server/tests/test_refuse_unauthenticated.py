"""Acceptance criterion 10: every authenticated API refuses requests without credentials. The
routes are read from the running core, so a route added later is checked too."""

from __future__ import annotations

import itertools
import re

import aiohttp
from aiohttp import web
from aiohttp.test_utils import make_mocked_request

from tests.test_admin_api import Api

#: Values tried for each part of a path, until one makes the route match.
SAMPLES = ("isabeau", "1", "en", "core.skill.maths", "0" * 32, "p" + "0" * 12)
#: Routes that answer without a session: the setup code's and signing in.
OPEN = {
    ("GET", "/api/admin/setup"),
    ("POST", "/api/admin/setup"),
    ("GET", "/api/admin/session"),
    ("POST", "/api/admin/session"),
    ("POST", "/api/admin/session/passkey/begin"),
    ("POST", "/api/admin/session/passkey"),
}


async def _path_for(app: web.Application, method: str, resource: web.AbstractResource) -> str:
    """A path that this resource, not a catch-all, answers."""
    info = resource.get_info()
    if "path" in info:
        return str(info["path"])
    formatter = str(info.get("formatter", ""))
    names = re.findall(r"{(\w+)}", formatter)
    for values in itertools.product(SAMPLES, repeat=len(names)):
        path = formatter.format(**dict(zip(names, values, strict=True)))
        match = await app.router.resolve(make_mocked_request(method, path))
        found = match.route.resource
        # The same path may be several resources, one per method that was added apart.
        if found is not None and found.canonical == resource.canonical:
            return path
    raise AssertionError(f"no sample path for {formatter}")


def _app(api: Api) -> web.Application:
    # The running core's own routes.
    runner = api.core._http  # pyright: ignore[reportPrivateUsage]
    assert runner is not None
    return runner.app


async def test_every_admin_api_route_needs_a_session(api: Api) -> None:
    app = _app(api)
    checked = 0
    async with aiohttp.ClientSession() as http:  # a fresh session: no cookie
        for route in app.router.routes():
            resource = route.resource
            if resource is None or route.method in {"HEAD", "*"}:
                continue
            path = await _path_for(app, route.method, resource)
            if not path.startswith("/api/admin/") or (route.method, path) in OPEN:
                continue
            async with http.request(route.method, api.base + path, ssl=False, json={}) as response:
                assert response.status in {401, 403}, (route.method, path, response.status)
                if route.method == "GET":
                    assert response.status == 401, path
                    assert (await response.json())["error"]["code"] == "signed_out"
            checked += 1
    assert checked > 50


async def test_the_other_apis_need_their_tokens(api: Api) -> None:
    async with aiohttp.ClientSession() as http:
        for path in ("/api/health", "/api/surface", "/api/companion"):
            for headers in ({}, {"Authorization": "Bearer not-a-token"}):
                async with http.get(api.base + path, ssl=False, headers=headers) as response:
                    assert response.status == 401, (path, headers, response.status)
        async with http.get(api.base + "/metrics", ssl=False) as response:
            # Off by default; with Prometheus on it needs a monitoring token (ADR-022).
            assert response.status in {401, 404}
