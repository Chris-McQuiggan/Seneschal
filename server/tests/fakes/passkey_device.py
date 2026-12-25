"""What keeps a passkey, such as a phone or a password manager, and the browser in front of it."""

import hashlib
import json
import os
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fido2.cose import ES256
from fido2.utils import websafe_encode
from fido2.webauthn import AttestationObject, AttestedCredentialData, AuthenticatorData

_PRESENT, _VERIFIED, _CREDENTIAL = 0x01, 0x04, 0x40


class PasskeyDevice:
    def __init__(self, origin: str, verified: bool = True) -> None:
        self.origin = origin
        self.verified = verified
        self.credential_id = os.urandom(16)
        self._key = ec.generate_private_key(ec.SECP256R1())

    def _client(self, kind: str, challenge: str) -> bytes:
        client = {"type": kind, "challenge": challenge, "origin": self.origin, "crossOrigin": False}
        return json.dumps(client).encode()

    def _data(self, host: str, credential: bytes = b"") -> AuthenticatorData:
        flags = _PRESENT | (_VERIFIED if self.verified else 0) | (_CREDENTIAL if credential else 0)
        rp = hashlib.sha256(host.encode()).digest()
        return AuthenticatorData(rp + bytes([flags]) + bytes(4) + credential)

    def _answer(self, client: bytes, **response: bytes) -> dict[str, Any]:
        cid = websafe_encode(self.credential_id)
        return {
            "id": cid,
            "rawId": cid,
            "type": "public-key",
            "response": {
                "clientDataJSON": websafe_encode(client),
                **{k: websafe_encode(v) for k, v in response.items()},
            },
        }

    def make(self, options: dict[str, Any]) -> dict[str, Any]:
        key = ES256.from_cryptography_key(self._key.public_key())
        credential = AttestedCredentialData.create(bytes(16), self.credential_id, key)
        data = self._data(options["rp"]["id"], bytes(credential))
        return self._answer(
            self._client("webauthn.create", options["challenge"]),
            attestationObject=bytes(AttestationObject.create("none", data, {})),
        )

    def sign(self, options: dict[str, Any]) -> dict[str, Any]:
        client = self._client("webauthn.get", options["challenge"])
        data = self._data(options["rpId"])
        signed = bytes(data) + hashlib.sha256(client).digest()
        signature = self._key.sign(signed, ec.ECDSA(hashes.SHA256()))
        return self._answer(client, authenticatorData=bytes(data), signature=signature)
