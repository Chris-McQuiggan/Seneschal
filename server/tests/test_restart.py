"""Restarting at the administrator's request (a restore finishes at the next start)."""

from __future__ import annotations

import asyncio

import pytest

from seneschal.core import app as core_app
from seneschal.core.config import CoreConfig
from tests.test_admin_api import Api


async def test_the_panel_can_ask_for_a_restart(api: Api) -> None:
    status, _ = await api.call("POST", "/api/admin/restart")
    assert status == 202
    await asyncio.wait_for(api.core.restart.wait(), 5)
    actions = [r[2] for r in await api.core.audit.recent()]
    assert "core.restart" in actions


class FakeCore:
    def __init__(self, _config: CoreConfig) -> None:
        self.restart = asyncio.Event()
        self.stopped = False

    async def start(self) -> None:
        asyncio.get_running_loop().call_later(0.01, self.restart.set)

    async def stop(self) -> None:
        self.stopped = True


async def test_run_returns_true_for_a_restart(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(core_app, "Core", FakeCore)
    assert await core_app.run(CoreConfig.model_construct()) is True


async def test_a_module_that_failed_to_start_can_be_restarted_alone(api: Api) -> None:
    maths = api.core.modules.modules["core.skill.maths"]
    await api.core.modules.restart("core.skill.maths")
    status, out = await api.call("POST", "/api/admin/modules/core.skill.maths/restart")
    assert status == 409
    assert out["error"]["code"] == "not_restartable"
    assert maths.instance is not None
    await maths.instance.stop()
    maths.instance, maths.problem, maths.start_failed = None, "failed to start: boom", True
    _, health = await api.call("GET", "/api/admin/health")
    assert health["restartable"] == ["core.skill.maths"]
    status, health = await api.call("POST", "/api/admin/modules/core.skill.maths/restart")
    assert status == 200, health
    assert health["components"]["core.skill.maths"]["state"] == "ok"
    assert health["restartable"] == []
    actions = [r[2] for r in await api.core.audit.recent()]
    assert "module.restart" in actions


async def test_only_a_broken_module_that_restarting_may_fix_is_restartable(api: Api) -> None:
    status, _ = await api.call("POST", "/api/admin/modules/skill.nothing/restart")
    assert status == 404
    maths = api.core.modules.modules["core.skill.maths"]
    assert maths.instance is not None
    await maths.instance.stop()
    maths.instance, maths.problem = None, "has an invalid manifest: x"
    status, _ = await api.call("POST", "/api/admin/modules/core.skill.maths/restart")
    assert status == 409
    assert maths.instance is None


async def test_changes_made_together_start_a_module_once(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two saves at once used to start two instances, one of which nothing could stop."""
    modules = api.core.modules
    loaded = modules.modules["core.skill.maths"]
    assert loaded.cls is not None
    running: list[object] = []

    async def start(self: object) -> None:
        await asyncio.sleep(0.01)
        running.append(self)

    async def stop(self: object) -> None:
        await asyncio.sleep(0.01)
        if self in running:
            running.remove(self)

    monkeypatch.setattr(loaded.cls, "start", start)
    monkeypatch.setattr(loaded.cls, "stop", stop)
    await asyncio.gather(*(modules.restart("core.skill.maths") for _ in range(3)))
    assert running == [modules.instance("core.skill.maths")]

    await asyncio.gather(
        modules.set_enabled("core.skill.maths", False, "test"),
        modules.set_enabled("core.skill.clock", False, "test"),
    )
    assert {"core.skill.maths", "core.skill.clock"} <= modules.disabled
    assert running == []
