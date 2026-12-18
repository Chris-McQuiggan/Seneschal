"""Settings, validated on every read and write and audited on every change (ADR-014, ADR-017).

Each settings section is a Pydantic model stored as JSON under its key. A section that fails
validation on read (for example after a manual edit) falls back to its defaults with a notice,
so a bad value never stops the core.
"""

from __future__ import annotations

import json
import logging
import sqlite3

from pydantic import BaseModel, ValidationError
from whenever import Instant

from seneschal.core.storage import Database

log = logging.getLogger(__name__)

AUDIT_KEPT_MS = 365 * 24 * 3600 * 1000


def _now_ms() -> int:
    return Instant.now().timestamp(unit="millisecond")


class SettingsStore:
    """Typed access to the `settings` table, with every change in the audit log."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self.notices: list[str] = []

    async def get[M: BaseModel](self, key: str, model: type[M]) -> M:
        rows = await self._db.query("SELECT value FROM settings WHERE key = ?", (key,))
        if not rows:
            return model()
        raw = rows[0][0]
        try:
            return model.model_validate_json(str(raw))
        except ValidationError as err:
            note = (
                f"Settings '{key}' are invalid and their defaults are in use: "
                f"{err.error_count()} errors."
            )
            if note not in self.notices:
                self.notices.append(note)
            log.warning("settings %s invalid; defaults in use", key)
            return model()

    async def set(self, key: str, value: BaseModel, actor: str) -> None:
        """Store a settings section and record the change in the audit log, in one transaction."""
        data = value.model_dump_json()
        now = _now_ms()

        def work(conn: sqlite3.Connection) -> None:
            conn.execute(
                "INSERT INTO settings (key, value, updated_ms) VALUES (?, ?, ?) "
                "ON CONFLICT (key) DO UPDATE SET "
                "value = excluded.value, updated_ms = excluded.updated_ms",
                (key, data, now),
            )
            conn.execute(
                "INSERT INTO audit (at_ms, actor, action, detail) VALUES (?, ?, ?, ?)",
                (now, actor, "settings.set", json.dumps({"key": key})),
            )

        await self._db.transaction(work)

    async def keys(self) -> list[str]:
        return [str(r[0]) for r in await self._db.query("SELECT key FROM settings ORDER BY key")]


class AuditLog:
    """Read access to the audit log."""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def record(self, actor: str, action: str, detail: dict[str, object]) -> None:
        await self._db.execute(
            "INSERT INTO audit (at_ms, actor, action, detail) VALUES (?, ?, ?, ?)",
            (_now_ms(), actor, action, json.dumps(detail)),
        )

    async def prune(self) -> None:
        """Delete entries older than the audit log's retention (design 13)."""
        await self._db.execute("DELETE FROM audit WHERE at_ms < ?", (_now_ms() - AUDIT_KEPT_MS,))

    async def recent(self, limit: int = 100) -> list[tuple[int, str, str, str]]:
        rows = await self._db.query(
            "SELECT at_ms, actor, action, detail FROM audit ORDER BY id DESC LIMIT ?", (limit,)
        )
        return [(int(str(r[0])), str(r[1]), str(r[2]), str(r[3])) for r in rows]
