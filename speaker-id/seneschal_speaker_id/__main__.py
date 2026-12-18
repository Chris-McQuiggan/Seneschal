"""Start the speaker ID service: load the model in the background, connect to the core."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
import sys

import seneschal_telemetry as telemetry

import seneschal_wire as wire
from seneschal_speaker_id import __version__
from seneschal_speaker_id.config import ConfigError, ServiceConfig, load_config
from seneschal_speaker_id.embedder import Embedder, SherpaEmbedder
from seneschal_speaker_id.models import ModelError, ensure_model
from seneschal_speaker_id.service import SpeakerIdService

log = logging.getLogger("seneschal_speaker_id")


async def load_model(service: SpeakerIdService, config: ServiceConfig) -> Embedder | None:
    """The embedder, once its model is in place; reports progress as the service's health."""
    await service.set_status(
        wire.Status(state="down", reason="getting the speaker model ready", model=config.model)
    )
    try:
        path = await ensure_model(config.model, config.model_dir)
        embedder = await asyncio.to_thread(
            SherpaEmbedder, path, config.vad_model, config.threads, config.min_speech_ms
        )
    except (ModelError, ValueError, OSError) as err:
        log.error("the speaker model cannot be used: %s", err)
        await service.set_status(wire.Status(state="down", reason=str(err), model=config.model))
        return None
    await service.set_status(wire.Status(state="ok", model=config.model))
    return embedder


async def serve(config: ServiceConfig) -> None:
    holder: list[Embedder] = []
    service = SpeakerIdService(config, lambda: holder[0] if holder else None)
    connection = asyncio.create_task(service.run())
    embedder = await load_model(service, config)
    if embedder is not None:
        holder.append(embedder)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)
    await stop.wait()
    connection.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await connection


def main() -> None:
    try:
        config = load_config()
    except ConfigError as err:
        print(f"seneschal-speaker-id: {err}", file=sys.stderr)
        sys.exit(2)
    telemetry.configure(
        config.log_level,
        "seneschal-speaker-id",
        __version__,
        json_lines=config.log_format == "json",
    )
    asyncio.run(serve(config))


if __name__ == "__main__":
    main()
