"""LAN announcement of character endpoints as Wyoming services (design 5.3, ADR-018).

Home Assistant's Wyoming integration discovers `_wyoming._tcp.local.` services and offers each
for an administrator to confirm. Multicast does not leave a container's bridge network, so in a
container the core needs host networking for discovery; otherwise the endpoint is added by hand.
"""

from __future__ import annotations

import logging
import socket
from typing import Any

from zeroconf import IPVersion, ServiceInfo
from zeroconf.asyncio import AsyncZeroconf

from seneschal import __version__
from seneschal.core.characters import Character

log = logging.getLogger(__name__)

SERVICE_TYPE = "_wyoming._tcp.local."


def service_info(character: Character, port: int, addresses: list[str], host: str) -> ServiceInfo:
    return ServiceInfo(
        SERVICE_TYPE,
        f"seneschal-{character.id}.{SERVICE_TYPE}",
        port=port,
        parsed_addresses=addresses,
        server=f"seneschal-{host}.local.",
        properties={"seneschal": __version__, "character": character.id},
    )


def local_addresses() -> list[str]:
    """The address used to reach other hosts: the one to announce."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))  # documentation address; nothing is sent
            return [str(s.getsockname()[0])]
        except OSError:
            return []


class Announcer:
    def __init__(self, addresses: list[str] | None = None) -> None:
        self._addresses = addresses
        self._zc: AsyncZeroconf | None = None
        self._services: dict[str, ServiceInfo] = {}
        self.problem = ""

    async def announce(self, character: Character, port: int) -> None:
        addresses = self._addresses or local_addresses()
        if not addresses:
            self.problem = "no address to announce"
            return
        if self._zc is None:
            self._zc = AsyncZeroconf(ip_version=IPVersion.V4Only)
        info = service_info(character, port, addresses, socket.gethostname().split(".")[0])
        try:
            zc: Any = self._zc
            await (await zc.async_register_service(info, allow_name_change=True))
        except Exception as err:
            self.problem = f"announcement failed: {type(err).__name__}"
            log.warning("could not announce character %s: %s", character.id, err)
            return
        self._services[character.id] = info
        log.info("announced character %s on the LAN at %s:%d", character.id, addresses[0], port)

    async def withdraw(self, character_id: str) -> None:
        """Stop announcing a character, for example before announcing it under a new name."""
        info = self._services.pop(character_id, None)
        if info is None or self._zc is None:
            return
        try:
            zc: Any = self._zc
            await (await zc.async_unregister_service(info))
        except Exception as err:
            log.debug("unregister failed: %s", err)

    async def close(self) -> None:
        if self._zc is None:
            return
        for info in self._services.values():
            try:
                zc: Any = self._zc
                await (await zc.async_unregister_service(info))
            except Exception as err:
                log.debug("unregister failed: %s", err)
        await self._zc.async_close()
        self._zc = None
        self._services.clear()
