"""Settings, validated on every read and write and audited on every change (ADR-014, ADR-017).

Each settings section is a Pydantic model stored as JSON under its key. A section that fails
validation on read (for example after a manual edit) falls back to its defaults with a notice,
so a bad value never stops the core.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from whenever import Instant

from seneschal.core.storage import SNAPSHOTS_KEPT, Database

log = logging.getLogger(__name__)

DAY_MS = 24 * 3600 * 1000
#: The settings section of how long Seneschal keeps what it stores (design 13).
RETENTION_SETTINGS = "retention"


class RetentionSettings(BaseModel):
    """How long the database keeps what it stores (design 13), applied by the hourly
    housekeeping; None keeps it all, never deleting. What an offline display client declared
    has its own setting, with displays; the memory's lifetimes are fixed."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    audit_days: int | None = Field(
        default=365,
        ge=1,
        le=36500,
        title="Audit log",
        description="Days an entry is kept; empty: never deleted.",
    )
    match_scores_days: int | None = Field(
        default=30,
        ge=1,
        le=36500,
        title="Voice match scores",
        description="Days each person's match scores are kept; empty: never deleted.",
    )
    traces_days: int | None = Field(
        default=7,
        ge=1,
        le=36500,
        title="Request traces",
        description="Days a request's trace is kept; empty: never deleted for age.",
    )
    traces_kept: int | None = Field(
        default=1000,
        ge=1,
        le=1_000_000,
        title="Request traces kept",
        description="How many of the newest requests' traces are kept; empty: no limit.",
    )
    feedback_days: int | None = Field(
        default=30,
        ge=1,
        le=36500,
        title="Feedback",
        description="Days a report of a wrong reply is kept; empty: never deleted for age.",
    )
    snapshots: int | None = Field(
        default=SNAPSHOTS_KEPT,
        ge=1,
        le=3650,
        title="Database snapshots",
        description="How many daily snapshots are kept; empty: all of them.",
    )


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
        await self.set_many({key: value}, actor)

    async def set_many(self, values: Mapping[str, BaseModel], actor: str) -> None:
        """Store several settings sections, each change in the audit log, in one transaction:
        all of them are stored or none."""
        now = _now_ms()
        rows = [(key, value.model_dump_json()) for key, value in values.items()]

        def work(conn: sqlite3.Connection) -> None:
            for key, data in rows:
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

    async def note(self, module_id: str) -> str:
        """What a module noted for itself; empty before it noted anything."""
        rows = await self._db.query("SELECT note FROM module_notes WHERE module = ?", (module_id,))
        return str(rows[0][0]) if rows else ""

    async def keep_note(self, module_id: str, note: str) -> None:
        await self._db.transaction(
            lambda conn: conn.execute(
                "INSERT INTO module_notes (module, note) VALUES (?, ?) "
                "ON CONFLICT (module) DO UPDATE SET note = excluded.note",
                (module_id, note),
            )
        )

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

    async def prune(self, days: int | None) -> None:
        """Delete entries older than the audit log's retention (design 13); None keeps them."""
        if days is not None:
            await self._db.execute(
                "DELETE FROM audit WHERE at_ms < ?", (_now_ms() - days * DAY_MS,)
            )

    async def recent(self, limit: int = 100) -> list[tuple[int, str, str, str]]:
        rows = await self._db.query(
            "SELECT at_ms, actor, action, detail FROM audit ORDER BY id DESC LIMIT ?", (limit,)
        )
        return [(int(str(r[0])), str(r[1]), str(r[2]), str(r[3])) for r in rows]
