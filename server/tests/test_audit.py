"""Acceptance criterion 9: each change the panel makes is in the audit log.

The other routes are checked wherever they are tested: see `Api.call` in test_admin_api.py."""

from __future__ import annotations

from typing import Any

from seneschal.core.identity import MIN_SAMPLES
from seneschal.core.satellites import Satellites
from tests.test_cast import WEBP
from tests.test_people import World, world
from tests.test_satellites import FakeHa

__all__ = ["world"]


async def test_every_change_of_criterion_9_is_in_the_audit_log(world: World) -> None:
    api = world.api

    async def entries() -> list[dict[str, Any]]:
        status, found = await api.call("GET", "/api/admin/audit?limit=500")
        assert status == 200
        return found[::-1]

    seen = len(await entries())

    async def expect(action: str, **detail: object) -> None:
        """One entry since the last look has this action and detail, by who is signed in."""
        nonlocal seen
        found = await entries()
        fresh, seen = found[seen:], len(found)
        matching = [
            e
            for e in fresh
            if (e["actor"], e["action"]) == ("admin", action)
            and detail.items() <= e["detail"].items()
        ]
        assert len(matching) == 1, (action, detail, fresh)

    async def change(method: str, path: str, json: object = None) -> None:
        status, out = await api.call(method, f"/api/admin{path}", json)
        assert status < 300, (path, out)

    alpha: dict[str, object] = {"name": "Alpha", "voice": {"name": "en_GB-test-medium"}}
    for step in ({"name": "Alpha Prime"}, {"lore": "Likes *tea*."}, {"voice": {"name": "other"}}):
        alpha = {**alpha, **step}
        await change("PUT", "/characters/alpha", alpha)
        await expect("character.update", character="alpha")

    async with api.http.put(
        f"{api.base}/api/admin/characters/alpha/portrait",
        data=WEBP,
        headers={"Content-Type": "image/webp", "X-CSRF-Token": api.csrf},
        ssl=False,
    ) as r:
        assert r.status == 204
    await expect("character.portrait", character="alpha")

    _, sam = await api.call("POST", "/api/admin/people", {"name": "Sam"})
    await expect("person.add", person=sam["id"])
    for _ in range(MIN_SAMPLES):
        await world.upload(sam["id"], b"\x01" * 6400)
    await change("POST", f"/people/{sam['id']}/enrolment")
    await expect("person.enrol", person=sam["id"])

    # The pretend satellites come last: they answer no service call but their own.
    fake = FakeHa()
    for type_ in [
        *fake.registries,
        "get_states",
        "call_service",
        "assist_satellite/get_configuration",
    ]:
        api.ha.handlers[type_] = lambda msg, t=type_: fake.handle(t, msg)
    assert await api.core.rooms.refresh()
    api.core.satellites = Satellites(api.core.ha, api.core.rooms, api.core.pipelines, settle_s=0)

    await change("PUT", "/satellites/dev-esp/room", {"area_id": "hall"})
    await expect("settings.set", key="rooms")
    for given in ({"wake_word_2": "Hey Jarvis"}, {"assistant_2": "Alpha"}):
        await change("PUT", "/satellites/dev-esp", given)
        await expect("satellite.assign", device="dev-esp", **given)

    await change("PUT", "/modules/core.skill.maths/enabled", {"enabled": False})
    await expect("module.disable", module="core.skill.maths")
    await change("PUT", "/modules/core.skill.maths/enabled", {"enabled": True})
    await expect("module.enable", module="core.skill.maths")
