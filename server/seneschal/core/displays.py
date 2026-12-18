"""Display clients' pairings (design 12, 13; ADR-009, ADR-012).

The administrator pairs each display client in the panel: its token is shown once, kept hashed,
and revocable. A display client is not a companion service: there may be any number of them, and
each says who and where it is when it connects.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3

from pydantic import BaseModel, ConfigDict, Field
from whenever import Instant

from seneschal.core.storage import Database


def _now_ms() -> int:
    return Instant.now().timestamp(unit="millisecond")


def _hash(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


class DisplayPairing(BaseModel):
    """A display client's pairing as the panel sees it: never its token."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    name: str
    created_ms: int
    last_used_ms: int | None


class NewDisplay(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1, max_length=64)


class DisplayError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


_COLUMNS = "id, name, created_ms, last_used_ms"


def _pairing(row: tuple[object, ...]) -> DisplayPairing:
    used = row[3]
    return DisplayPairing(
        id=int(str(row[0])),
        name=str(row[1]),
        created_ms=int(str(row[2])),
        last_used_ms=None if used is None else int(str(used)),
    )


class DisplayPairings:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def _write(self, sql: str, params: tuple[object, ...]) -> list[tuple[object, ...]]:
        def work(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
            return [tuple(r) for r in conn.execute(sql, params).fetchall()]

        return await self._db.transaction(work)

    async def issue(self, name: str) -> tuple[DisplayPairing, str]:
        """A new pairing and its token, which is not kept."""
        token = secrets.token_urlsafe(32)
        rows = await self._write(
            "INSERT INTO display_pairings (name, token_hash, created_ms) VALUES (?, ?, ?) "
            f"RETURNING {_COLUMNS}",
            (name, _hash(token), _now_ms()),
        )
        return _pairing(rows[0]), token

    async def find(self, token: str) -> DisplayPairing | None:
        """The pairing the token belongs to, noting that it was used."""
        if not token or len(token) > 256:
            return None
        rows = await self._write(
            "UPDATE display_pairings SET last_used_ms = ? WHERE token_hash = ? "
            f"RETURNING {_COLUMNS}",
            (_now_ms(), _hash(token)),
        )
        return _pairing(rows[0]) if rows else None

    async def all(self) -> list[DisplayPairing]:
        rows = await self._db.query(f"SELECT {_COLUMNS} FROM display_pairings ORDER BY id")
        return [_pairing(r) for r in rows]

    async def revoke(self, pairing_id: int) -> DisplayPairing:
        rows = await self._write(
            f"DELETE FROM display_pairings WHERE id = ? RETURNING {_COLUMNS}", (pairing_id,)
        )
        if not rows:
            raise DisplayError("not_found", "No such display client.")
        return _pairing(rows[0])
