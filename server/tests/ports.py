"""Ports for the servers a test starts.

A port the system picks (bind to port 0) and then releases can be taken by another socket before
the test's server binds it: the system hands the same range to every socket that binds port 0,
including the fake servers and outgoing connections. So ports come from below Linux's ephemeral
range (32768 and up), and none is handed out twice in one run.
"""

from __future__ import annotations

import random
import socket

LOW, HIGH = 20000, 32000
_given: set[int] = set()


def free_port() -> int:
    """A port on 127.0.0.1 that is free now and that no other test has been given."""
    for _ in range(1000):
        port = random.randint(LOW, HIGH)
        if port in _given:
            continue
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
        _given.add(port)
        return port
    raise RuntimeError(f"no free port between {LOW} and {HIGH}")
