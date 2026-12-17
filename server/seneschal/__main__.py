"""Run the Seneschal core: `python -m seneschal` or `seneschal`."""

from __future__ import annotations

import asyncio
import logging
import sys

from seneschal.core.app import run
from seneschal.core.config import ConfigError, load_config


def main() -> None:
    try:
        config = load_config()
    except ConfigError as err:
        print(f"seneschal: {err}", file=sys.stderr)
        raise SystemExit(2) from err
    logging.basicConfig(
        level=config.log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    asyncio.run(run(config))


if __name__ == "__main__":
    main()
