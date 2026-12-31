"""Display clients' pairings (design 12, 13; ADR-009, ADR-012).

The administrator pairs each display client in the panel, saying what people call it and where it
is: with one of Home Assistant's satellites, or in an area. Its token is shown once, in its pairing
code, kept hashed, and revocable. A display client is not a companion service: there may be any
number of them, and each says what it is and what it can do when it connects.

What a pairing's client last said of itself (its hello and its commands) is remembered, so that
the panel can show it and set its voice settings while it is offline. It is forgotten when the
administrator says so, when the pairing is revoked, or after `DisplayMemory.forget_after_days`
without a connection.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from collections.abc import Iterable
from typing import Annotated

import seneschal_surface as surface
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    ValidationError,
    model_validator,
)
from whenever import Instant

from seneschal.core.storage import Database


def _now_ms() -> int:
    return Instant.now().timestamp(unit="millisecond")


def _hash(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


class DisplayPlace(BaseModel):
    """Where a display client is: with a satellite, or in an area, or not said."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: The Home Assistant device of the satellite that is the display's own (design 10.2).
    satellite_device_id: str | None = Field(default=None, max_length=256)
    #: The Home Assistant area of a display without a satellite of its own.
    area_id: str | None = Field(default=None, max_length=256)

    @model_validator(mode="after")
    def _one(self) -> DisplayPlace:
        if self.satellite_device_id is not None and self.area_id is not None:
            raise ValueError("a display is with a satellite or in an area, not both")
        return self


class DisplayName(BaseModel):
    """What people call a display client, and what the characters call it: "the kitchen display"."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class DisplayPairing(DisplayPlace):
    """A display client's pairing as the panel sees it: never its token."""

    id: int
    name: str
    created_ms: int
    last_used_ms: int | None


class NewDisplay(DisplayPlace, DisplayName):
    #: Seneschal's own address, host and port, for the pairing code; None: the address this
    #: request came to. Not a reverse proxy's, whose certificate the display would refuse.
    address: str | None = Field(default=None, pattern=r"^[A-Za-z0-9._:\[\]-]{1,255}$")


#: The modules that hold display clients' settings, by instance name.
DISPLAY_MODULE = "core.skill.display"
PRESENCE_MODULE = "core.surface.display"
REMINDERS_MODULE = "core.skill.reminders"
#: The settings key of `DisplayMemory`.
DISPLAY_MEMORY = "displays"


class DisplayMemory(BaseModel):
    """How long Seneschal remembers a display client that has not connected."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Days without a connection before a display client is forgotten; None: never.
    forget_after_days: int | None = Field(default=30, ge=1, le=3650)


class Remembered(BaseModel):
    """What a pairing's client last said of itself, and when it was last connected."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    pairing_id: int
    hello: surface.Hello
    commands: tuple[surface.Command, ...]
    seen_ms: int


_COMMANDS = TypeAdapter(tuple[surface.Command, ...])


class DisplayError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


_COLUMNS = "id, name, created_ms, last_used_ms, satellite_device_id, area_id"


def _pairing(row: tuple[object, ...]) -> DisplayPairing:
    used, satellite, area = row[3:6]
    return DisplayPairing(
        id=int(str(row[0])),
        name=str(row[1]),
        created_ms=int(str(row[2])),
        last_used_ms=None if used is None else int(str(used)),
        satellite_device_id=None if satellite is None else str(satellite),
        area_id=None if area is None else str(area),
    )


