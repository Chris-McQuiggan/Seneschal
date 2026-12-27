"""Admin accounts, the first-account setup code, sign-in limits and sessions (ADR-023), and
two-step sign-in (ADR-027). Passkeys are in `passkeys.py`."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import secrets
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from whenever import Instant

from seneschal.core import totp
from seneschal.core.storage import Database
from seneschal.core.vault import Secrets, SecretsLocked

log = logging.getLogger(__name__)

SETUP_CODE_FILE = "admin-setup-code"
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 32 symbols, none easily confused
_CODE_LENGTH = 16  # 80 bits
MIN_PASSWORD = 12
MAX_PASSWORD = 1024
MAX_NAME = 64
FREE_FAILURES = 5
MAX_WAIT_S = 15 * 60
IDLE_MS = 12 * 3600 * 1000
LIFETIME_MS = 7 * 24 * 3600 * 1000
_TOUCH_MS = 60 * 1000
RECOVERY_CODES = 10
#: How long a new authenticator may take to be confirmed with its first code.
ENROL_MS = 15 * 60 * 1000


class AccountError(Exception):
    """A request about accounts that cannot be done; the message is safe to show."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Account:
    id: int
    name: str
    created_ms: int
    #: Whether signing in also needs a code from an authenticator app.
    two_step: bool = False
    recovery_codes: int = 0


@dataclass(frozen=True)
class Session:
    account: Account
    csrf: str
    created_ms: int


@dataclass(frozen=True)
class NewAuthenticator:
    """What an authenticator app needs; shown once and kept only once a code confirms it."""

    secret: str
    uri: str


_ACCOUNT = (
    "a.id, a.name, a.created_ms, "
    "EXISTS (SELECT 1 FROM account_two_step t WHERE t.account_id = a.id), "
    "(SELECT COUNT(*) FROM account_recovery_codes r WHERE r.account_id = a.id)"
)


def _account(row: Sequence[object]) -> Account:
    aid, name, created, two_step, codes = row
    return Account(int(str(aid)), str(name), int(str(created)), bool(two_step), int(str(codes)))


def now_ms() -> int:
    return Instant.now().timestamp(unit="millisecond")


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


def normalise_code(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


def _new_code() -> str:
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(_CODE_LENGTH))


def format_code(code: str) -> str:
    return "-".join(code[i : i + 4] for i in range(0, len(code), 4))


