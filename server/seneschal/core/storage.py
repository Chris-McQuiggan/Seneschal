"""The core's one SQLite database (ADR-017).

Every call runs on one dedicated thread, so the event loop never blocks and SQLite sees a
single writer. The database is checked at start, migrated after a snapshot, and restored from
the latest snapshot if it is damaged. A database from a newer core is opened read-only.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import sqlite3
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from whenever import Instant

log = logging.getLogger(__name__)

#: How many daily snapshots are kept unless the retention settings say otherwise.
SNAPSHOTS_KEPT = 7
SNAPSHOT_EVERY_MS = 24 * 3600 * 1000

type Row = tuple[object, ...]
type Params = Sequence[object]


class DatabaseError(Exception):
    """The database could not be opened or used."""


class Database:
    """The core's SQLite database, used only through this class's async methods."""

    def __init__(
        self, path: Path, migrations: Sequence[str], *, not_in_snapshots: Sequence[str] = ()
    ) -> None:
        self.path = path
        #: Tables whose rows a snapshot, which outlives them, must not hold.
        self._not_in_snapshots = tuple(not_in_snapshots)
        self.snapshot_dir = path.parent / "snapshots"
        self._migrations = tuple(migrations)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="seneschal-db")
        self._conn: sqlite3.Connection | None = None
        self.read_only = False
        #: How many snapshots to keep, from the retention settings (design 13); None keeps all.
        self.snapshots_kept: int | None = SNAPSHOTS_KEPT
        self.notices: list[str] = []

    @property
    def schema_version(self) -> int:
        return len(self._migrations)

    async def _run[T](self, fn: Callable[[], T]) -> T:
        return await asyncio.get_running_loop().run_in_executor(self._executor, fn)

    async def open(self) -> None:
        await self._run(self._open)

    async def close(self) -> None:
        await self._run(self._close)
        self._executor.shutdown(wait=True)

    async def execute(self, sql: str, params: Params = ()) -> None:
        """Run one statement in its own transaction."""

        def work(conn: sqlite3.Connection) -> None:
            conn.execute(sql, params)

        await self.transaction(work)

    async def query(self, sql: str, params: Params = ()) -> list[Row]:
        def work() -> list[Row]:
            return [tuple(r) for r in self._connection().execute(sql, params).fetchall()]

        return await self._run(work)

    async def transaction[T](self, work: Callable[[sqlite3.Connection], T]) -> T:
        """Run `work` in one transaction: one logical change (ADR-017)."""

        def run() -> T:
            if self.read_only:
                raise DatabaseError("the database is read-only: it is from a newer Seneschal")
            conn = self._connection()
            with conn:
                return work(conn)

        return await self._run(run)

    async def snapshot(self) -> Path:
        """Copy the database through SQLite's online backup API and keep the last few."""
        return await self._run(self._snapshot)

    async def copy_to(self, target: Path) -> None:
        """Copy the database to `target` through SQLite's online backup API."""

        def run() -> None:
            dest = sqlite3.connect(target)
            try:
                self._connection().backup(dest)
            finally:
                dest.close()

        await self._run(run)

    async def daily_snapshot(self) -> Path | None:
        """Take a snapshot when the newest is a day old or none exists (ADR-017 point 7)."""

        def run() -> Path | None:
            latest = self._snapshots()[-1:] if self.snapshot_dir.exists() else []
            now = Instant.now().timestamp(unit="millisecond")
            if latest and now - _taken_ms(latest[0]) < SNAPSHOT_EVERY_MS:
                return None
            return self._snapshot()

        return await self._run(run)

    # Everything below runs on the database thread.

    def _connection(self) -> sqlite3.Connection:
        if self._conn is None:
            raise DatabaseError("the database is not open")
        return self._conn

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, isolation_level="DEFERRED")
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("PRAGMA foreign_keys=ON")
        except sqlite3.Error:
            conn.close()
            raise
        return conn

    def _open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        existed = self.path.exists()
        conn = self._try_connect(check=existed)
        if conn is None:
            conn = self._recover()
        self._conn = conn
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version > self.schema_version:
            self.read_only = True
            self.notices.append(
                f"The database is from a newer Seneschal (schema {version}, this core knows "
                f"{self.schema_version}); it is open read-only and nothing will be written."
            )
            log.warning(
                "database schema %d is newer than %d: read-only", version, self.schema_version
            )
            return
        if version < self.schema_version:
            if existed and version > 0:
                self._snapshot()
            self._migrate(version)

    def _try_connect(self, check: bool) -> sqlite3.Connection | None:
        """Connect, and when `check` is set run the integrity check; None if damaged."""
        try:
            conn = self._connect()
        except sqlite3.DatabaseError:
            return None
        if check and not _healthy(conn):
            conn.close()
            return None
        return conn

    def _migrate(self, current: int) -> None:
        conn = self._connection()
        for number in range(current, self.schema_version):
            # The version goes in with the change, so that a core stopped between the two does
            # not try to make the change again.
            with conn:
                conn.executescript(
                    f"BEGIN;\n{self._migrations[number]}\n"
                    f"PRAGMA user_version={number + 1};\nCOMMIT;"
                )
            log.info("database migrated to schema %d", number + 1)

    def _recover(self) -> sqlite3.Connection:
        stamp = Instant.now().timestamp(unit="millisecond")
        damaged = self.path.with_name(f"{self.path.name}.corrupt-{stamp}")
        self.path.rename(damaged)
        for suffix in ("-wal", "-shm"):
            side = self.path.with_name(self.path.name + suffix)
            if side.exists():
                side.rename(damaged.with_name(damaged.name + suffix))
        latest = self._snapshots()[-1:] if self.snapshot_dir.exists() else []
        if latest:
            shutil.copyfile(latest[0], self.path)
            self.notices.append(
                f"The database failed its integrity check; it was kept as {damaged.name} and the "
                f"snapshot {latest[0].name} was restored."
            )
        else:
            self.notices.append(
                f"The database failed its integrity check and no snapshot exists; it was kept as "
                f"{damaged.name} and a new database was started."
            )
        log.error("database damaged; kept as %s", damaged.name)
        return self._connect()

    def _snapshots(self) -> list[Path]:
        return sorted(self.snapshot_dir.glob("seneschal-*.db"))

    def _snapshot(self) -> Path:
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        stamp = Instant.now().timestamp(unit="millisecond")
        target = self.snapshot_dir / f"seneschal-{stamp:013d}.db"
        # Named as a snapshot only once complete and without what it must not hold.
        partial = self.snapshot_dir / "partial.tmp"
        partial.unlink(missing_ok=True)
        dest = sqlite3.connect(partial)
        try:
            self._connection().backup(dest)
        finally:
            dest.close()
        empty_tables(partial, self._not_in_snapshots)
        partial.rename(target)
        kept = self.snapshots_kept
        for old in [] if kept is None else self._snapshots()[:-kept]:
            old.unlink()
        return target

    def _close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None


def empty_tables(path: Path, tables: Sequence[str]) -> None:
    """Delete these tables' rows from a copy of the database, those of them it has, leaving
    nothing of them in the file. Blocking."""
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        there = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        filled = [
            t
            for t in tables
            if t in there and conn.execute(f"SELECT EXISTS (SELECT 1 FROM {t})").fetchone()[0]
        ]
        if filled:
            conn.execute("PRAGMA journal_mode=DELETE")
            for table in filled:
                conn.execute(f"DELETE FROM {table}")
            conn.execute("VACUUM")
    finally:
        conn.close()


def _taken_ms(path: Path) -> int:
    """When a snapshot was taken, from its name; 0 for a name that is not ours."""
    stamp = path.stem.removeprefix("seneschal-")
    return int(stamp) if stamp.isdigit() else 0


def _healthy(conn: sqlite3.Connection) -> bool:
    try:
        row = conn.execute("PRAGMA quick_check").fetchone()
    except sqlite3.DatabaseError:
        return False
    return row is not None and row[0] == "ok"
