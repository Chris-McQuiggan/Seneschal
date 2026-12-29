"""People, their voice profiles and their recent match scores (design 7.3, 13).

A voice profile is the centroid of a person's enrolment embeddings, encrypted with the data key
and bound to its person and model. Enrolment recordings are not kept: each is embedded and then
dropped, and only the profile stays. Match scores are kept for 30 days so the administrator can
tune the threshold and margin; they never leave the database (ADR-022).
"""

from __future__ import annotations

import math
import secrets
import sqlite3
import struct
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field
from whenever import Instant

from seneschal.api import PersonNeed
from seneschal.core.storage import Database
from seneschal.core.vault import Secrets

IDENTITY_SETTINGS = "identity"
DAY_MS = 24 * 3600 * 1000


def _now_ms() -> int:
    return Instant.now().timestamp(unit="millisecond")


class IdentitySettings(BaseModel):
    """How sure a voice match must be (design 7.3). The S6 baseline suggests these defaults."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: The least cosine similarity to a person's profile that counts as that person.
    threshold: float = Field(default=0.45, ge=0.0, le=1.0)
    #: How far the best person must be ahead of the second.
    margin: float = Field(default=0.1, ge=0.0, le=1.0)


#: Where the administrator's changes to what tools need of a person are kept.
PERSON_NEEDS = "person_needs"


class PersonNeeds(BaseModel):
    """The administrator's changes to what each tool needs of a person (design 7.3), by tool ID;
    a tool not named keeps what it declares."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tools: dict[str, PersonNeed] = Field(default_factory=dict[str, PersonNeed], max_length=1000)


class Person(BaseModel):
    """A person as the panel sees it: never their profile."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    created_ms: int
    #: A child's enrolment needs an administrator to confirm it (design 7.3).
    child: bool = False
    #: The speaker model their profile was made with; None until they are enrolled.
    model: str | None = None
    samples: int = 0
    enrolled_ms: int | None = None


class PersonDraft(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1, max_length=64, pattern=r"\S")
    child: bool = False


class Score(BaseModel):
    """One request's best match, kept for tuning: the similarity, the lead over the second
    person, and whether it was accepted."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    at_ms: int
    score: float
    margin: float
    accepted: bool


class PeopleError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Profile:
    person_id: str
    name: str
    model: str
    centroid: tuple[float, ...]


@dataclass(frozen=True)
class Match:
    """The best person for an embedding. `person_id` is set only when it was accepted."""

    person_id: str | None
    best_id: str | None
    score: float
    margin: float
    #: The runner-up, when there is one.
    second_id: str | None = None


def normalised(vector: Sequence[float]) -> tuple[float, ...]:
    length = math.sqrt(sum(v * v for v in vector))
    if length == 0 or not math.isfinite(length):
        raise ValueError("an embedding must have a length")
    return tuple(v / length for v in vector)


def centroid(vectors: Sequence[Sequence[float]]) -> tuple[float, ...]:
    """The normalised mean of normalised embeddings."""
    units = [normalised(v) for v in vectors]
    if not units or len({len(u) for u in units}) != 1:
        raise ValueError("embeddings of one size are needed")
    return normalised([sum(column) for column in zip(*units, strict=True)])


def best_match(
    vector: Sequence[float], profiles: Sequence[Profile], settings: IdentitySettings
) -> Match:
    """Cosine similarity against each profile of the vector's size; accepted when the best
    reaches the threshold and leads the second by the margin."""
    unit = normalised(vector)
    scored = sorted(
        (
            (sum(a * b for a, b in zip(unit, p.centroid, strict=True)), p.person_id)
            for p in profiles
            if len(p.centroid) == len(unit)
        ),
        reverse=True,
    )
    if not scored:
        return Match(None, None, 0.0, 0.0)
    best, best_id = scored[0]
    second, second_id = scored[1] if len(scored) > 1 else (-1.0, None)
    margin = min(best - second, 2.0)
    accepted = best >= settings.threshold and margin >= settings.margin
    return Match(best_id if accepted else None, best_id, best, margin, second_id)


def _pack(vector: Sequence[float]) -> bytes:
    return struct.pack(f"<{len(vector)}f", *vector)


def _unpack(data: bytes) -> tuple[float, ...]:
    return struct.unpack(f"<{len(data) // 4}f", data)


def _aad(person_id: str, model: str) -> bytes:
    return f"voice-profile\x00{person_id}\x00{model}".encode()


_PERSON = (
    "SELECT p.id, p.name, p.created_ms, v.model, v.samples, v.updated_ms, p.child "
    "FROM people p LEFT JOIN voice_profiles v ON v.person_id = p.id"
)


async def _nothing() -> None:
    return


