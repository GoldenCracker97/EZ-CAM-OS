"""Live commands to the running stream (FFmpeg's control socket): gain and mute, BRB card."""
from __future__ import annotations

import logging

from .audio import CONTROL_PORT, mic_volume
from .config import Config

log = logging.getLogger(__name__)


def _context():
    import zmq                                   # only on the box; not needed elsewhere

    return zmq.Context.instance()


def send(port: int, command: str, timeout_ms: int = 1000) -> bool:
    """Send one command; False when the stream isn't running (the next start uses the settings)."""
    try:
        import zmq

        rcvtimeo, linger, req = zmq.RCVTIMEO, zmq.LINGER, zmq.REQ
    except ImportError:
        rcvtimeo, linger, req = 27, 17, 3          # the numbers pyzmq uses, for tests without it
    try:
        sock = _context().socket(req)
        sock.setsockopt(rcvtimeo, timeout_ms)
        sock.setsockopt(linger, 0)
        try:
            sock.connect(f"tcp://127.0.0.1:{port}")
            sock.send_string(command)
            return sock.recv_string().startswith("0")
        finally:
            sock.close(linger=0)
    except Exception as e:                       # no stream, timeout, or no library: never fatal
        log.info("Live change not sent (%s); it applies when the stream next starts", e)
        return False


def mic_command(cfg: Config) -> str:
    return f"volume@mic volume {mic_volume(cfg):.3f}"


def card_command(on: bool) -> str:
    return f"streamselect map {1 if on else 0}"


def set_mic(cfg: Config) -> bool:
    return send(CONTROL_PORT, mic_command(cfg))
