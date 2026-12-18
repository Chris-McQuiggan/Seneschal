"""Monitoring tokens (ADR-022 point 6).

`/api/health`, and `/metrics` once it exists, need a monitoring token: issued in the panel, shown
once, kept hashed, revocable, and valid for nothing else. Home Assistant's RESTful sensor and
Prometheus send it as a bearer token.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3

from pydantic import BaseModel, ConfigDict, Field
from whenever import Instant

from seneschal.core.storage import Database

_COLUMNS = "id, name, created_ms, last_used_ms"
#: How often a token's last use is written, so that polling does not write on every request.
USE_RESOLUTION_MS = 60_000


def _now_ms() -> int:
    return Instant.now().timestamp(unit="millisecond")


def _hash(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


class MonitoringToken(BaseModel):
    """A monitoring token as the panel sees it: never the token itself."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    name: str
    created_ms: int
    last_used_ms: int | None


class NewMonitoringToken(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1, max_length=64)


def _token(row: tuple[object, ...]) -> MonitoringToken:
    used = row[3]
    return MonitoringToken(
        id=int(str(row[0])),
        name=str(row[1]),
        created_ms=int(str(row[2])),
        last_used_ms=None if used is None else int(str(used)),
    )


class MonitoringTokens:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def _write(self, sql: str, params: tuple[object, ...]) -> list[tuple[object, ...]]:
        def work(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
            return [tuple(r) for r in conn.execute(sql, params).fetchall()]

        return await self._db.transaction(work)

    async def issue(self, name: str) -> tuple[MonitoringToken, str]:
        """A new token, returned once and kept only as its hash."""
        token = secrets.token_urlsafe(32)
        rows = await self._write(
            "INSERT INTO monitoring_tokens (name, token_hash, created_ms) VALUES (?, ?, ?) "
            f"RETURNING {_COLUMNS}",
            (name, _hash(token), _now_ms()),
        )
        return _token(rows[0]), token

    async def check(self, token: str) -> bool:
        """Whether the token is a monitoring token, noting when it was last used."""
        if not token or len(token) > 256:
            return False
        digest = _hash(token)
        rows = await self._db.query(
            "SELECT last_used_ms FROM monitoring_tokens WHERE token_hash = ?", (digest,)
        )
        if not rows:
            return False
        now = _now_ms()
        used = rows[0][0]
        if (used is None or now - int(str(used)) >= USE_RESOLUTION_MS) and not self._db.read_only:
            await self._db.execute(
                "UPDATE monitoring_tokens SET last_used_ms = ? WHERE token_hash = ?", (now, digest)
            )
        return True

    async def all(self) -> list[MonitoringToken]:
        rows = await self._db.query(f"SELECT {_COLUMNS} FROM monitoring_tokens ORDER BY id")
        return [_token(r) for r in rows]

    async def revoke(self, token_id: int) -> MonitoringToken | None:
        rows = await self._write(
            f"DELETE FROM monitoring_tokens WHERE id = ? RETURNING {_COLUMNS}", (token_id,)
        )
        return _token(rows[0]) if rows else None
