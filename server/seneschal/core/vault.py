"""The data key and the secrets it encrypts (ADR-012, ADR-023).

A 256-bit data key encrypts each secret with AES-256-GCM, with the secret's name as associated
data. The data key is kept in the database wrapped by a key read from a file outside the data
directory. A new key file is made only for a database that has no data key yet, so a missing key
file never leads to a new data key over secrets that already exist.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import os
import secrets as random
import sqlite3
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from whenever import Instant

from seneschal.core.storage import Database

log = logging.getLogger(__name__)

KEY_BYTES = 32
NONCE_BYTES = 12
_DATA_KEY = "data"
_DATA_KEY_AAD = b"seneschal data key"


class KeyUnavailable(Exception):
    """The key that wraps the data key cannot be read or made."""


class SecretsLocked(Exception):
    """Secrets cannot be read or written: the data key is not available."""


def _now_ms() -> int:
    return Instant.now().timestamp(unit="millisecond")


def seal(key: bytes, plain: bytes, aad: bytes) -> bytes:
    nonce = random.token_bytes(NONCE_BYTES)
    return nonce + AESGCM(key).encrypt(nonce, plain, aad)


def open_sealed(key: bytes, sealed: bytes, aad: bytes) -> bytes:
    return AESGCM(key).decrypt(sealed[:NONCE_BYTES], sealed[NONCE_BYTES:], aad)


def read_wrapping_key(path: Path) -> bytes:
    try:
        text = path.read_text(encoding="ascii").strip()
    except FileNotFoundError as err:
        raise KeyUnavailable(f"the key file {path} does not exist") from err
    except (OSError, UnicodeDecodeError) as err:
        raise KeyUnavailable(f"the key file {path} cannot be read") from err
    try:
        key = base64.b64decode(text, validate=True)
    except binascii.Error as err:
        raise KeyUnavailable(f"the key file {path} does not hold a base64 key") from err
    if len(key) != KEY_BYTES:
        raise KeyUnavailable(f"the key file {path} does not hold a 256-bit key")
    return key


def create_wrapping_key(path: Path) -> bytes:
    """Write a new key file, readable only by this user; never over an existing one."""
    key = random.token_bytes(KEY_BYTES)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except OSError as err:
        raise KeyUnavailable(f"the key file {path} cannot be created: {err.strerror}") from err
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write(base64.b64encode(key).decode("ascii") + "\n")
    log.info("created the key file %s", path)
    return key


class Secrets:
    """Secrets in the database, encrypted with the data key."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._data_key: bytes | None = None
        self.problem: str | None = "secrets are not unlocked yet"

    @property
    def unlocked(self) -> bool:
        return self._data_key is not None

    async def unlock(self, key_file: Path) -> None:
        """Read the wrapping key and unwrap the data key, or make both on a fresh install."""
        rows = await self._db.query("SELECT wrapped FROM keys WHERE name = ?", (_DATA_KEY,))
        try:
            wrapping = await asyncio.to_thread(_wrapping_key, key_file, create=not rows)
        except KeyUnavailable as err:
            self._lock(str(err))
            return
        if rows:
            sealed = rows[0][0]
            try:
                if not isinstance(sealed, bytes):
                    raise InvalidTag
                self._data_key = open_sealed(wrapping, sealed, _DATA_KEY_AAD)
            except InvalidTag:
                self._lock(f"the key file {key_file} does not open this database's data key")
                return
        else:
            data_key = random.token_bytes(KEY_BYTES)
            wrapped = seal(wrapping, data_key, _DATA_KEY_AAD)
            await self._db.execute(
                "INSERT INTO keys (name, wrapped, created_ms) VALUES (?, ?, ?)",
                (_DATA_KEY, wrapped, _now_ms()),
            )
            self._data_key = data_key
        self.problem = None

    def _lock(self, reason: str) -> None:
        self._data_key = None
        self.problem = f"Secrets are locked: {reason}."
        log.error("secrets locked: %s", reason)

    def _key(self) -> bytes:
        if self._data_key is None:
            raise SecretsLocked(self.problem or "secrets are locked")
        return self._data_key

    def data_key(self) -> bytes:
        """The data key itself, for a backup to wrap under its passphrase (ADR-017 point 7)."""
        return self._key()

    def seal(self, plain: bytes, aad: bytes) -> bytes:
        """Encrypt other data at rest with the data key, such as voice profiles (design 13).
        `aad` binds the ciphertext to its place, so it cannot be moved to another row."""
        return seal(self._key(), plain, aad)

    def open(self, sealed: bytes, aad: bytes) -> bytes:
        """Decrypt what `seal` encrypted; raises SecretsLocked if it cannot."""
        try:
            return open_sealed(self._key(), sealed, aad)
        except InvalidTag as err:
            raise SecretsLocked("sealed data cannot be decrypted") from err

    async def get(self, name: str) -> str | None:
        key = self._key()
        rows = await self._db.query("SELECT value FROM secrets WHERE name = ?", (name,))
        if not rows:
            return None
        sealed = rows[0][0]
        try:
            if not isinstance(sealed, bytes):
                raise InvalidTag
            return open_sealed(key, sealed, _aad(name)).decode("utf-8")
        except InvalidTag as err:
            raise SecretsLocked(f"the secret {name!r} cannot be decrypted") from err

    async def set(self, name: str, value: str, actor: str) -> None:
        sealed = seal(self._key(), value.encode("utf-8"), _aad(name))
        now = _now_ms()

        def work(conn: sqlite3.Connection) -> None:
            conn.execute(
                "INSERT INTO secrets (name, value, updated_ms) VALUES (?, ?, ?) "
                "ON CONFLICT (name) DO UPDATE SET "
                "value = excluded.value, updated_ms = excluded.updated_ms",
                (name, sealed, now),
            )
            conn.execute(
                "INSERT INTO audit (at_ms, actor, action, detail) VALUES (?, ?, ?, ?)",
                (now, actor, "secret.set", json.dumps({"name": name})),
            )

        await self._db.transaction(work)

    async def delete(self, name: str, actor: str) -> None:
        now = _now_ms()

        def work(conn: sqlite3.Connection) -> None:
            conn.execute("DELETE FROM secrets WHERE name = ?", (name,))
            conn.execute(
                "INSERT INTO audit (at_ms, actor, action, detail) VALUES (?, ?, ?, ?)",
                (now, actor, "secret.delete", json.dumps({"name": name})),
            )

        await self._db.transaction(work)

    async def names(self) -> list[str]:
        return [str(r[0]) for r in await self._db.query("SELECT name FROM secrets ORDER BY name")]


def _wrapping_key(key_file: Path, *, create: bool) -> bytes:
    """The wrapping key; a new one only when allowed and none exists."""
    if create and not key_file.exists():
        return create_wrapping_key(key_file)
    return read_wrapping_key(key_file)


def _aad(name: str) -> bytes:
    return b"secret:" + name.encode("utf-8")
