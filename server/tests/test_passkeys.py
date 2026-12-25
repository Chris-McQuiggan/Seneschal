"""Passkeys for administrators (ADR-027)."""

from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from argon2 import PasswordHasher

from seneschal.core.accounts import SETUP_CODE_FILE, Account, AccountError, Accounts
from seneschal.core.passkeys import CEREMONY_MS, MAX_PASSKEYS, MAX_WAITING, Passkeys, Site
from seneschal.core.schema import MIGRATIONS
from seneschal.core.storage import Database
from seneschal.core.vault import Secrets
from tests.fakes.passkey_device import PasskeyDevice

PASSWORD = "correct horse battery"
CLIENT = "192.0.2.1"
SITE = Site("https://panel.example", "panel.example")
OTHER = Site("https://other.example", "other.example")


class Setup:
    def __init__(self, db: Database, tmp_path: Path) -> None:
        self.ms = 1_800_000_000_000
        self.db = db
        hasher = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
        self.accounts = Accounts(db, tmp_path, Secrets(db), lambda: self.ms, hasher)
        self.passkeys = Passkeys(db, self.accounts, lambda: self.ms)
        self.admin = Account(0, "", 0)

    async def add(self, device: PasskeyDevice, name: str = "Phone") -> None:
        options = await self.passkeys.begin_adding(self.admin, PASSWORD, SITE)
        await self.passkeys.add(self.admin, name, device.make(options), SITE)

    async def sign_in(self, device: PasskeyDevice, site: Site = SITE) -> Account:
        answer = device.sign(self.passkeys.begin_sign_in(site))
        session_id, session = await self.passkeys.sign_in(answer, site, CLIENT)
        assert await self.accounts.session(session_id) is not None
        return session.account

    async def audit(self) -> list[tuple[str, str]]:
        rows = await self.db.query("SELECT action, detail FROM audit ORDER BY id")
        return [(str(a), str(d)) for a, d in rows]


@pytest.fixture
async def setup(tmp_path: Path) -> AsyncIterator[Setup]:
    db = Database(tmp_path / "seneschal.db", MIGRATIONS)
    await db.open()
    s = Setup(db, tmp_path)
    await s.accounts.prepare_setup()
    code = (tmp_path / SETUP_CODE_FILE).read_text()
    s.admin = await s.accounts.create_first(code, "admin", PASSWORD, CLIENT)
    yield s
    await db.close()


@pytest.mark.parametrize(
    ("scheme", "netloc", "expected"),
    [
        ("https", "panel.example", SITE),
        ("https", "Panel.example:8443", Site("https://panel.example:8443", "panel.example")),
        ("http", "panel.example", None),
        ("https", "192.0.2.1:8765", None),
        ("https", "[2001:db8::1]:8765", None),
        ("https", "[broken", None),
        ("https", "", None),
    ],
)
def test_where_passkeys_can_be_used(scheme: str, netloc: str, expected: Site | None) -> None:
    assert Site.at(scheme, netloc) == expected


async def test_adding_signing_in_and_removing(setup: Setup) -> None:
    device = PasskeyDevice(SITE.origin)
    assert not await setup.passkeys.usable(SITE)
    await setup.add(device, " Phone ")
    assert await setup.passkeys.usable(SITE)
    assert not await setup.passkeys.usable(OTHER)
    assert not await setup.passkeys.usable(None)

    setup.ms += 1000
    assert (await setup.sign_in(device)).name == "admin"
    [passkey] = await setup.passkeys.list(setup.admin.id)
    assert (passkey.name, passkey.host) == ("Phone", "panel.example")
    assert passkey.last_used_ms == setup.ms

    with pytest.raises(AccountError) as wrong:
        await setup.passkeys.remove(setup.admin, passkey.id, "not the password")
    assert wrong.value.code == "password_wrong"
    await setup.passkeys.remove(setup.admin, passkey.id, PASSWORD)
    with pytest.raises(AccountError) as gone:
        await setup.passkeys.remove(setup.admin, passkey.id, PASSWORD)
    assert gone.value.code == "not_found"
    with pytest.raises(AccountError) as unknown:
        await setup.sign_in(device)
    assert unknown.value.code == "passkey_unknown"
    assert (await setup.audit())[1:] == [
        ("account.passkey_add", '{"name": "Phone", "host": "panel.example"}'),
        ("session.start", '{"with": "passkey"}'),
        ("account.passkey_remove", '{"name": "Phone", "host": "panel.example"}'),
        ("session.failed", '{"with": "passkey"}'),
    ]


async def test_adding_needs_the_password_a_name_and_a_host_name(setup: Setup) -> None:
    with pytest.raises(AccountError) as wrong:
        await setup.passkeys.begin_adding(setup.admin, "not the password", SITE)
    assert wrong.value.code == "password_wrong"
    with pytest.raises(AccountError) as address:
        await setup.passkeys.begin_adding(setup.admin, PASSWORD, None)
    assert address.value.code == "passkeys_unavailable"
    with pytest.raises(AccountError) as name:
        await setup.add(PasskeyDevice(SITE.origin), "  ")
    assert name.value.code == "name_invalid"


