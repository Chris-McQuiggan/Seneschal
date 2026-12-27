"""Admin accounts, the setup code, sign-in limits and sessions (ADR-023)."""

import asyncio
import base64
import stat
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from argon2 import PasswordHasher

from seneschal.core import totp
from seneschal.core.accounts import (
    ENROL_MS,
    IDLE_MS,
    LIFETIME_MS,
    MAX_WAIT_S,
    RECOVERY_CODES,
    SETUP_CODE_FILE,
    Account,
    AccountError,
    Accounts,
    SignInLimiter,
    format_code,
    normalise_code,
)
from seneschal.core.schema import MIGRATIONS
from seneschal.core.storage import Database
from seneschal.core.vault import Secrets

PASSWORD = "correct horse battery"


class Clock:
    def __init__(self) -> None:
        self.ms = 1_800_000_000_000

    def __call__(self) -> int:
        return self.ms

    def advance(self, seconds: float) -> None:
        self.ms += int(seconds * 1000)


FAST = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)


@pytest.fixture
async def setup(tmp_path: Path) -> AsyncIterator[tuple[Accounts, Clock, Database]]:
    db = Database(tmp_path / "seneschal.db", MIGRATIONS)
    await db.open()
    clock = Clock()
    vault = Secrets(db)
    await vault.unlock(tmp_path / "keys" / "test.key")
    yield Accounts(db, tmp_path, vault, now_ms=clock, hasher=FAST), clock, db
    await db.close()


def code_of(tmp_path: Path) -> str:
    return (tmp_path / SETUP_CODE_FILE).read_text().strip()


async def test_setup_code_creates_the_first_account_once(
    setup: tuple[Accounts, Clock, Database], tmp_path: Path
) -> None:
    accounts, _clock, db = setup
    path = await accounts.prepare_setup()
    assert path is not None
    assert path == tmp_path / SETUP_CODE_FILE
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    code = code_of(tmp_path)
    assert len(normalise_code(code)) == 16
    assert code.count("-") == 3
    first = code
    await accounts.prepare_setup()  # each start replaces the code
    code = code_of(tmp_path)
    assert code != first

    with pytest.raises(AccountError) as wrong:
        await accounts.create_first(first, "admin", PASSWORD, "192.0.2.1")
    assert wrong.value.code == "setup_code_wrong"
    with pytest.raises(AccountError) as short:
        await accounts.create_first(code, "admin", "short", "192.0.2.1")
    assert short.value.code == "password_short"

    account = await accounts.create_first(code.lower(), " admin ", PASSWORD, "192.0.2.1")
    assert account.name == "admin"
    assert not path.exists()
    assert await db.query("SELECT * FROM setup_code") == []
    with pytest.raises(AccountError) as again:
        await accounts.create_first(code, "other", PASSWORD, "192.0.2.1")
    assert again.value.code == "setup_code_wrong"
    assert await accounts.prepare_setup() is None
    rows = await db.query("SELECT actor, action FROM audit")
    assert ("admin", "account.create_first") in rows
    assert all(PASSWORD not in str(r) for r in await db.query("SELECT * FROM audit"))
    stored = await db.query("SELECT password_hash FROM accounts")
    assert str(stored[0][0]).startswith("$argon2id$")


async def test_guessing_the_setup_code_is_slowed(
    setup: tuple[Accounts, Clock, Database],
) -> None:
    accounts, clock, _db = setup
    await accounts.prepare_setup()
    for _ in range(5):
        with pytest.raises(AccountError, match="not right"):
            await accounts.create_first("AAAA-AAAA-AAAA-AAAA", "a", PASSWORD, "192.0.2.9")
    with pytest.raises(AccountError) as limited:
        await accounts.create_first("AAAA-AAAA-AAAA-AAAA", "a", PASSWORD, "192.0.2.9")
    assert limited.value.code == "rate_limited"
    clock.advance(2)
    with pytest.raises(AccountError, match="not right"):
        await accounts.create_first("AAAA-AAAA-AAAA-AAAA", "a", PASSWORD, "192.0.2.9")


async def first(accounts: Accounts, tmp_path: Path) -> None:
    await accounts.prepare_setup()
    await accounts.create_first(code_of(tmp_path), "admin", PASSWORD, "192.0.2.1")