class DisplayPairings:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def _write(self, sql: str, params: tuple[object, ...]) -> list[tuple[object, ...]]:
        def work(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
            return [tuple(r) for r in conn.execute(sql, params).fetchall()]

        return await self._db.transaction(work)

    async def _write_name(
        self, name: str, sql: str, params: tuple[object, ...], pairing_id: int | None = None
    ) -> list[tuple[object, ...]]:
        """Write a pairing's name, unless another has it: people could not say which they mean."""

        def work(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
            others = conn.execute(
                "SELECT name FROM display_pairings WHERE id IS NOT ?", (pairing_id,)
            )
            if name.casefold() in {str(other).casefold() for (other,) in others}:
                raise DisplayError("name_taken", f"Another display client is called {name}.")
            return [tuple(r) for r in conn.execute(sql, params).fetchall()]

        return await self._db.transaction(work)

    async def issue(self, name: str, place: DisplayPlace) -> tuple[DisplayPairing, str]:
        """A new pairing and its token, which is not kept; raises DisplayError("name_taken")."""
        token = secrets.token_urlsafe(32)
        rows = await self._write_name(
            name,
            "INSERT INTO display_pairings "
            "(name, token_hash, created_ms, satellite_device_id, area_id) "
            f"VALUES (?, ?, ?, ?, ?) RETURNING {_COLUMNS}",
            (name, _hash(token), _now_ms(), place.satellite_device_id, place.area_id),
        )
        return _pairing(rows[0]), token

    async def rename(self, pairing_id: int, name: str) -> DisplayPairing:
        """Change what people call a pairing's client; raises DisplayError("name_taken")."""
        rows = await self._write_name(
            name,
            f"UPDATE display_pairings SET name = ? WHERE id = ? RETURNING {_COLUMNS}",
            (name, pairing_id),
            pairing_id,
        )
        if not rows:
            raise DisplayError("not_found", "No such display client.")
        return _pairing(rows[0])

    async def place(self, pairing_id: int, place: DisplayPlace) -> DisplayPairing:
        """Say where a pairing's client is."""
        rows = await self._write(
            "UPDATE display_pairings SET satellite_device_id = ?, area_id = ? WHERE id = ? "
            f"RETURNING {_COLUMNS}",
            (place.satellite_device_id, place.area_id, pairing_id),
        )
        if not rows:
            raise DisplayError("not_found", "No such display client.")
        return _pairing(rows[0])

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
        await self.forget(pairing_id)
        rows = await self._write(
            f"DELETE FROM display_pairings WHERE id = ? RETURNING {_COLUMNS}", (pairing_id,)
        )
        if not rows:
            raise DisplayError("not_found", "No such display client.")
        return _pairing(rows[0])

    # What each pairing's client last said of itself.

    async def remember(
        self,
        pairing_id: int,
        hello: surface.Hello,
        commands: Iterable[surface.Command] | None,
    ) -> None:
        """Note a client's hello and commands, as connected now; with `commands` None (a
        client that has not declared since it connected), keep the commands remembered."""
        listed = None
        if commands is not None:
            ordered = sorted(commands, key=lambda c: c.id)
            listed = json.dumps([c.model_dump(mode="json") for c in ordered])
        await self._write(
            "INSERT INTO display_seen (pairing_id, hello, commands, seen_ms) "
            "SELECT id, ?, coalesce(?, '[]'), ? FROM display_pairings WHERE id = ? "
            "ON CONFLICT (pairing_id) DO UPDATE SET hello = excluded.hello, "
            "commands = coalesce(?, commands), seen_ms = excluded.seen_ms",
            (hello.model_dump_json(), listed, _now_ms(), pairing_id, listed),
        )

    async def remembered(self) -> dict[int, Remembered]:
        """Each pairing's remembered client; one whose record no longer reads is left out."""
        rows = await self._db.query(
            "SELECT pairing_id, hello, commands, seen_ms FROM display_seen ORDER BY pairing_id"
        )
        found: dict[int, Remembered] = {}
        for row in rows:
            try:
                found[int(str(row[0]))] = Remembered(
                    pairing_id=int(str(row[0])),
                    hello=surface.Hello.model_validate_json(str(row[1])),
                    commands=_COMMANDS.validate_json(str(row[2])),
                    seen_ms=int(str(row[3])),
                )
            except ValidationError:
                continue
        return found

    async def forget(self, pairing_id: int) -> Remembered | None:
        """Forget a pairing's client; what was remembered, if anything."""
        found = (await self.remembered()).get(pairing_id)
        await self._write("DELETE FROM display_seen WHERE pairing_id = ?", (pairing_id,))
        return found

    async def seen_before(self, cutoff_ms: int) -> list[int]:
        """The pairings whose client was last connected before `cutoff_ms`."""
        rows = await self._db.query(
            "SELECT pairing_id FROM display_seen WHERE seen_ms < ? ORDER BY pairing_id",
            (cutoff_ms,),
        )
        return [int(str(r[0])) for r in rows]
