import sqlite3
from pathlib import Path

import pytest
from pydantic import BaseModel

from seneschal.core.schema import MIGRATIONS
from seneschal.core.settings import AuditLog, SettingsStore
from seneschal.core.storage import Database, DatabaseError


class Sample(BaseModel):
    name: str = "default"
    count: int = 0


async def open_db(path: Path, migrations: tuple[str, ...] = MIGRATIONS) -> Database:
    db = Database(path, migrations)
    await db.open()
    return db


async def test_new_database_is_migrated_with_wal(tmp_path: Path) -> None:
    db = await open_db(tmp_path / "seneschal.db")
    assert (await db.query("PRAGMA user_version"))[0][0] == len(MIGRATIONS)
    assert (await db.query("PRAGMA journal_mode"))[0][0] == "wal"
    assert (await db.query("PRAGMA synchronous"))[0][0] == 2  # FULL
    await db.close()


async def test_settings_round_trip_and_audit(tmp_path: Path) -> None:
    db = await open_db(tmp_path / "seneschal.db")
    store = SettingsStore(db)
    assert await store.get("sample", Sample) == Sample()
    await store.set("sample", Sample(name="kitchen", count=2), actor="admin")
    assert await store.get("sample", Sample) == Sample(name="kitchen", count=2)
    audit = await AuditLog(db).recent()
    assert audit[0][1:3] == ("admin", "settings.set")
    await db.close()


async def test_invalid_settings_fall_back_to_defaults_with_notice(tmp_path: Path) -> None:
    db = await open_db(tmp_path / "seneschal.db")
    await db.execute(
        "INSERT INTO settings (key, value, updated_ms) VALUES (?, ?, ?)",
        ("sample", '{"count": "many"}', 0),
    )
    store = SettingsStore(db)
    assert await store.get("sample", Sample) == Sample()
    assert store.notices
    await db.close()


async def test_migration_snapshots_existing_database(tmp_path: Path) -> None:
    path = tmp_path / "seneschal.db"
    db = await open_db(path, MIGRATIONS[:1])
    await db.execute("INSERT INTO settings VALUES ('k', '{}', 1)")
    await db.close()
    extra = (*MIGRATIONS, "CREATE TABLE extra (id INTEGER PRIMARY KEY) STRICT;")
    db = await open_db(path, extra)
    assert (await db.query("PRAGMA user_version"))[0][0] == len(extra)
    assert list((tmp_path / "snapshots").glob("seneschal-*.db"))
    assert (await db.query("SELECT key FROM settings"))[0][0] == "k"
    await db.close()


async def test_newer_database_opens_read_only(tmp_path: Path) -> None:
    path = tmp_path / "seneschal.db"
    db = await open_db(path, (*MIGRATIONS, "CREATE TABLE later (id INTEGER) STRICT;"))
    await db.close()
    db = await open_db(path)
    assert db.read_only
    assert db.notices
    with pytest.raises(DatabaseError):
        await db.execute("INSERT INTO settings VALUES ('k', '{}', 1)")
    await db.close()


async def test_damaged_database_is_restored_from_latest_snapshot(tmp_path: Path) -> None:
    path = tmp_path / "seneschal.db"
    db = await open_db(path)
    await db.execute("INSERT INTO settings VALUES ('kept', '{}', 1)")
    await db.snapshot()
    await db.close()
    for side in ("-wal", "-shm"):
        (tmp_path / f"seneschal.db{side}").unlink(missing_ok=True)
    data = bytearray(path.read_bytes())
    data[100:4096] = b"\xff" * (4096 - 100)
    path.write_bytes(bytes(data))
    db = await open_db(path)
    assert any("restored" in n for n in db.notices)
    assert list(tmp_path.glob("seneschal.db.corrupt-*"))
    assert (await db.query("SELECT key FROM settings"))[0][0] == "kept"
    await db.close()


async def test_snapshots_keep_the_last_seven(tmp_path: Path) -> None:
    db = await open_db(tmp_path / "seneschal.db")
    for _ in range(9):
        await db.snapshot()
    assert len(list((tmp_path / "snapshots").glob("*.db"))) <= 7
    await db.close()


def test_strict_tables_reject_wrong_types(tmp_path: Path) -> None:
    conn = sqlite3.connect(tmp_path / "x.db")
    conn.executescript(MIGRATIONS[0])
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO settings VALUES ('k', '{}', 'not a number')")
    conn.close()


async def test_daily_snapshot_waits_a_day(tmp_path: Path) -> None:
    db = await open_db(tmp_path / "seneschal.db")
    first = await db.daily_snapshot()
    assert first is not None
    assert await db.daily_snapshot() is None
    first.rename(first.with_name("seneschal-0000000000001.db"))
    assert await db.daily_snapshot() is not None
    await db.close()


async def test_audit_entries_past_a_year_are_pruned(tmp_path: Path) -> None:
    db = await open_db(tmp_path / "seneschal.db")
    audit = AuditLog(db)
    await audit.record("admin", "kept", {})
    await db.execute(
        "INSERT INTO audit (at_ms, actor, action, detail) VALUES (?, ?, ?, ?)",
        (1, "admin", "old", "{}"),
    )
    await audit.prune(365)
    assert [r[2] for r in await audit.recent()] == ["kept"]
    await db.close()


async def test_a_migration_and_its_version_are_one_change(tmp_path: Path) -> None:
    """A core stopped between them would fail to start, trying to make the change again."""
    ran: list[str] = []

    class Traced(Database):
        def _connect(self) -> sqlite3.Connection:
            conn = super()._connect()
            conn.set_trace_callback(ran.append)
            return conn

    db = Traced(tmp_path / "seneschal.db", ("CREATE TABLE a (id INTEGER) STRICT;",))
    await db.open()
    await db.close()
    steps = [s.strip().rstrip(";") for s in ran if not s.startswith("PRAGMA user_version;")]
    start = steps.index("BEGIN")
    assert steps[start + 1].startswith("CREATE TABLE a")
    assert steps[start + 2 : start + 4] == ["PRAGMA user_version=1", "COMMIT"]