async def test_sign_in_sessions_and_expiry(
    setup: tuple[Accounts, Clock, Database], tmp_path: Path
) -> None:
    accounts, clock, db = setup
    await first(accounts, tmp_path)
    with pytest.raises(AccountError) as bad:
        await accounts.sign_in("admin", "wrong password!", "192.0.2.1")
    assert bad.value.code == "sign_in_failed"
    with pytest.raises(AccountError):
        await accounts.sign_in("nobody", PASSWORD, "192.0.2.1")
    session_id, session = await accounts.sign_in("ADMIN", PASSWORD, "192.0.2.1")
    assert session.account.name == "admin"
    assert session.csrf
    raw = await db.query("SELECT id_hash FROM sessions")
    assert session_id.encode() not in bytes(raw[0][0])  # type: ignore[arg-type]
    found = await accounts.session(session_id)
    assert found is not None
    assert found.csrf == session.csrf
    assert await accounts.session("not-a-session") is None

    clock.advance(IDLE_MS / 1000 - 10)
    assert await accounts.session(session_id) is not None  # use keeps it alive
    clock.advance(IDLE_MS / 1000 - 10)
    assert await accounts.session(session_id) is not None
    clock.advance(IDLE_MS / 1000 + 1)
    assert await accounts.session(session_id) is None  # unused too long

    session_id, _ = await accounts.sign_in("admin", PASSWORD, "192.0.2.1")
    for _ in range(int(LIFETIME_MS / IDLE_MS) + 1):
        clock.advance(IDLE_MS / 1000 - 60)
        await accounts.session(session_id)
    assert await accounts.session(session_id) is None  # older than its lifetime

    session_id, _ = await accounts.sign_in("admin", PASSWORD, "192.0.2.1")
    await accounts.sign_out(session_id, "admin")
    assert await accounts.session(session_id) is None
    await accounts.sign_in("admin", PASSWORD, "192.0.2.1")
    clock.advance(LIFETIME_MS / 1000 + 1)
    assert await accounts.prune() == 1


async def test_password_change_ends_sessions(
    setup: tuple[Accounts, Clock, Database], tmp_path: Path
) -> None:
    accounts, _clock, _db = setup
    await first(accounts, tmp_path)
    session_id, session = await accounts.sign_in("admin", PASSWORD, "192.0.2.1")
    with pytest.raises(AccountError) as wrong:
        await accounts.change_password(session.account.id, "nope", "a new long password", "a")
    assert wrong.value.code == "password_wrong"
    await accounts.change_password(session.account.id, PASSWORD, "a new long password", "a")
    assert await accounts.session(session_id) is None
    await accounts.sign_in("admin", "a new long password", "192.0.2.1")


async def test_more_accounts_and_the_last_one(
    setup: tuple[Accounts, Clock, Database], tmp_path: Path
) -> None:
    accounts, _clock, _db = setup
    await first(accounts, tmp_path)
    other = await accounts.create("Robin", PASSWORD, actor="admin")
    with pytest.raises(AccountError) as taken:
        await accounts.create("robin", PASSWORD, actor="admin")
    assert taken.value.code == "name_taken"
    with pytest.raises(AccountError) as bad_name:
        await accounts.create("  ", PASSWORD, actor="admin")
    assert bad_name.value.code == "name_invalid"
    with pytest.raises(AccountError) as long:
        await accounts.create("x", "y" * 2000, actor="admin")
    assert long.value.code == "password_long"
    assert [a.name for a in await accounts.list()] == ["admin", "Robin"]
    assert await accounts.get(other.id) == other
    assert await accounts.get(999) is None
    await accounts.delete(other.id, actor="admin")
    with pytest.raises(AccountError) as missing:
        await accounts.delete(other.id, actor="admin")
    assert missing.value.code == "not_found"
    [only] = await accounts.list()
    with pytest.raises(AccountError) as last:
        await accounts.delete(only.id, actor="admin")
    assert last.value.code == "last_account"


async def test_old_hashes_are_upgraded_at_sign_in(tmp_path: Path) -> None:
    db = Database(tmp_path / "seneschal.db", MIGRATIONS)
    await db.open()
    try:
        old = Accounts(db, tmp_path, Secrets(db), hasher=FAST)
        await first(old, tmp_path)
        stronger = PasswordHasher(time_cost=2, memory_cost=16, parallelism=1)
        new = Accounts(db, tmp_path, Secrets(db), hasher=stronger)
        await new.sign_in("admin", PASSWORD, "192.0.2.1")
        [(stored,)] = await db.query("SELECT password_hash FROM accounts")
        assert not stronger.check_needs_rehash(str(stored))
    finally:
        await db.close()


def test_limiter_doubles_up_to_a_ceiling() -> None:
    clock = Clock()
    limiter = SignInLimiter(clock)
    for _ in range(5):
        assert limiter.wait_s("k") == 0
        limiter.failed("k")
    assert limiter.wait_s("k") == 1
    for _ in range(30):
        limiter.failed("k")
    assert limiter.wait_s("k") == MAX_WAIT_S
    assert limiter.wait_s("other") == 0
    limiter.succeeded("k")
    assert limiter.wait_s("k") == 0
    for i in range(10_001):
        limiter.failed(f"key{i}")
    assert limiter.wait_s("key10000") == 0


