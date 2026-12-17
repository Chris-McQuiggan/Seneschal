"""The data key, secrets and the TLS certificate (ADR-012, ADR-023)."""

import base64
import ssl
import stat
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidTag

from seneschal.core import tls
from seneschal.core.schema import MIGRATIONS
from seneschal.core.storage import Database
from seneschal.core.vault import (
    KeyUnavailable,
    Secrets,
    SecretsLocked,
    open_sealed,
    read_wrapping_key,
    seal,
)


@pytest.fixture
async def db(tmp_path: Path) -> AsyncIterator[Database]:
    database = Database(tmp_path / "data" / "seneschal.db", MIGRATIONS)
    await database.open()
    yield database
    await database.close()


async def test_first_unlock_makes_the_key_file_and_keeps_secrets(
    db: Database, tmp_path: Path
) -> None:
    key_file = tmp_path / "keys" / "seneschal.key"
    vault = Secrets(db)
    assert not vault.unlocked
    with pytest.raises(SecretsLocked):
        await vault.get("x")
    await vault.unlock(key_file)
    assert vault.unlocked
    assert vault.problem is None
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
    await vault.set("home_assistant.token", "token-value", actor="tester")
    assert await vault.get("home_assistant.token") == "token-value"
    assert await vault.get("missing") is None
    assert await vault.names() == ["home_assistant.token"]
    raw = await db.query("SELECT value FROM secrets")
    assert b"token-value" not in bytes(raw[0][0])  # type: ignore[arg-type]
    audit = await db.query("SELECT actor, action, detail FROM audit")
    assert ("tester", "secret.set", '{"name": "home_assistant.token"}') in audit
    assert all("token-value" not in str(row) for row in audit)

    again = Secrets(db)
    await again.unlock(key_file)
    assert await again.get("home_assistant.token") == "token-value"
    await again.delete("home_assistant.token", actor="tester")
    assert await again.names() == []


async def test_a_missing_or_wrong_key_locks_and_never_replaces(
    db: Database, tmp_path: Path
) -> None:
    key_file = tmp_path / "keys" / "seneschal.key"
    vault = Secrets(db)
    await vault.unlock(key_file)
    await vault.set("s", "v", actor="tester")
    original = key_file.read_text()

    key_file.unlink()
    lost = Secrets(db)
    await lost.unlock(key_file)
    assert not lost.unlocked
    assert lost.problem
    assert "does not exist" in lost.problem
    assert not key_file.exists()  # no new key over a data key that exists

    key_file.write_text(base64.b64encode(b"\x01" * 32).decode())
    wrong = Secrets(db)
    await wrong.unlock(key_file)
    assert wrong.problem
    assert "does not open" in wrong.problem
    with pytest.raises(SecretsLocked):
        await wrong.set("s", "other", actor="tester")

    key_file.write_text(original)
    restored = Secrets(db)
    await restored.unlock(key_file)
    assert await restored.get("s") == "v"


async def test_unusable_key_files(tmp_path: Path) -> None:
    bad = tmp_path / "bad"
    bad.write_text("not base64!")
    with pytest.raises(KeyUnavailable, match="base64"):
        read_wrapping_key(bad)
    bad.write_text(base64.b64encode(b"short").decode())
    with pytest.raises(KeyUnavailable, match="256-bit"):
        read_wrapping_key(bad)
    folder = tmp_path / "folder"
    folder.mkdir()
    with pytest.raises(KeyUnavailable, match="cannot be read"):
        read_wrapping_key(folder)


async def test_key_file_that_cannot_be_made(db: Database, tmp_path: Path) -> None:
    blocked = tmp_path / "blocked"
    blocked.write_text("a file where a directory should be")
    vault = Secrets(db)
    await vault.unlock(blocked / "seneschal.key")
    assert vault.problem
    assert "cannot be created" in vault.problem


def test_seal_binds_the_associated_data() -> None:
    key = b"\x02" * 32
    sealed = seal(key, b"plain", b"secret:a")
    assert open_sealed(key, sealed, b"secret:a") == b"plain"
    with pytest.raises(InvalidTag):
        open_sealed(key, sealed, b"secret:b")


def test_certificate_is_made_once_and_loads(tmp_path: Path) -> None:
    cert = tls.ensure(tmp_path / "tls", names=["seneschal.example"])
    assert cert.new
    assert cert.self_signed
    assert len(cert.fingerprint.split(":")) == 32
    assert stat.S_IMODE(cert.key_path.stat().st_mode) == 0o600
    again = tls.ensure(tmp_path / "tls")
    assert not again.new
    assert again.self_signed
    assert again.fingerprint == cert.fingerprint
    assert isinstance(tls.server_context(cert), ssl.SSLContext)
    from cryptography import x509

    parsed = x509.load_pem_x509_certificate(cert.cert_path.read_bytes())
    names = parsed.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert "seneschal.example" in names.get_values_for_type(x509.DNSName)
    assert "localhost" in names.get_values_for_type(x509.DNSName)

    configured = tls.ensure(tmp_path / "other", (cert.cert_path, cert.key_path))
    assert configured.fingerprint == cert.fingerprint
    assert not configured.self_signed
    assert not (tmp_path / "other").exists()


def test_generate_skips_bad_addresses(tmp_path: Path) -> None:
    cert = tls.generate(tmp_path, [], ["192.0.2.1", "not-an-address"])
    assert cert.new