class People:
    def __init__(self, db: Database, vault: Secrets) -> None:
        self._db = db
        self._vault = vault
        self._profiles: list[Profile] | None = None
        #: How long match scores are kept, from the retention settings (design 13); None
        #: keeps them.
        self.scores_kept_days: int | None = 30
        #: Called after someone was added, renamed or deleted.
        self.on_names_changed: Callable[[], Awaitable[None]] = _nothing

    async def all(self) -> list[Person]:
        rows = await self._db.query(f"{_PERSON} ORDER BY p.name COLLATE NOCASE")
        return [_person(r) for r in rows]

    async def get(self, person_id: str) -> Person:
        rows = await self._db.query(f"{_PERSON} WHERE p.id = ?", (person_id,))
        if not rows:
            raise PeopleError("not_found", "No such person.")
        return _person(rows[0])

    async def add(self, name: str, *, child: bool = False) -> Person:
        person_id = "p" + secrets.token_hex(6)
        name = name.strip()

        def work(conn: sqlite3.Connection) -> None:
            try:
                conn.execute(
                    "INSERT INTO people (id, name, created_ms, child) VALUES (?, ?, ?, ?)",
                    (person_id, name, _now_ms(), int(child)),
                )
            except sqlite3.IntegrityError as err:
                raise PeopleError("name_taken", f"Someone is already called {name}.") from err

        await self._db.transaction(work)
        await self.on_names_changed()
        return await self.get(person_id)

    async def rename(self, person_id: str, name: str, *, child: bool | None = None) -> Person:
        """Change a person's name, and whether they are a child when `child` is given."""
        name = name.strip()

        def work(conn: sqlite3.Connection) -> int:
            try:
                cur = conn.execute(
                    "UPDATE people SET name = ?, child = coalesce(?, child) WHERE id = ?",
                    (name, None if child is None else int(child), person_id),
                )
            except sqlite3.IntegrityError as err:
                raise PeopleError("name_taken", f"Someone is already called {name}.") from err
            return cur.rowcount

        if not await self._db.transaction(work):
            raise PeopleError("not_found", "No such person.")
        self._profiles = None
        await self.on_names_changed()
        return await self.get(person_id)

    async def delete(self, person_id: str) -> Person:
        """Remove a person with their voice profile and scores."""
        person = await self.get(person_id)
        await self._db.execute("DELETE FROM people WHERE id = ?", (person_id,))
        self._profiles = None
        await self.on_names_changed()
        return person

    async def set_profile(
        self, person_id: str, model: str, vector: Sequence[float], samples: int
    ) -> Person:
        await self.get(person_id)
        sealed = self._vault.seal(_pack(normalised(vector)), _aad(person_id, model))
        await self._db.execute(
            "INSERT INTO voice_profiles (person_id, model, samples, sealed, updated_ms) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT (person_id) DO UPDATE SET "
            "model = excluded.model, samples = excluded.samples, sealed = excluded.sealed, "
            "updated_ms = excluded.updated_ms",
            (person_id, model, samples, sealed, _now_ms()),
        )
        self._profiles = None
        return await self.get(person_id)

    async def forget_profile(self, person_id: str) -> Person:
        await self.get(person_id)
        await self._db.execute("DELETE FROM voice_profiles WHERE person_id = ?", (person_id,))
        self._profiles = None
        return await self.get(person_id)

    async def profiles(self, model: str) -> list[Profile]:
        """The voice profiles made with `model`, decrypted and kept in memory until a change.
        A profile made with another model cannot be compared, and needs enrolling again."""
        if self._profiles is None:
            rows = await self._db.query(
                "SELECT v.person_id, p.name, v.model, v.sealed FROM voice_profiles v "
                "JOIN people p ON p.id = v.person_id"
            )
            loaded: list[Profile] = []
            for person_id, name, row_model, sealed in rows:
                assert isinstance(sealed, bytes)
                plain = self._vault.open(sealed, _aad(str(person_id), str(row_model)))
                loaded.append(Profile(str(person_id), str(name), str(row_model), _unpack(plain)))
            self._profiles = loaded
        return [p for p in self._profiles if p.model == model]

    async def export(self, person_id: str) -> dict[str, object]:
        """Everything Seneschal keeps about a person, for them to take away (design 13): their
        voice profile included, decrypted."""
        person = await self.get(person_id)
        rows = await self._db.query(
            "SELECT model, samples, sealed, updated_ms FROM voice_profiles WHERE person_id = ?",
            (person_id,),
        )
        profile: dict[str, object] | None = None
        if rows:
            model, samples, sealed, updated_ms = rows[0]
            assert isinstance(sealed, bytes)
            vector = _unpack(self._vault.open(sealed, _aad(person_id, str(model))))
            profile = {
                "model": str(model),
                "samples": int(str(samples)),
                "enrolled_ms": int(str(updated_ms)),
                "centroid": list(vector),
            }
        return {
            "format": "seneschal-person",
            "version": 1,
            "person": {"name": person.name, "child": person.child, "created_ms": person.created_ms},
            "voice_profile": profile,
            "match_scores": [s.model_dump() for s in await self.scores(person_id)],
        }

    async def record_score(self, match: Match) -> None:
        if match.best_id is None:
            return
        await self._db.execute(
            "INSERT INTO match_scores (person_id, at_ms, score, margin, accepted) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                match.best_id,
                _now_ms(),
                round(match.score, 4),
                round(match.margin, 4),
                int(match.person_id is not None),
            ),
        )

    async def scores(self, person_id: str) -> list[Score]:
        await self.get(person_id)
        rows = await self._db.query(
            "SELECT at_ms, score, margin, accepted FROM match_scores "
            "WHERE person_id = ? AND at_ms >= ? ORDER BY at_ms DESC LIMIT 500",
            (person_id, self._scores_since()),
        )
        return [
            Score(at_ms=int(str(a)), score=float(str(s)), margin=float(str(m)), accepted=bool(c))
            for a, s, m, c in rows
        ]

    def _scores_since(self) -> int:
        days = self.scores_kept_days
        return 0 if days is None else _now_ms() - days * DAY_MS

    async def prune_scores(self) -> None:
        if self.scores_kept_days is not None:
            await self._db.execute(
                "DELETE FROM match_scores WHERE at_ms < ?", (self._scores_since(),)
            )


def _person(row: Sequence[object]) -> Person:
    return Person(
        id=str(row[0]),
        name=str(row[1]),
        created_ms=int(str(row[2])),
        model=None if row[3] is None else str(row[3]),
        samples=0 if row[4] is None else int(str(row[4])),
        enrolled_ms=None if row[5] is None else int(str(row[5])),
        child=bool(row[6]),
    )