def test_code_formatting() -> None:
    assert format_code("ABCDEFGHJKLMNPQR") == "ABCD-EFGH-JKLM-NPQR"
    assert normalise_code(" abcd-efgh jklm ") == "ABCDEFGHJKLM"


async def test_attempts_sent_together_are_slowed_too(
    setup: tuple[Accounts, Clock, Database], tmp_path: Path
) -> None:
    accounts, clock, _db = setup
    await first(accounts, tmp_path)

    async def guess() -> str:
        try:
            await accounts.sign_in("admin", "not the password", "192.0.2.9")
        except AccountError as err:
            return err.code
        return "in"

    codes = await asyncio.gather(*(guess() for _ in range(12)))
    assert sorted(codes) == ["rate_limited"] * 7 + ["sign_in_failed"] * 5
    clock.advance(60)
    await accounts.sign_in("admin", PASSWORD, "192.0.2.9")
    assert accounts.limiter.wait_s("addr:192.0.2.9", "name:admin") == 0


async def test_guessing_ones_own_password_is_slowed(
    setup: tuple[Accounts, Clock, Database], tmp_path: Path
) -> None:
    """Someone at a signed-in panel does not know the password."""
    accounts, clock, _db = setup
    await first(accounts, tmp_path)
    [admin] = await accounts.list()
    for _ in range(4):
        with pytest.raises(AccountError, match="not right"):
            await accounts.confirm(admin.id, "a guess at it")
    with pytest.raises(AccountError, match="not right"):
        await accounts.change_password(admin.id, "a guess at it", "a new long password", "admin")
    with pytest.raises(AccountError) as limited:
        await accounts.confirm(admin.id, PASSWORD)
    assert limited.value.code == "rate_limited"
    clock.advance(2)
    await accounts.confirm(admin.id, PASSWORD)
    await accounts.confirm(admin.id, PASSWORD)


# Two-step sign-in (ADR-027).

CLIENT = "192.0.2.1"


