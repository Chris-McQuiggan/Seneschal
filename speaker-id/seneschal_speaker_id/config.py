"""The speaker ID service's settings, from its environment.

On the core's host, the compose file shares a pairing volume: the core writes `speaker_id.json`
there (its certificate's fingerprint and a pairing token) and this service reads it, so the
administrator does nothing. On another host the administrator gives the token and fingerprint the
panel shows.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path

import seneschal_telemetry as telemetry
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from seneschal_speaker_id.models import DEFAULT_MODEL

_FINGERPRINT = r"^([0-9A-F]{2}:){31}[0-9A-F]{2}$"


class ConfigError(Exception):
    pass


class Pairing(BaseModel):
    """How to reach the core and prove who this service is."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    token: str = Field(min_length=16, max_length=256, repr=False)
    fingerprint: str = Field(pattern=_FINGERPRINT)

    @field_validator("fingerprint", mode="before")
    @classmethod
    def _upper(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value


class ServiceConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    core_url: str = Field(pattern=r"^wss://\S+$")
    pairing_file: Path | None = None
    pairing: Pairing | None = None
    model: str = DEFAULT_MODEL
    model_dir: Path = Path("/models")
    vad_model: Path = Path("/app/models/silero_vad.onnx")
    threads: int = Field(default=2, ge=1, le=16)
    min_speech_ms: int = Field(default=1000, ge=0, le=10000)
    log_level: str = "INFO"
    #: JSON lines (ADR-022), or text for a developer.
    log_format: telemetry.LogFormat = "json"

    def read_pairing(self) -> Pairing:
        """The pairing given in the environment, else the one in the shared pairing file, read
        again at each connection so that a token the core renews is picked up."""
        if self.pairing is not None:
            return self.pairing
        if self.pairing_file is None:
            raise ConfigError("no pairing: set SENESCHAL_PAIRING_TOKEN and _FINGERPRINT")
        try:
            return Pairing.model_validate(json.loads(self.pairing_file.read_text("utf-8")))
        except FileNotFoundError as err:
            raise ConfigError(f"{self.pairing_file} does not exist yet") from err
        except (OSError, ValueError) as err:
            raise ConfigError(f"{self.pairing_file} cannot be used: {err}") from err


def load_config(env: Mapping[str, str] | None = None) -> ServiceConfig:
    e = os.environ if env is None else env
    token = e.get("SENESCHAL_PAIRING_TOKEN")
    token_file = e.get("SENESCHAL_PAIRING_TOKEN_FILE")
    if token_file:
        try:
            token = Path(token_file).read_text("utf-8").strip()
        except OSError as err:
            raise ConfigError(f"cannot read SENESCHAL_PAIRING_TOKEN_FILE: {err.strerror}") from err
    fingerprint = e.get("SENESCHAL_CORE_FINGERPRINT")
    pairing_file = e.get("SENESCHAL_PAIRING_FILE", "/pairing/speaker_id.json")
    try:
        pairing = Pairing(token=token, fingerprint=fingerprint) if token and fingerprint else None
        if bool(token) != bool(fingerprint):
            raise ConfigError("SENESCHAL_PAIRING_TOKEN and SENESCHAL_CORE_FINGERPRINT go together")
        return ServiceConfig(
            core_url=e.get("SENESCHAL_CORE_URL", "").rstrip("/"),
            pairing_file=None if pairing else Path(pairing_file),
            pairing=pairing,
            model=e.get("SENESCHAL_SPEAKER_MODEL", DEFAULT_MODEL),
            model_dir=Path(e.get("SENESCHAL_MODEL_DIR", "/models")),
            vad_model=Path(e.get("SENESCHAL_VAD_MODEL", "/app/models/silero_vad.onnx")),
            threads=int(e.get("SENESCHAL_THREADS", "2")),
            min_speech_ms=int(e.get("SENESCHAL_MIN_SPEECH_MS", "1000")),
            log_level=e.get("SENESCHAL_LOG_LEVEL", "INFO").upper(),
            log_format=telemetry.log_format(e.get("SENESCHAL_LOG_FORMAT", "json")),
        )
    except ValidationError as err:
        first = err.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        raise ConfigError(f"{where}: {first['msg']}") from err
    except ValueError as err:
        raise ConfigError(str(err)) from err
