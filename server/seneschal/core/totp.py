"""Time-based one-time codes (RFC 6238), as authenticator apps make them (ADR-027).

SHA-1, six digits and 30 seconds: the values every authenticator app supports, several of which
ignore any others.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from urllib.parse import quote, urlencode

STEP_MS = 30_000
DIGITS = 6
SECRET_BYTES = 20  # the length RFC 4226 recommends for SHA-1
#: Steps either side of now that are accepted, for clocks that disagree a little.
DRIFT = 1
ISSUER = "Seneschal"
#: A longer account name is left out of the QR code, which must stay easy to scan.
_MAX_LABEL = 64


def new_secret() -> bytes:
    return secrets.token_bytes(SECRET_BYTES)


def code_at(secret: bytes, step: int) -> str:
    digest = hmac.new(secret, step.to_bytes(8, "big"), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = int.from_bytes(digest[offset : offset + 4], "big") & 0x7FFF_FFFF
    return str(number % 10**DIGITS).zfill(DIGITS)


def matching_step(secret: bytes, code: str, now_ms: int, after: int = -1) -> int | None:
    """The time step whose code this is, later than `after`, or None. A code is good once: its
    step is then the next call's `after`."""
    current = now_ms // STEP_MS
    found = None
    for step in range(max(0, current - DRIFT), current + DRIFT + 1):
        right = hmac.compare_digest(code_at(secret, step).encode(), code.encode())
        if right and step > after and found is None:
            found = step
    return found


def secret_text(secret: bytes) -> str:
    """The secret as it is typed into an authenticator app."""
    return base64.b32encode(secret).decode("ascii")


def uri(secret: bytes, account: str) -> str:
    """The `otpauth:` address in the QR code."""
    name = quote(account, safe="")
    label = f"{ISSUER}:{name}" if len(name) <= _MAX_LABEL else ISSUER
    return f"otpauth://totp/{label}?{urlencode({'secret': secret_text(secret), 'issuer': ISSUER})}"
