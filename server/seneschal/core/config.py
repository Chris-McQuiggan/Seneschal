"""The core's start-up options, and the settings the environment may seed (ADR-014, ADR-023).

Start-up options are what the core needs before its database is open: the data directory, the
HTTPS address and port, the key file and the TLS certificate. Settings the panel owns (Home
Assistant's address and token, the allowed hosts, announcement and speech servers) are read
from the environment only to seed an empty database on first start; after that the panel is
their only writer.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

import seneschal_telemetry as telemetry
from pydantic import BaseModel, ConfigDict, Field, field_validator


class ConfigError(Exception):
    """The environment does not describe a usable configuration."""


class Seed(BaseModel):
    """Settings from the environment, used only when the database has none (ADR-023 8)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    ha_url: str | None = None
    ha_token: str | None = Field(default=None, repr=False)
    allowed_hosts: tuple[str, ...] | None = None
    stt_servers: tuple[str, ...] | None = None
    tts_servers: tuple[str, ...] | None = None
    announce: bool | None = None
    announce_addresses: tuple[str, ...] | None = None

    def variables(self) -> list[str]:
        """The environment variables that were set, for the notice once they are unused."""
        names = {
            "ha_url": "SENESCHAL_HA_URL",
            "ha_token": "SENESCHAL_HA_TOKEN",
            "allowed_hosts": "SENESCHAL_ALLOWED_HOSTS",
            "stt_servers": "SENESCHAL_STT_SERVERS",
            "tts_servers": "SENESCHAL_TTS_SERVERS",
            "announce": "SENESCHAL_ANNOUNCE",
            "announce_addresses": "SENESCHAL_ANNOUNCE_ADDRESS",
        }
        return [env for field, env in names.items() if getattr(self, field) is not None]


class CoreConfig(BaseModel):
    """Start-up options."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    data_dir: Path
    http_host: str | None = None
    http_port: int = Field(default=8765, ge=1, le=65535)
    key_file: Path = Path("/keys/seneschal.key")
    tls_cert: Path | None = None
    tls_key: Path | None = None
    tls_names: tuple[str, ...] = ()
    #: A directory shared with companion services on this host, which the core pairs through.
    pairing_dir: Path | None = None
    log_level: str = "INFO"
    #: JSON lines (ADR-022), or text for a developer.
    log_format: telemetry.LogFormat = "json"
    seed: Seed = Seed()

    @field_validator("log_level")
    @classmethod
    def _level(cls, value: str) -> str:
        value = value.upper()
        if value not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("log level must be DEBUG, INFO, WARNING, ERROR or CRITICAL")
        return value


def _split(value: str | None) -> tuple[str, ...] | None:
    if value is None:
        return None
    return tuple(v.strip() for v in value.split(",") if v.strip())


def _switch(value: str | None) -> bool | None:
    if value is None:
        return None
    return value.strip().lower() not in {"off", "0", "false", "no"}


def load_config(env: Mapping[str, str] | None = None) -> CoreConfig:
    """Read the start-up options and the seed; `SENESCHAL_HA_TOKEN_FILE` may hold the token
    (a container secret), so that it never sits in the environment."""
    e = os.environ if env is None else env
    token = e.get("SENESCHAL_HA_TOKEN") or None
    token_file = e.get("SENESCHAL_HA_TOKEN_FILE")
    if token_file:
        try:
            token = Path(token_file).read_text(encoding="utf-8").strip() or None
        except OSError as err:
            raise ConfigError(f"cannot read SENESCHAL_HA_TOKEN_FILE: {err.strerror}") from err
    cert, key = e.get("SENESCHAL_TLS_CERT"), e.get("SENESCHAL_TLS_KEY")
    if bool(cert) != bool(key):
        raise ConfigError("SENESCHAL_TLS_CERT and SENESCHAL_TLS_KEY go together")
    try:
        port = int(e.get("SENESCHAL_HTTP_PORT", "8765"))
    except ValueError as err:
        raise ConfigError("SENESCHAL_HTTP_PORT must be a number") from err
    try:
        return CoreConfig(
            data_dir=Path(e.get("SENESCHAL_DATA_DIR", "/data")),
            http_host=e.get("SENESCHAL_HTTP_HOST") or None,
            http_port=port,
            key_file=Path(e.get("SENESCHAL_KEY_FILE", "/keys/seneschal.key")),
            tls_cert=Path(cert) if cert else None,
            tls_key=Path(key) if key else None,
            tls_names=_split(e.get("SENESCHAL_TLS_NAMES")) or (),
            pairing_dir=Path(p) if (p := e.get("SENESCHAL_PAIRING_DIR")) else None,
            log_level=e.get("SENESCHAL_LOG_LEVEL", "INFO"),
            log_format=telemetry.log_format(e.get("SENESCHAL_LOG_FORMAT", "json")),
            seed=Seed(
                ha_url=e.get("SENESCHAL_HA_URL") or None,
                ha_token=token,
                allowed_hosts=_split(e.get("SENESCHAL_ALLOWED_HOSTS")),
                stt_servers=_split(e.get("SENESCHAL_STT_SERVERS")),
                tts_servers=_split(e.get("SENESCHAL_TTS_SERVERS")),
                announce=_switch(e.get("SENESCHAL_ANNOUNCE")),
                announce_addresses=_split(e.get("SENESCHAL_ANNOUNCE_ADDRESS")),
            ),
        )
    except ValueError as err:
        raise ConfigError(str(err)) from err


CORE_SETTINGS = "core"
HA_TOKEN_SECRET = "home_assistant.token"


class CoreSettings(BaseModel):
    """Settings the panel owns, stored under `core` (ADR-014). Home Assistant's token is a
    secret, kept apart in the vault."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    ha_url: str = Field(
        default="",
        title="Home Assistant address",
        description="For example http://homeassistant.local:8123",
    )
    allowed_hosts: tuple[str, ...] = Field(
        default=(),
        title="Other hosts allowed to reach the character endpoints",
        description="Addresses or networks; Home Assistant's own addresses are always allowed.",
    )
    announce: bool = Field(
        default=True,
        title="Announce character endpoints on the network",
        description="So that Home Assistant discovers them.",
    )
    announce_addresses: tuple[str, ...] = Field(
        default=(),
        title="Addresses to announce",
        description="Empty: this host's own addresses.",
    )

    @field_validator("ha_url")
    @classmethod
    def _url(cls, value: str) -> str:
        value = value.strip()
        if value and not (value.startswith(("http://", "https://")) and len(value) > 8):
            raise ValueError("Home Assistant's address starts with http:// or https://")
        return value.rstrip("/")
