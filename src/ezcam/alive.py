"""Hang protection for the box's own services.

A service that crashed is restarted by systemd at once; one that hangs would stay so. With
WatchdogSec= in its unit, a service says every few seconds that it still works, and systemd
restarts it when it has gone quiet for that long.
"""
from __future__ import annotations

import os
import socket


def ping(environ=os.environ) -> bool:
    """Tell systemd that this service works. Does nothing (False) where systemd didn't ask for it."""
    address = environ.get("NOTIFY_SOCKET")
    if not address:
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect("\0" + address[1:] if address.startswith("@") else address)
            s.sendall(b"WATCHDOG=1")
        return True
    except OSError:
        return False
