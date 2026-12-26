"""Time-based one-time codes, against RFC 6238's own test values."""

import pytest

from seneschal.core import totp

SECRET = b"12345678901234567890"


@pytest.mark.parametrize(
    ("seconds", "code"),
    [  # RFC 6238 appendix B, SHA-1; six digits are the last six of its eight
        (59, "287082"),
        (1111111109, "081804"),
        (1111111111, "050471"),
        (1234567890, "005924"),
        (2000000000, "279037"),
        (20000000000, "353130"),
    ],
)
def test_the_rfc_test_values(seconds: int, code: str) -> None:
    assert totp.code_at(SECRET, seconds // 30) == code
    assert totp.matching_step(SECRET, code, seconds * 1000) == seconds // 30


def test_codes_either_side_are_accepted_but_not_used_or_older_ones() -> None:
    step = 50_000_000
    now = step * totp.STEP_MS + 5
    for near in (step - 1, step, step + 1):
        assert totp.matching_step(SECRET, totp.code_at(SECRET, near), now) == near
        assert totp.matching_step(SECRET, totp.code_at(SECRET, near), now, after=near) is None
    for far in (step - 2, step + 2):
        assert totp.matching_step(SECRET, totp.code_at(SECRET, far), now) is None


def test_the_address_for_the_qr_code() -> None:
    text = totp.secret_text(SECRET)
    assert totp.uri(SECRET, "Robin & co") == (
        f"otpauth://totp/Seneschal:Robin%20%26%20co?secret={text}&issuer=Seneschal"
    )
    assert totp.uri(SECRET, "é" * 60).startswith("otpauth://totp/Seneschal?secret=")
    assert len(totp.uri(SECRET, "x" * 64)) < 150
