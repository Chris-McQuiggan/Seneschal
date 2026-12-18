"""Callbacks that modules follow and later stop following."""

from __future__ import annotations

import logging
from collections.abc import Callable

log = logging.getLogger(__name__)


class Followers[T]:
    """Sync callbacks given each event; one that raises is logged and kept."""

    def __init__(self) -> None:
        self._callbacks: list[Callable[[T], None]] = []

    def follow(self, callback: Callable[[T], None]) -> Callable[[], None]:
        """Call `callback` with each event; returns what stops it."""
        self._callbacks.append(callback)

        def unfollow() -> None:
            if callback in self._callbacks:
                self._callbacks.remove(callback)

        return unfollow

    def emit(self, event: T) -> None:
        for callback in list(self._callbacks):
            try:
                callback(event)
            except Exception:
                log.exception("a follower failed")

    def __len__(self) -> int:
        return len(self._callbacks)
