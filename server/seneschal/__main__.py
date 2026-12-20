"""Run the Seneschal core: `python -m seneschal` or `seneschal`."""

from __future__ import annotations

import asyncio
import os
import sys

import seneschal_telemetry as telemetry

from seneschal import __version__
from seneschal.core.app import run
from seneschal.core.config import ConfigError, load_config
from seneschal.core.tracing import log_context


def main() -> None:
    try:
        config = load_config()
    except ConfigError as err:
        print(f"seneschal: {err}", file=sys.stderr)
        raise SystemExit(2) from err
    telemetry.configure(
        config.log_level,
        "seneschal-core",
        __version__,
        json_lines=config.log_format == "json",
        trace=log_context,
    )
    if asyncio.run(run(config)):
        # A restart the administrator asked for, such as to finish a restore: the same process,
        # started afresh, in a container or not.
        os.execv(sys.executable, [sys.executable, "-m", "seneschal", *sys.argv[1:]])


if __name__ == "__main__":
    main()
