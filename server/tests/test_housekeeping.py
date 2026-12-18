import asyncio

import pytest

from tests.test_admin_api import Api


async def test_start_takes_the_daily_snapshot(api: Api) -> None:
    snapshots = api.core.db.snapshot_dir
    for _ in range(50):
        if list(snapshots.glob("seneschal-*.db")):
            break
        await asyncio.sleep(0.02)
    assert len(list(snapshots.glob("seneschal-*.db"))) == 1
    await api.core.housekeep()
    assert len(list(snapshots.glob("seneschal-*.db"))) == 1


async def test_housekeeping_failures_are_logged_not_raised(
    api: Api, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def broken() -> None:
        raise RuntimeError

    monkeypatch.setattr(api.core.audit, "prune", broken)
    monkeypatch.setattr(api.core.db, "daily_snapshot", broken)
    await api.core.housekeep()
    assert "retention" in caplog.text
    assert "snapshot failed" in caplog.text
