"""Passkeys for administrators (ADR-027): adding one, and signing in with it."""

from __future__ import annotations

import ipaddress
import json
import logging
import secrets
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from fido2.server import Fido2Server, reject_cross_origin
from fido2.webauthn import (
    AttestedCredentialData,
    AuthenticationResponse,
    PublicKeyCredentialDescriptor,
    PublicKeyCredentialRpEntity,
    PublicKeyCredentialType,
    PublicKeyCredentialUserEntity,
    RegistrationResponse,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from seneschal.core.accounts import Account, AccountError, Accounts, Session, now_ms, write_audit
from seneschal.core.storage import Database

#: How long the browser may take to come back with a passkey.
CEREMONY_MS = 5 * 60 * 1000
MAX_WAITING = 1000
MAX_PASSKEYS = 20
MAX_NAME = 64
#: ES256, EdDSA and RS256: between them, what authenticators and password managers make.
_ALGORITHMS = (-7, -8, -257)
_REQUIRED = UserVerificationRequirement.REQUIRED

logging.getLogger("fido2").setLevel(logging.WARNING)  # it logs each credential's ID


@dataclass(frozen=True)
class Site:
    """Where the panel was opened: passkeys are bound to its host name."""

    origin: str
    host: str

    @classmethod
    def at(cls, scheme: str, netloc: str) -> Site | None:
        """None where browsers allow no passkeys: at an IP address, or without HTTPS."""
        try:
            host = urlsplit(f"//{netloc}").hostname
        except ValueError:
            return None
        if scheme != "https" or not host:
            return None
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return cls(f"{scheme}://{netloc.lower()}", host)
        return None


@dataclass(frozen=True)
class Passkey:
    id: int
    name: str
    #: The host name it works on.
    host: str
    created_ms: int
    last_used_ms: int | None


@dataclass(frozen=True)
class _Waiting:
    site: Site
    state: Any
    made_ms: int
    account_id: int | None  # None when signing in


def _server(site: Site) -> Any:  # Any: the library leaves some of its methods' types out
    return Fido2Server(
        PublicKeyCredentialRpEntity(name="Seneschal", id=site.host),
        verify_origin=lambda origin: origin == site.origin,
        verify_top_origin=reject_cross_origin,
        timeout=CEREMONY_MS,
        allowed_algorithms=_ALGORITHMS,
    )


def _options(options: Any) -> dict[str, Any]:
    """What the browser is asked, as WebAuthn's JSON."""
    return json.loads(json.dumps(dict(options.public_key)))


class Passkeys:
    """Administrators' passkeys, in the database; what a browser was asked, in memory."""

    def __init__(self, db: Database, accounts: Accounts, now: Callable[[], int] = now_ms) -> None:
        self._db = db
        self._accounts = accounts
        self._now = now
        self._waiting: dict[bytes, _Waiting] = {}  # by challenge

    async def list(self, account_id: int) -> list[Passkey]:
        rows = await self._db.query(
            "SELECT id, name, host, created_ms, last_used_ms FROM account_passkeys "
            "WHERE account_id = ? ORDER BY created_ms, id",
            (account_id,),
        )
        return [
            Passkey(
                int(str(pid)),
                str(name),
                str(host),
                int(str(created)),
                None if used is None else int(str(used)),
            )
            for pid, name, host, created, used in rows
        ]

    async def usable(self, site: Site | None) -> bool:
        """Whether any passkey works where the panel was opened."""
        return site is not None and bool(
            await self._db.query(
                "SELECT 1 FROM account_passkeys WHERE host = ? LIMIT 1", (site.host,)
            )
        )

    # Adding and removing.

    async def begin_adding(
        self, account: Account, password: str, site: Site | None
    ) -> dict[str, Any]:
        """What to ask the browser for, to make a passkey; `add` finishes it."""
        site = _needed(site)
        await self._accounts.confirm(account.id, password)
        rows = await self._db.query(
            "SELECT credential_id FROM account_passkeys WHERE account_id = ?", (account.id,)
        )
        _check_room(len(rows))
        options, state = _server(site).register_begin(
            # The handle says nothing about the account: passkeys are found by their own ID.
            PublicKeyCredentialUserEntity(
                name=account.name, id=secrets.token_bytes(32), display_name=account.name
            ),
            credentials=[
                PublicKeyCredentialDescriptor(type=PublicKeyCredentialType.PUBLIC_KEY, id=row[0])
                for row in rows
                if isinstance(row[0], bytes)
            ],
            resident_key_requirement=ResidentKeyRequirement.REQUIRED,
            user_verification=_REQUIRED,
        )
        self._wait(options.public_key.challenge, _Waiting(site, state, self._now(), account.id))
        return _options(options)

    async def add(
        self, account: Account, name: str, response: dict[str, Any], site: Site | None
    ) -> None:
        name = name.strip()
        if not name or len(name) > MAX_NAME or not name.isprintable():
            raise AccountError("name_invalid", f"Use 1 to {MAX_NAME} printable characters.")
        site = _needed(site)
        try:
            parsed = RegistrationResponse.from_dict(response)
            waiting = self._answered(parsed.response.client_data.challenge, site, account.id)
            made = _server(site).register_complete(waiting.state, parsed).credential_data
            assert made is not None  # `register_complete` checks it
        except AccountError:
            raise
        except Exception as err:  # whatever a response from outside can break
            raise AccountError("passkey_wrong", "That passkey could not be checked.") from err
        now = self._now()

        def work(conn: sqlite3.Connection) -> None:
            count = "SELECT COUNT(*) FROM account_passkeys WHERE account_id = ?"
            _check_room(int(conn.execute(count, (account.id,)).fetchone()[0]))
            try:
                conn.execute(
                    "INSERT INTO account_passkeys "
                    "(account_id, credential_id, credential, name, host, created_ms) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (account.id, made.credential_id, bytes(made), name, site.host, now),
                )
            except sqlite3.IntegrityError as err:
                raise AccountError("exists", "That passkey is here already.") from err
            write_audit(
                conn, now, account.name, "account.passkey_add", {"name": name, "host": site.host}
            )

        await self._db.transaction(work)

    async def remove(self, account: Account, passkey_id: int, password: str) -> None:
        await self._accounts.confirm(account.id, password)
        now = self._now()

        def work(conn: sqlite3.Connection) -> None:
            row = conn.execute(
                "DELETE FROM account_passkeys WHERE id = ? AND account_id = ? RETURNING name, host",
                (passkey_id, account.id),
            ).fetchone()
            if row is None:
                raise AccountError("not_found", "No such passkey.")
            write_audit(
                conn,
                now,
                account.name,
                "account.passkey_remove",
                {"name": str(row[0]), "host": str(row[1])},
            )

        await self._db.transaction(work)

    # Signing in.

    def begin_sign_in(self, site: Site | None) -> dict[str, Any]:
        """What to ask the browser for; it offers whichever passkeys it has for this host."""
        site = _needed(site)
        options, state = _server(site).authenticate_begin(user_verification=_REQUIRED)
        self._wait(options.public_key.challenge, _Waiting(site, state, self._now(), None))
        return _options(options)

    async def sign_in(
        self, response: dict[str, Any], site: Site | None, client: str
    ) -> tuple[str, Session]:
        """Sign in with a passkey alone: it is something the administrator has, opened with
        something they know or are, so no code is asked for."""
        site = _needed(site)
        # Counted apart from passwords: a passkey cannot be guessed, so someone guessing passwords
        # does not keep it out, and it does not clear their count.
        key = f"passkey:{client}"
        limiter = self._accounts.limiter
        if wait := limiter.wait_s(key):
            raise AccountError("rate_limited", f"Too many attempts; try again in {wait} s.")
        limiter.failed(key)
        try:
            passkey_id, account = await self._check(response, site)
        except AccountError:
            now = self._now()
            await self._db.transaction(
                lambda conn: write_audit(
                    conn, now, "anonymous", "session.failed", {"with": "passkey"}
                )
            )
            raise
        limiter.succeeded(key)
        await self._db.execute(
            "UPDATE account_passkeys SET last_used_ms = ? WHERE id = ?", (self._now(), passkey_id)
        )
        return await self._accounts.start_session(account, {"with": "passkey"})

    async def _check(self, response: dict[str, Any], site: Site) -> tuple[int, Account]:
        try:
            parsed = AuthenticationResponse.from_dict(response)
            waiting = self._answered(parsed.response.client_data.challenge, site, None)
            rows = await self._db.query(
                "SELECT id, account_id, credential FROM account_passkeys "
                "WHERE credential_id = ? AND host = ?",
                (parsed.raw_id, site.host),
            )
            if not rows:
                raise AccountError(
                    "passkey_unknown",
                    "Seneschal does not know that passkey. It may have been removed here; "
                    "sign in with your password.",
                )
            passkey_id, account_id, stored = rows[0]
            assert isinstance(stored, bytes)
            _server(site).authenticate_complete(
                waiting.state, [AttestedCredentialData(stored)], parsed
            )
        except AccountError:
            raise
        except Exception as err:  # whatever a response from outside can break
            raise AccountError("passkey_wrong", "That passkey could not be checked.") from err
        account = await self._accounts.get(int(str(account_id)))
        if account is None:
            raise AccountError("passkey_wrong", "That passkey could not be checked.")
        return int(str(passkey_id)), account

    # What browsers were asked.

    def _wait(self, challenge: bytes, waiting: _Waiting) -> None:
        old = self._now() - CEREMONY_MS
        self._waiting = {c: w for c, w in self._waiting.items() if w.made_ms > old}
        while len(self._waiting) >= MAX_WAITING:  # anyone can ask, so forget the oldest
            del self._waiting[next(iter(self._waiting))]
        self._waiting[challenge] = waiting

    def _answered(self, challenge: bytes, site: Site, account_id: int | None) -> _Waiting:
        """What was asked with this challenge, which counts once."""
        waiting = self._waiting.pop(challenge, None)
        if (
            waiting is None
            or waiting.site != site
            or waiting.account_id != account_id
            or self._now() - waiting.made_ms > CEREMONY_MS
        ):
            raise AccountError("passkey_expired", "That took too long. Try again.")
        return waiting


def _needed(site: Site | None) -> Site:
    if site is None:
        raise AccountError(
            "passkeys_unavailable",
            "Passkeys need the panel to be opened by a host name, not an IP address.",
        )
    return site


def _check_room(count: int) -> None:
    if count >= MAX_PASSKEYS:
        raise AccountError("enough_passkeys", f"An account can have {MAX_PASSKEYS} passkeys.")