def check_password(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise AccountError("password_short", f"Use at least {MIN_PASSWORD} characters.")
    if len(password) > MAX_PASSWORD:
        raise AccountError("password_long", f"Use at most {MAX_PASSWORD} characters.")


def check_name(name: str) -> str:
    name = name.strip()
    if not name or len(name) > MAX_NAME or not name.isprintable():
        raise AccountError("name_invalid", f"Use 1 to {MAX_NAME} printable characters.")
    return name


class SignInLimiter:
    """After a few failures, each attempt must wait twice as long as the last (ADR-023)."""

    def __init__(self, now_ms: Callable[[], int] = now_ms) -> None:
        self._now = now_ms
        self._failures: dict[str, tuple[int, int]] = {}  # key -> (failures, next allowed ms)

    def wait_s(self, *keys: str) -> int:
        now = self._now()
        waits = [self._failures.get(k, (0, 0))[1] - now for k in keys]
        return max(0, -(-max(waits, default=0) // 1000))

    def failed(self, *keys: str) -> None:
        now = self._now()
        for key in keys:
            count = self._failures.get(key, (0, 0))[0] + 1
            wait_s = 0 if count < FREE_FAILURES else min(MAX_WAIT_S, 2 ** (count - FREE_FAILURES))
            self._failures[key] = (count, now + wait_s * 1000)
        if len(self._failures) > 10_000:  # forget the oldest rather than grow without end
            for key in list(self._failures)[:5_000]:
                del self._failures[key]

    def succeeded(self, *keys: str) -> None:
        for key in keys:
            self._failures.pop(key, None)


class Accounts:
    """Admin accounts and their sessions, in the database."""

    def __init__(
        self,
        db: Database,
        data_dir: Path,
        vault: Secrets,
        now_ms: Callable[[], int] = now_ms,
        hasher: PasswordHasher | None = None,
    ) -> None:
        self._db = db
        self._vault = vault
        #: Authenticators not confirmed yet, by account: the secret and when it was made.
        self._enrolling: dict[int, tuple[bytes, int]] = {}
        self._code_file = data_dir / SETUP_CODE_FILE
        self._now = now_ms
        self._hasher = hasher or PasswordHasher()
        self.limiter = SignInLimiter(now_ms)
        self._dummy_hash: str | None = None

    # The first account.

    async def any(self) -> bool:
        return bool(await self._db.query("SELECT 1 FROM accounts LIMIT 1"))

    async def prepare_setup(self) -> Path | None:
        """With no account yet, write a new setup code and return its file; else tidy up."""
        if await self.any():
            await self._db.execute("DELETE FROM setup_code")
            self._code_file.unlink(missing_ok=True)
            return None
        code = _new_code()
        await self._db.execute(
            "INSERT INTO setup_code (id, code_hash, created_ms) VALUES (1, ?, ?) "
            "ON CONFLICT (id) DO UPDATE SET "
            "code_hash = excluded.code_hash, created_ms = excluded.created_ms",
            (_digest(code), self._now()),
        )
        self._code_file.unlink(missing_ok=True)
        fd = os.open(self._code_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(format_code(code) + "\n")
        return self._code_file

    async def create_first(self, code: str, name: str, password: str, client: str) -> Account:
        keys = (f"addr:{client}", "setup")
        if wait := self.limiter.wait_s(*keys):
            raise AccountError("rate_limited", f"Too many attempts; try again in {wait} s.")
        name = check_name(name)
        check_password(password)
        self.limiter.failed(*keys)  # until it succeeds: see `sign_in`
        rows = await self._db.query("SELECT code_hash FROM setup_code WHERE id = 1")
        stored = rows[0][0] if rows else None
        if not isinstance(stored, bytes) or not hmac.compare_digest(
            stored, _digest(normalise_code(code))
        ):
            raise AccountError("setup_code_wrong", "That setup code is not right.")
        password_hash = await asyncio.to_thread(self._hasher.hash, password)
        now = self._now()

        def work(conn: sqlite3.Connection) -> int:
            if conn.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():
                raise AccountError("setup_done", "An account exists already; sign in instead.")
            cur = conn.execute(
                "INSERT INTO accounts (name, password_hash, created_ms, password_changed_ms) "
                "VALUES (?, ?, ?, ?)",
                (name, password_hash, now, now),
            )
            conn.execute("DELETE FROM setup_code")
            write_audit(conn, now, name, "account.create_first", {})
            return int(cur.lastrowid or 0)

        account_id = await self._db.transaction(work)
        self.limiter.succeeded(*keys)
        self._code_file.unlink(missing_ok=True)
        log.info("the first admin account was created; the setup code no longer works")
        return Account(account_id, name, now)

    # Accounts.

    async def list(self) -> list[Account]:
        rows = await self._db.query(f"SELECT {_ACCOUNT} FROM accounts a ORDER BY a.name")
        return [_account(r) for r in rows]

    async def get(self, account_id: int) -> Account | None:
        rows = await self._db.query(
            f"SELECT {_ACCOUNT} FROM accounts a WHERE a.id = ?", (account_id,)
        )
        return _account(rows[0]) if rows else None

    async def create(self, name: str, password: str, actor: str) -> Account:
        name = check_name(name)
        check_password(password)
        password_hash = await asyncio.to_thread(self._hasher.hash, password)
        now = self._now()

        def work(conn: sqlite3.Connection) -> int:
            try:
                cur = conn.execute(
                    "INSERT INTO accounts (name, password_hash, created_ms, password_changed_ms) "
                    "VALUES (?, ?, ?, ?)",
                    (name, password_hash, now, now),
                )
            except sqlite3.IntegrityError as err:
                raise AccountError("name_taken", "An account with that name exists.") from err
            write_audit(conn, now, actor, "account.create", {"name": name})
            return int(cur.lastrowid or 0)

        return Account(await self._db.transaction(work), name, now)

    async def delete(self, account_id: int, actor: str) -> None:
        now = self._now()

        def work(conn: sqlite3.Connection) -> None:
            row = conn.execute("SELECT name FROM accounts WHERE id = ?", (account_id,)).fetchone()
            if row is None:
                raise AccountError("not_found", "No such account.")
            if conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] <= 1:
                raise AccountError("last_account", "The last account cannot be deleted.")
            conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
            write_audit(conn, now, actor, "account.delete", {"name": str(row[0])})

        await self._db.transaction(work)

    async def change_password(self, account_id: int, current: str, new: str, actor: str) -> None:
        """Change a password; every session of that account ends."""
        check_password(new)
        await self._check_own(account_id, current, "The current password is not right.")
        new_hash = await asyncio.to_thread(self._hasher.hash, new)
        now = self._now()

        def work(conn: sqlite3.Connection) -> None:
            conn.execute(
                "UPDATE accounts SET password_hash = ?, password_changed_ms = ? WHERE id = ?",
                (new_hash, now, account_id),
            )
            conn.execute("DELETE FROM sessions WHERE account_id = ?", (account_id,))
            write_audit(conn, now, actor, "account.password", {})

        await self._db.transaction(work)

    async def confirm(self, account_id: int, password: str) -> None:
        """Check an administrator's own password again, before a step that needs it."""
        await self._check_own(account_id, password, "The password is not right.")

    async def _check_own(self, account_id: int, password: str, wrong: str) -> None:
        """Check a signed-in administrator's password; guesses are slowed as at sign-in."""
        key = f"own:{account_id}"
        if wait := self.limiter.wait_s(key):
            raise AccountError("rate_limited", f"Too many attempts; try again in {wait} s.")
        self.limiter.failed(key)
        rows = await self._db.query(
            "SELECT password_hash FROM accounts WHERE id = ?", (account_id,)
        )
        if not rows or not await self._verify(str(rows[0][0]), password):
            raise AccountError("password_wrong", wrong)
        self.limiter.succeeded(key)

    # Two-step sign-in (ADR-027).

    async def new_authenticator(self, account_id: int, password: str) -> NewAuthenticator:
        """Start adding an authenticator app; `confirm_authenticator` finishes it."""
        await self.confirm(account_id, password)
        account = await self.get(account_id)
        if account is None:
            raise AccountError("not_found", "No such account.")
        if account.two_step:
            raise AccountError("two_step_on", "Two-step sign-in is already on.")
        self._vault.data_key()  # locked secrets are said now, not after the app is set up
        secret = totp.new_secret()
        self._enrolling[account_id] = (secret, self._now())
        return NewAuthenticator(totp.secret_text(secret), totp.uri(secret, account.name))

    async def confirm_authenticator(
        self, account_id: int, code: str, session_id: str, actor: str
    ) -> list[str]:
        """Turn two-step sign-in on, once a code shows that the app works. The account's other
        sessions end, since they were started without it. Returns the recovery codes."""
        now = self._now()
        secret, made_ms = self._enrolling.get(account_id, (b"", 0))
        if not secret or now - made_ms > ENROL_MS:
            self._enrolling.pop(account_id, None)
            raise AccountError("no_authenticator", "Start adding the authenticator app again.")
        step = totp.matching_step(secret, normalise_code(code), now)
        if step is None:
            raise AccountError(
                "code_wrong", "That code is not right. Check that both clocks are right."
            )
        sealed = self._vault.seal(secret, _two_step_aad(account_id))
        codes = [_new_code() for _ in range(RECOVERY_CODES)]

        def work(conn: sqlite3.Connection) -> None:
            try:
                conn.execute(
                    "INSERT INTO account_two_step (account_id, secret, last_step, created_ms) "
                    "VALUES (?, ?, ?, ?)",
                    (account_id, sealed, step, now),
                )
            except sqlite3.IntegrityError as err:
                raise AccountError("two_step_on", "Two-step sign-in is already on.") from err
            _store_recovery_codes(conn, account_id, codes)
            conn.execute(
                "DELETE FROM sessions WHERE account_id = ? AND id_hash != ?",
                (account_id, _digest(session_id)),
            )
            write_audit(conn, now, actor, "account.two_step_on", {})

        await self._db.transaction(work)
        self._enrolling.pop(account_id, None)
        return [format_code(c) for c in codes]

    async def new_recovery_codes(self, account_id: int, password: str, actor: str) -> list[str]:
        """Replace an account's recovery codes; the old ones stop working."""
        await self.confirm(account_id, password)
        codes = [_new_code() for _ in range(RECOVERY_CODES)]
        now = self._now()

        def work(conn: sqlite3.Connection) -> None:
            if not _two_step_on(conn, account_id):
                raise AccountError("two_step_off", "Two-step sign-in is not on.")
            _store_recovery_codes(conn, account_id, codes)
            write_audit(conn, now, actor, "account.recovery_codes", {})

        await self._db.transaction(work)
        return [format_code(c) for c in codes]

    async def two_step_off(self, account_id: int, by: Account, password: str) -> None:
        """Turn two-step sign-in off, for the administrator's own account or for another who has
        lost their phone; `password` is that of the administrator who asks."""
        await self.confirm(by.id, password)
        now = self._now()

        def work(conn: sqlite3.Connection) -> None:
            row = conn.execute("SELECT name FROM accounts WHERE id = ?", (account_id,)).fetchone()
            if row is None:
                raise AccountError("not_found", "No such account.")
            if not _two_step_on(conn, account_id):
                raise AccountError("two_step_off", "Two-step sign-in is not on.")
            conn.execute("DELETE FROM account_two_step WHERE account_id = ?", (account_id,))
            conn.execute("DELETE FROM account_recovery_codes WHERE account_id = ?", (account_id,))
            write_audit(conn, now, by.name, "account.two_step_off", {"name": str(row[0])})

        await self._db.transaction(work)

    async def _second_step(self, account: Account, code: str | None) -> Account:
        """Check the code that follows a right password, and use it up; returns the account as it
        then is."""
        if not account.two_step:
            return account
        given = normalise_code(code or "")
        if not given:
            raise AccountError("code_needed", "Enter the code from your authenticator app.")
        if len(given) == totp.DIGITS:
            if await self._use_totp(account.id, given):
                return account
        elif await self._use_recovery_code(account, given):
            return replace(account, recovery_codes=account.recovery_codes - 1)
        now = self._now()
        await self._db.transaction(
            # Named, unlike a wrong password: whoever it was knows this account's password.
            lambda conn: write_audit(
                conn, now, "anonymous", "session.wrong_code", {"name": account.name}
            )
        )
        raise AccountError("code_wrong", "That code is not right, or has been used already.")

    async def _use_totp(self, account_id: int, code: str) -> bool:
        rows = await self._db.query(
            "SELECT secret, last_step FROM account_two_step WHERE account_id = ?", (account_id,)
        )
        if not rows or not isinstance(rows[0][0], bytes):
            return False
        try:
            secret = self._vault.open(rows[0][0], _two_step_aad(account_id))
        except SecretsLocked as err:
            raise AccountError(
                "code_locked",
                "Codes cannot be checked while Seneschal's secrets are locked. "
                "Use a recovery code instead.",
            ) from err
        step = totp.matching_step(secret, code, self._now(), after=int(str(rows[0][1])))
        if step is None:
            return False

        def work(conn: sqlite3.Connection) -> bool:
            cur = conn.execute(
                "UPDATE account_two_step SET last_step = ? WHERE account_id = ? AND last_step < ?",
                (step, account_id, step),
            )
            return cur.rowcount == 1  # not if the same code, sent twice at once, got here first

        return await self._db.transaction(work)

    async def _use_recovery_code(self, account: Account, code: str) -> bool:
        now = self._now()

        def work(conn: sqlite3.Connection) -> bool:
            cur = conn.execute(
                "DELETE FROM account_recovery_codes WHERE account_id = ? AND code_hash = ?",
                (account.id, _digest(code)),
            )
            if cur.rowcount == 1:
                write_audit(conn, now, account.name, "account.recovery_code_used", {})
            return cur.rowcount == 1

        return await self._db.transaction(work)

    # Signing in.

    async def sign_in(
        self, name: str, password: str, client: str, code: str | None = None
    ) -> tuple[str, Session]:
        """Check a name and password, and a code if the account needs one; return a new session
        ID and the session."""
        keys = (f"addr:{client}", f"name:{name.strip().casefold()}")
        if wait := self.limiter.wait_s(*keys):
            raise AccountError("rate_limited", f"Too many attempts; try again in {wait} s.")
        # Counted as failed until it succeeds: attempts sent together, before the first is
        # checked, are slowed like those sent one after another.
        self.limiter.failed(*keys)
        rows = await self._db.query(
            f"SELECT a.password_hash, {_ACCOUNT} FROM accounts a WHERE a.name = ?",
            (name.strip(),),
        )
        if rows:
            ok = await self._verify(str(rows[0][0]), password)
        else:
            await self._verify(await self._dummy(), password)  # the same work either way
            ok = False
        now = self._now()
        if not ok:
            await self._db.transaction(
                lambda conn: write_audit(conn, now, "anonymous", "session.failed", {})
            )
            raise AccountError("sign_in_failed", "That name and password do not match.")
        account = _account(rows[0][1:])
        # Still counted as failed if no code was sent, or whoever knows the password could sign in
        # halfway to clear the count between guesses at the code.
        account = await self._second_step(account, code)
        self.limiter.succeeded(*keys)
        if self._hasher.check_needs_rehash(str(rows[0][0])):
            new_hash = await asyncio.to_thread(self._hasher.hash, password)
            await self._db.execute(
                "UPDATE accounts SET password_hash = ? WHERE id = ?", (new_hash, account.id)
            )
        return await self.start_session(account, {})

    async def start_session(self, account: Account, detail: dict[str, str]) -> tuple[str, Session]:
        """A new session for someone who has shown who they are; `detail` is for the audit log."""
        now = self._now()
        session_id = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)

        def work(conn: sqlite3.Connection) -> None:
            conn.execute(
                "INSERT INTO sessions (id_hash, account_id, csrf, created_ms, last_used_ms) "
                "VALUES (?, ?, ?, ?, ?)",
                (_digest(session_id), account.id, csrf, now, now),
            )
            write_audit(conn, now, account.name, "session.start", detail)

        await self._db.transaction(work)
        return session_id, Session(account, csrf, now)

    async def session(self, session_id: str) -> Session | None:
        """The live session with this ID, or None; an expired one is removed."""
        rows = await self._db.query(
            f"SELECT s.csrf, s.created_ms, s.last_used_ms, {_ACCOUNT} "
            "FROM sessions s JOIN accounts a ON a.id = s.account_id WHERE s.id_hash = ?",
            (_digest(session_id),),
        )
        if not rows:
            return None
        csrf, created, last_used = rows[0][:3]
        created_ms, last_ms = int(str(created)), int(str(last_used))
        now = self._now()
        if now - last_ms > IDLE_MS or now - created_ms > LIFETIME_MS:
            await self._db.execute("DELETE FROM sessions WHERE id_hash = ?", (_digest(session_id),))
            return None
        if now - last_ms > _TOUCH_MS:
            await self._db.execute(
                "UPDATE sessions SET last_used_ms = ? WHERE id_hash = ?",
                (now, _digest(session_id)),
            )
        return Session(_account(rows[0][3:]), str(csrf), created_ms)

    async def sign_out(self, session_id: str, actor: str) -> None:
        now = self._now()

        def work(conn: sqlite3.Connection) -> None:
            conn.execute("DELETE FROM sessions WHERE id_hash = ?", (_digest(session_id),))
            write_audit(conn, now, actor, "session.end", {})

        await self._db.transaction(work)

    async def prune(self) -> int:
        """Remove expired sessions; returns how many."""
        now = self._now()

        def work(conn: sqlite3.Connection) -> int:
            cur = conn.execute(
                "DELETE FROM sessions WHERE last_used_ms < ? OR created_ms < ?",
                (now - IDLE_MS, now - LIFETIME_MS),
            )
            return cur.rowcount

        return await self._db.transaction(work)

    async def _verify(self, password_hash: str, password: str) -> bool:
        def check() -> bool:
            try:
                return self._hasher.verify(password_hash, password)
            except (VerificationError, InvalidHashError):
                return False

        return await asyncio.to_thread(check)

    async def _dummy(self) -> str:
        if self._dummy_hash is None:
            self._dummy_hash = await asyncio.to_thread(self._hasher.hash, secrets.token_urlsafe(16))
        return self._dummy_hash


def _two_step_aad(account_id: int) -> bytes:
    return b"two-step:" + str(account_id).encode("ascii")


def _two_step_on(conn: sqlite3.Connection, account_id: int) -> bool:
    found = conn.execute("SELECT 1 FROM account_two_step WHERE account_id = ?", (account_id,))
    return found.fetchone() is not None


def _store_recovery_codes(conn: sqlite3.Connection, account_id: int, codes: Sequence[str]) -> None:
    conn.execute("DELETE FROM account_recovery_codes WHERE account_id = ?", (account_id,))
    conn.executemany(
        "INSERT INTO account_recovery_codes (account_id, code_hash) VALUES (?, ?)",
        [(account_id, _digest(code)) for code in codes],
    )


def write_audit(
    conn: sqlite3.Connection, at_ms: int, actor: str, action: str, detail: dict[str, str]
) -> None:
    conn.execute(
        "INSERT INTO audit (at_ms, actor, action, detail) VALUES (?, ?, ?, ?)",
        (at_ms, actor, action, json.dumps(detail)),
    )
