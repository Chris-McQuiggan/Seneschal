"""Companion services' pairings (design 4.3, 13; ADR-012 4).

Each pairing is a token for one kind of companion service, shown once and stored hashed. A
companion service on another host is paired from the panel; one on the core's host is paired
through a directory the two containers share, where the core writes a fresh token and its
certificate's fingerprint at each start, replacing the one it wrote before.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import secrets
import sqlite3
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field
from whenever import Instant

import seneschal_wire as wire
from seneschal.core.storage import Database

log = logging.getLogger(__name__)

KINDS: tuple[wire.Kind, ...] = (wire.SPEAKER_ID,)
LOCAL_NAME = "On this host"


def _now_ms() -> int:
    return Instant.now().timestamp(unit="millisecond")


def _hash(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


class Pairing(BaseModel):
    """A pairing as the panel sees it: never its token."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    kind: wire.Kind
    name: str
    local: bool
    created_ms: int
    last_used_ms: int | None


def in_use(pairing: Pairing) -> bool:
    """Whether a pairing means its kind is set up. The core makes a pairing for this host at
    every start, whether or not a companion service runs beside it, so that one counts only once
    a service has used it."""
    return not pairing.local or pairing.last_used_ms is not None


class NewPairing(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: wire.Kind
    name: str = Field(min_length=1, max_length=64)


class PairingError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class Pairings:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def _write(self, sql: str, params: tuple[object, ...]) -> list[tuple[object, ...]]:
        """Run one changing statement in its own transaction, returning its rows."""

        def work(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
            return [tuple(r) for r in conn.execute(sql, params).fetchall()]

        return await self._db.transaction(work)

    async def issue(self, kind: wire.Kind, name: str, *, local: bool = False) -> tuple[int, str]:
        """A new pairing's ID and its token, which is not kept."""
        token = secrets.token_urlsafe(32)
        rows = await self._write(
            "INSERT INTO companion_pairings (kind, name, token_hash, local, created_ms) "
            "VALUES (?, ?, ?, ?, ?) RETURNING id",
            (kind, name, _hash(token), int(local), _now_ms()),
        )
        return int(str(rows[0][0])), token

    async def find(self, token: str) -> Pairing | None:
        """The pairing the token belongs to, noting that it was used."""
        if not token or len(token) > 256:
            return None
        rows = await self._write(
            "UPDATE companion_pairings SET last_used_ms = ? WHERE token_hash = ? "
            "RETURNING id, kind, name, local, created_ms, last_used_ms",
            (_now_ms(), _hash(token)),
        )
        return _pairing(rows[0]) if rows else None

    async def all(self) -> list[Pairing]:
        rows = await self._db.query(
            "SELECT id, kind, name, local, created_ms, last_used_ms FROM companion_pairings "
            "ORDER BY id"
        )
        return [_pairing(r) for r in rows]

    async def revoke(self, pairing_id: int) -> Pairing:
        rows = await self._write(
            "DELETE FROM companion_pairings WHERE id = ? "
            "RETURNING id, kind, name, local, created_ms, last_used_ms",
            (pairing_id,),
        )
        if not rows:
            raise PairingError("not_found", "No such pairing.")
        return _pairing(rows[0])

    async def pair_locally(self, directory: Path, kind: wire.Kind, fingerprint: str) -> Path:
        """Give this host's pairing of `kind` a new token, making the pairing if there is none,
        and write it to `directory` for the companion service's container, readable by the
        core's user only. The pairing keeps when a service last used it."""
        token = secrets.token_urlsafe(32)
        rows = await self._write(
            "UPDATE companion_pairings SET token_hash = ? WHERE kind = ? AND local = 1 "
            "RETURNING id",
            (_hash(token), kind),
        )
        if not rows:
            _id, token = await self.issue(kind, LOCAL_NAME, local=True)
        return await asyncio.to_thread(
            _write_pairing, directory, kind, {"token": token, "fingerprint": fingerprint}
        )


def _write_pairing(directory: Path, kind: str, pairing: dict[str, str]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{kind}.json"
    partial = directory / f".{kind}.json.part"
    fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        json.dump(pairing, out)
    partial.replace(path)
    return path


def _pairing(row: tuple[object, ...]) -> Pairing:
    return Pairing.model_validate(
        {
            "id": row[0],
            "kind": row[1],
            "name": row[2],
            "local": bool(row[3]),
            "created_ms": row[4],
            "last_used_ms": row[5],
        }
    )