async def enrolled(accounts: Accounts, clock: Clock, tmp_path: Path) -> tuple[Account, bytes, str]:
    """An account with two-step sign-in on: the account, its secret and one recovery code."""
    await accounts.prepare_setup()
    account = await accounts.create_first(code_of(tmp_path), "admin", PASSWORD, CLIENT)
    session_id, _ = await accounts.sign_in("admin", PASSWORD, CLIENT)
    new = await accounts.new_authenticator(account.id, PASSWORD)
    secret = base64.b32decode(new.secret)
    code = totp.code_at(secret, clock.ms // totp.STEP_MS)
    codes = await accounts.confirm_authenticator(account.id, code, session_id, "admin")
    assert len(set(codes)) == RECOVERY_CODES
    clock.advance(60)
    return account, secret, codes[0]


async def refused(accounts: Accounts, code: str | None, client: str = CLIENT) -> str:
    with pytest.raises(AccountError) as err:
        await accounts.sign_in("admin", PASSWORD, client, code)
    return err.value.code


async def test_two_step_sign_in_needs_a_code_that_works_once(
    setup: tuple[Accounts, Clock, Database], tmp_path: Path
) -> None:
    accounts, clock, db = setup
    _, secret, _ = await enrolled(accounts, clock, tmp_path)
    code = totp.code_at(secret, clock.ms // totp.STEP_MS)
    assert await refused(accounts, None) == "code_needed"
    assert await refused(accounts, "000000" if code != "000000" else "111111") == "code_wrong"
    _, session = await accounts.sign_in("admin", PASSWORD, CLIENT, f" {code[:3]} {code[3:]} ")
    assert session.account.two_step
    assert session.account.recovery_codes == RECOVERY_CODES
    assert await refused(accounts, code) == "code_wrong"  # used already
    rows = await db.query("SELECT actor, detail FROM audit WHERE action = 'session.wrong_code'")
    assert rows == [("anonymous", '{"name": "admin"}')] * 2
    # The secret is not stored as it is.
    stored = (await db.query("SELECT secret FROM account_two_step"))[0][0]
    assert isinstance(stored, bytes)
    assert secret not in stored


async def test_the_same_code_sent_twice_at_once_signs_in_once(
    setup: tuple[Accounts, Clock, Database], tmp_path: Path
) -> None:
    accounts, clock, _ = setup
    _, secret, _ = await enrolled(accounts, clock, tmp_path)
    code = totp.code_at(secret, clock.ms // totp.STEP_MS)
    results = await asyncio.gather(
        *(accounts.sign_in("admin", PASSWORD, f"192.0.2.{n}", code) for n in range(3)),
        return_exceptions=True,
    )
    assert sum(not isinstance(r, BaseException) for r in results) == 1


async def test_a_right_password_does_not_give_more_guesses_at_the_code(
    setup: tuple[Accounts, Clock, Database], tmp_path: Path
) -> None:
    accounts, clock, _ = setup
    await enrolled(accounts, clock, tmp_path)
    seen = [await refused(accounts, None if n % 2 else "nonsense") for n in range(6)]
    assert seen[-1] == "rate_limited"


async def test_a_recovery_code_works_once_even_with_secrets_locked(
    setup: tuple[Accounts, Clock, Database], tmp_path: Path
) -> None:
    accounts, clock, db = setup
    account, secret, recovery = await enrolled(accounts, clock, tmp_path)
    locked = Accounts(db, tmp_path, Secrets(db), now_ms=clock, hasher=FAST)
    code = totp.code_at(secret, clock.ms // totp.STEP_MS)
    assert await refused(locked, code) == "code_locked"
    _, session = await locked.sign_in("admin", PASSWORD, CLIENT, recovery.lower())
    assert session.account.recovery_codes == RECOVERY_CODES - 1
    assert await refused(locked, recovery) == "code_wrong"
    # New ones replace the rest, and it can be turned off without the key.
    fresh = await locked.new_recovery_codes(account.id, PASSWORD, "admin")
    assert recovery not in fresh
    assert len(fresh) == RECOVERY_CODES
    await locked.two_step_off(account.id, account, PASSWORD)
    await locked.sign_in("admin", PASSWORD, CLIENT)
    assert not await db.query("SELECT 1 FROM account_recovery_codes")


async def test_an_authenticator_counts_only_once_confirmed(
    setup: tuple[Accounts, Clock, Database], tmp_path: Path
) -> None:
    accounts, clock, _ = setup
    await accounts.prepare_setup()
    account = await accounts.create_first(code_of(tmp_path), "admin", PASSWORD, CLIENT)
    this, _ = await accounts.sign_in("admin", PASSWORD, CLIENT)
    other, _ = await accounts.sign_in("admin", PASSWORD, CLIENT)

    async def confirm(code: str) -> None:
        await accounts.confirm_authenticator(account.id, code, this, "admin")

    with pytest.raises(AccountError, match="Start adding"):
        await confirm("123456")
    with pytest.raises(AccountError, match="password is not right"):
        await accounts.new_authenticator(account.id, "not the password")
    new = await accounts.new_authenticator(account.id, PASSWORD)
    secret = base64.b32decode(new.secret)
    with pytest.raises(AccountError, match="not right"):
        await confirm("nonsense")
    await accounts.sign_in("admin", PASSWORD, CLIENT)  # still off
    clock.advance(ENROL_MS / 1000 + 1)
    with pytest.raises(AccountError, match="Start adding"):
        await confirm(totp.code_at(secret, clock.ms // totp.STEP_MS))
    new = await accounts.new_authenticator(account.id, PASSWORD)
    secret = base64.b32decode(new.secret)
    await confirm(totp.code_at(secret, clock.ms // totp.STEP_MS))
    # Sessions started without a code end, except the one that turned it on.
    assert await accounts.session(other) is None
    assert await accounts.session(this) is not None
    with pytest.raises(AccountError, match="already on"):
        await accounts.new_authenticator(account.id, PASSWORD)


async def test_another_administrator_can_turn_it_off(
    setup: tuple[Accounts, Clock, Database], tmp_path: Path
) -> None:
    accounts, clock, db = setup
    account, _, _ = await enrolled(accounts, clock, tmp_path)
    robin = await accounts.create("Robin", PASSWORD, actor="admin")
    with pytest.raises(AccountError, match="password is not right"):
        await accounts.two_step_off(account.id, robin, "not the password")
    with pytest.raises(AccountError, match="is not on"):
        await accounts.two_step_off(robin.id, robin, PASSWORD)
    with pytest.raises(AccountError, match="No such account"):
        await accounts.two_step_off(99, robin, PASSWORD)
    with pytest.raises(AccountError, match="is not on"):
        await accounts.new_recovery_codes(robin.id, PASSWORD, "Robin")
    await accounts.two_step_off(account.id, robin, PASSWORD)
    await accounts.sign_in("admin", PASSWORD, CLIENT)
    rows = await db.query("SELECT actor, detail FROM audit WHERE action = 'account.two_step_off'")
    assert rows == [("Robin", '{"name": "admin"}')]
