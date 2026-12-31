"""Feedback: what someone says was wrong with a reply, for the administrator (core.skill.feedback).

Requests are otherwise not kept in words. The last exchange on each satellite or chat is held in
memory for five minutes, so that it can be reported (and in `Conversation`, so that its reply can be
said again). A report is kept only because someone asked for it, encrypted with the data key, for
the time the retention settings give. Like debug capture, reports are left out of snapshots and
backups, which would outlive that time.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from pydantic import BaseModel, ConfigDict
from whenever import Instant

from seneschal.api import RequestContext
from seneschal.core.storage import Database
from seneschal.core.vault import Secrets, SecretsLocked

log = logging.getLogger(__name__)

#: Reports live in this table, which snapshots, backups and undo copies leave out.
FEEDBACK_TABLE = "feedback"
#: How long the last exchange can be reported.
RECENT_S = 300.0
#: The newest reports kept, whatever their age.
REPORTS_KEPT = 1000
#: The most of any text kept, in characters.
TEXT_MAX = 2000
DAY_MS = 24 * 3600 * 1000


@dataclass
class Exchange:
    """One request and what came of it, filled in as it is answered."""

    character_id: str = ""
    #: The request; and, when it answered a question, the request that led to the question.
    text: str = ""
    first: str = ""
    reply: str = ""
    outcome: str = ""
    tool: str | None = None
    area_id: str | None = None
    person_id: str | None = None
    trace_id: str | None = None
    #: The entities that the reply was about; never part of a report.
    about: tuple[str, ...] = ()
    #: Whether it was a request at all, rather than a step of an enrolment.
    request: bool = True
    at_ms: int = field(default_factory=lambda: _now_ms())  # noqa: PLW0108 - defined below

    @property
    def heard(self) -> str:
        return f"{self.first}, {self.text}" if self.first else self.text


class Report(BaseModel):
    """What someone reported. The person is kept by ID: their name goes when they do."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    character_id: str
    heard: str
    expected: str
    reply: str
    outcome: str
    tool: str | None
    area_id: str | None
    person_id: str | None
    trace_id: str | None


@dataclass(frozen=True)
class KeptReport:
    id: int
    at_ms: int
    done: bool
    report: Report


class Feedback:
    """The recent exchanges, and the reports kept (`seneschal.api.FeedbackBox`)."""

    def __init__(
        self, db: Database, secrets: Secrets, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._db = db
        self._secrets = secrets
        self._clock = clock
        self._recent: dict[str, tuple[Exchange, float]] = {}
        #: How many days reports are kept, from the retention settings; None keeps them.
        self.kept_days: int | None = 30

    # What was just said.

    def remember(self, key: str | None, exchange: Exchange) -> None:
        """Hold the last exchange of a satellite or chat. Reporting one, and ending a
        conversation, leave the one before to be reported."""
        self.forget_old()
        if key is None or not exchange.request:
            return
        if exchange.outcome == "core.ask.cancelled" or exchange.outcome.startswith(
            "core.feedback."
        ):
            return
        self._recent[key] = exchange, self._clock()

    def forget_old(self) -> None:
        now = self._clock()
        self._recent = {k: v for k, v in self._recent.items() if now - v[1] < RECENT_S}

    def _last(self, context: RequestContext) -> Exchange | None:
        self.forget_old()
        found = self._recent.get(place(context.device_id, context.conversation_id) or "")
        return None if found is None else found[0]

    def last(self, context: RequestContext) -> str | None:
        found = self._last(context)
        return None if found is None else found.heard

    # Reports.

    @property
    def ready(self) -> bool:
        return self._secrets.unlocked and not self._db.read_only

    async def send(self, context: RequestContext, expected: str) -> bool:
        found = self._last(context)
        if found is None or not self.ready:
            return False
        report = Report(
            character_id=found.character_id,
            heard=found.heard[:TEXT_MAX],
            expected=expected[:TEXT_MAX],
            reply=found.reply[:TEXT_MAX],
            outcome=found.outcome,
            tool=found.tool,
            area_id=found.area_id,
            person_id=found.person_id,
            trace_id=found.trace_id,
        )
        try:
            sealed = self._secrets.seal(report.model_dump_json().encode("utf-8"), _aad(found.at_ms))
            await self._db.execute(
                "INSERT INTO feedback (at_ms, done, report) VALUES (?, 0, ?)",
                (found.at_ms, sealed),
            )
        except SecretsLocked:
            return False
        except Exception:
            log.exception("a report could not be kept")
            return False
        # Reported once: "that's wrong" again is about nothing.
        self._recent.pop(place(context.device_id, context.conversation_id) or "", None)
        return True

    def _oldest_ms(self) -> int:
        return 0 if self.kept_days is None else _now_ms() - self.kept_days * DAY_MS

    async def all(self) -> list[KeptReport]:
        """The reports, newest first. Raises `SecretsLocked`."""
        rows = await self._db.query(
            "SELECT id, at_ms, done, report FROM feedback WHERE at_ms >= ? "
            "ORDER BY at_ms DESC, id DESC",
            (self._oldest_ms(),),
        )
        found: list[KeptReport] = []
        for id_, at, done, sealed in rows:
            assert isinstance(sealed, bytes)
            at_ms = int(str(at))
            report = Report.model_validate_json(self._secrets.open(sealed, _aad(at_ms)))
            found.append(KeptReport(int(str(id_)), at_ms, bool(done), report))
        return found

    async def new(self) -> int:
        """How many reports are not marked done."""
        rows = await self._db.query(
            "SELECT COUNT(*) FROM feedback WHERE done = 0 AND at_ms >= ?", (self._oldest_ms(),)
        )
        return int(str(rows[0][0]))

    async def exists(self, report_id: int) -> bool:
        return bool(await self._db.query("SELECT 1 FROM feedback WHERE id = ?", (report_id,)))

    async def mark(self, report_id: int, *, done: bool) -> None:
        await self._db.execute("UPDATE feedback SET done = ? WHERE id = ?", (int(done), report_id))

    async def delete(self, report_id: int) -> None:
        await self._db.execute("DELETE FROM feedback WHERE id = ?", (report_id,))

    async def prune(self) -> None:
        """Delete what has been kept for its time, and all but the newest."""
        self.forget_old()
        await self._db.execute(
            "DELETE FROM feedback WHERE at_ms < ? OR id NOT IN "
            "(SELECT id FROM feedback ORDER BY at_ms DESC, id DESC LIMIT ?)",
            (self._oldest_ms(), REPORTS_KEPT),
        )


def place(device_id: str | None, conversation_id: str | None) -> str | None:
    """Where an exchange happened: a satellite, whose conversations each have an ID of their
    own; or else a chat."""
    return device_id or conversation_id


def _now_ms() -> int:
    return Instant.now().timestamp(unit="millisecond")


def _aad(at_ms: int) -> bytes:
    return f"feedback:{at_ms}".encode("ascii")
