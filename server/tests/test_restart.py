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
