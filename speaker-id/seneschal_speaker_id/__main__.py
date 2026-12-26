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

#: How long to wait before trying a model that could not be used again, doubling each time.
RETRY_MIN_S = 30.0
RETRY_MAX_S = 3600.0


async def load_model(service: SpeakerIdService, config: ServiceConfig) -> Embedder | None:
    """The embedder, or None if its model cannot be used, which becomes the service's health."""
    try:
        path = await ensure_model(config.model, config.model_dir)
        embedder = await asyncio.to_thread(
            SherpaEmbedder, path, config.vad_model, config.threads, config.min_speech_ms
        )
    except (ModelError, ValueError, OSError) as err:
        log.error("the speaker model cannot be used: %s", err)
        await service.set_status(wire.Status(state="down", reason=str(err), model=config.model))
        return None
    return embedder


async def keep_trying(
    service: SpeakerIdService, config: ServiceConfig, holder: list[Embedder]
) -> None:
    """Put the embedder in `holder` once its model can be used: the internet may be down when the
    service starts, and the administrator may yet put the model in its directory."""
    await service.set_status(
        wire.Status(state="down", reason="getting the speaker model ready", model=config.model)
    )
    delay = RETRY_MIN_S
    while (embedder := await load_model(service, config)) is None:
        log.info("trying the speaker model again in %.0f s", delay)
        await asyncio.sleep(delay)
        delay = min(delay * 2, RETRY_MAX_S)
    holder.append(embedder)
    await service.set_status(wire.Status(state="ok", model=config.model))


async def serve(config: ServiceConfig) -> None:
    holder: list[Embedder] = []
    service = SpeakerIdService(config, lambda: holder[0] if holder else None)
    # Before the model is fetched, so that the service can be stopped while it is.
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)
    tasks = [
        asyncio.create_task(service.run()),
        asyncio.create_task(keep_trying(service, config, holder)),
    ]
    await stop.wait()
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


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
