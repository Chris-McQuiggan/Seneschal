import asyncio

import pytest
from whenever import Instant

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


async def test_retention_is_configurable(api: Api) -> None:
    """The retention periods are settings (design 13): stored, checked, and used by the next
    housekeeping."""
    status, out = await api.call("GET", "/api/admin/settings/retention")
    assert status == 200
    assert out == {
        "audit_days": 365,
        "match_scores_days": 30,
        "traces_days": 7,
        "traces_kept": 1000,
        "feedback_days": 30,
        "snapshots": 7,
    }
    status, problem = await api.call(
        "PUT", "/api/admin/settings/retention", {"audit_days": 0, "snapshots": 7}
    )
    assert status == 422, problem

    status, out = await api.call(
        "PUT",
        "/api/admin/settings/retention",
        {"audit_days": 30, "match_scores_days": 2, "snapshots": 1},
    )
    assert status == 200, out
    core = api.core
    assert core.people.scores_kept_days == 2
    assert core.db.snapshots_kept == 1
    day = 24 * 3600 * 1000
    now = Instant.now().timestamp(unit="millisecond")
    await core.db.execute(
        "INSERT INTO audit (at_ms, actor, action, detail) VALUES (?, ?, ?, ?)",
        (now - 31 * day, "admin", "old", "{}"),
    )
    await core.db.execute(
        "INSERT INTO audit (at_ms, actor, action, detail) VALUES (?, ?, ?, ?)",
        (now - 29 * day, "admin", "recent", "{}"),
    )
    await core.housekeep()
    actions = [r[2] for r in await core.audit.recent(500)]
    assert "old" not in actions
    assert "recent" in actions
    await core.db.snapshot()
    await core.db.snapshot()
    assert len(list(core.db.snapshot_dir.glob("seneschal-*.db"))) == 1
    # Kept, and used again after a restart.
    assert (await core.settings.get("retention", type(core.retention))).audit_days == 30


async def test_retention_can_keep_everything(api: Api) -> None:
    """The administrator may keep the audit log, the match scores, the request traces and the
    snapshots forever."""
    status, out = await api.call(
        "PUT",
        "/api/admin/settings/retention",
        {
            "audit_days": None,
            "match_scores_days": None,
            "traces_days": None,
            "traces_kept": None,
            "snapshots": None,
        },
    )
    assert status == 200, out
    core = api.core
    await core.db.execute(
        "INSERT INTO audit (at_ms, actor, action, detail) VALUES (?, ?, ?, ?)",
        (1, "admin", "ancient", "{}"),
    )
    await core.db.execute(
        "INSERT INTO trace_spans (trace_id, span_id, parent_id, name, start_ms, duration_us, "
        "status, attributes) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("a" * 32, "b" * 16, None, "conversation", 1, 1, "ok", "{}"),
    )
    for _ in range(9):
        await core.db.snapshot()
        await asyncio.sleep(0.002)  # snapshots are named by the millisecond
    await core.housekeep()
    assert "ancient" in [r[2] for r in await core.audit.recent(500)]
    assert await core.db.query("SELECT 1 FROM trace_spans WHERE start_ms = 1")
    assert len(list(core.db.snapshot_dir.glob("seneschal-*.db"))) >= 9
    await core.people.prune_scores()