async def test_one_device_once_and_no_more_than_the_limit(setup: Setup) -> None:
    device = PasskeyDevice(SITE.origin)
    await setup.add(device)
    options = await setup.passkeys.begin_adding(setup.admin, PASSWORD, SITE)
    assert options["excludeCredentials"][0]["id"] == device.make(options)["id"]
    with pytest.raises(AccountError) as twice:
        await setup.passkeys.add(setup.admin, "Again", device.make(options), SITE)
    assert twice.value.code == "exists"
    for _ in range(MAX_PASSKEYS - 1):
        await setup.add(PasskeyDevice(SITE.origin))
    with pytest.raises(AccountError) as full:
        await setup.add(PasskeyDevice(SITE.origin))
    assert full.value.code == "enough_passkeys"


@pytest.mark.parametrize("change", ["origin", "verified", "key"])
async def test_an_answer_that_is_not_right_is_refused(setup: Setup, change: str) -> None:
    device = PasskeyDevice(SITE.origin)
    await setup.add(device)
    if change == "origin":
        device.origin = "https://panel.example.evil.example"
    elif change == "verified":
        device.verified = False  # present, but no fingerprint, face or PIN
    else:
        other = PasskeyDevice(SITE.origin)
        other.credential_id = device.credential_id
        device = other
    with pytest.raises(AccountError) as refused:
        await setup.sign_in(device)
    assert refused.value.code == "passkey_wrong"
    if change != "key":
        device.credential_id = b"another"
        with pytest.raises(AccountError) as not_added:
            await setup.add(device)
        assert not_added.value.code == "passkey_wrong"


@pytest.mark.parametrize("answer", [{}, {"id": 1}, {"rawId": "AA", "response": "x"}])
async def test_nonsense_is_refused(setup: Setup, answer: dict[str, Any]) -> None:
    with pytest.raises(AccountError) as sign_in:
        await setup.passkeys.sign_in(answer, SITE, CLIENT)
    assert sign_in.value.code == "passkey_wrong"
    with pytest.raises(AccountError) as add:
        await setup.passkeys.add(setup.admin, "Phone", answer, SITE)
    assert add.value.code == "passkey_wrong"


async def test_each_challenge_counts_once_for_its_purpose_and_for_a_while(setup: Setup) -> None:
    device = PasskeyDevice(SITE.origin)
    await setup.add(device)

    async def refused(answer: dict[str, Any], site: Site = SITE) -> None:
        with pytest.raises(AccountError) as expired:
            await setup.passkeys.sign_in(answer, site, CLIENT)
        assert expired.value.code == "passkey_expired"

    answer = device.sign(setup.passkeys.begin_sign_in(SITE))
    await setup.passkeys.sign_in(answer, SITE, CLIENT)
    await refused(answer)
    await refused(device.sign(setup.passkeys.begin_sign_in(SITE)), OTHER)
    adding = await setup.passkeys.begin_adding(setup.admin, PASSWORD, SITE)
    await refused(device.sign(adding | {"rpId": SITE.host}))
    late = device.sign(setup.passkeys.begin_sign_in(SITE))
    setup.ms += CEREMONY_MS + 1
    await refused(late)

    adding = await setup.passkeys.begin_adding(setup.admin, PASSWORD, SITE)
    someone_else = replace(setup.admin, id=99)
    with pytest.raises(AccountError) as theirs:
        await setup.passkeys.add(
            someone_else, "Phone", PasskeyDevice(SITE.origin).make(adding), SITE
        )
    assert theirs.value.code == "passkey_expired"


async def test_asking_without_end_forgets_the_oldest(setup: Setup) -> None:
    device = PasskeyDevice(SITE.origin)
    await setup.add(device)
    first = device.sign(setup.passkeys.begin_sign_in(SITE))
    for _ in range(MAX_WAITING - 1):
        setup.passkeys.begin_sign_in(SITE)
    last = setup.passkeys.begin_sign_in(SITE)
    with pytest.raises(AccountError) as forgotten:
        await setup.passkeys.sign_in(first, SITE, CLIENT)
    assert forgotten.value.code == "passkey_expired"
    await setup.passkeys.sign_in(device.sign(last), SITE, CLIENT)


async def test_guessing_passwords_does_not_keep_a_passkey_out(setup: Setup) -> None:
    device = PasskeyDevice(SITE.origin)
    await setup.add(device)
    for _ in range(5):
        with pytest.raises(AccountError):
            await setup.accounts.sign_in("admin", "a wrong password", CLIENT)
    await setup.sign_in(device)
    with pytest.raises(AccountError) as slowed:
        await setup.accounts.sign_in("admin", PASSWORD, CLIENT)
    assert slowed.value.code == "rate_limited"
    for _ in range(5):
        with pytest.raises(AccountError):
            await setup.passkeys.sign_in({}, SITE, CLIENT)
    with pytest.raises(AccountError) as flooded:
        await setup.sign_in(device)
    assert flooded.value.code == "rate_limited"


async def test_deleting_an_account_deletes_its_passkeys(setup: Setup) -> None:
    device = PasskeyDevice(SITE.origin)
    await setup.add(device)
    await setup.accounts.create("robin", PASSWORD, "admin")
    await setup.accounts.delete(setup.admin.id, "robin")
    assert not await setup.passkeys.usable(SITE)
