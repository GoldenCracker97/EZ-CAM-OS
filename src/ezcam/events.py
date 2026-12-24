"""The timeline: one short line for each thing that happens on the box.

Lines go to the system journal under the name "ezcam-event", so the status page and
the log download can show just these, without the detail around them. Where there is
no journal (tests, a desktop PC) they are normal log lines.

From a shell or a unit file:  python3 -m ezcam.events Some text
"""
from __future__ import annotations

import logging
import os
import socket
import sys

from .paths import NO_VIDEO, RESTART_ASKED

IDENTIFIER = "ezcam-event"
JOURNAL_SOCKET = "/run/systemd/journal/socket"
_LEVELS = {"info": (6, logging.INFO), "warning": (4, logging.WARNING), "error": (3, logging.ERROR)}

log = logging.getLogger(__name__)


def event(message: str, level: str = "info") -> None:
    """Record one timeline line. Never raises: logging must not break what it describes."""
    text = " ".join(str(message).split())          # one line: a line break would start a new journal field
    priority, levelno = _LEVELS.get(level, _LEVELS["info"])
    payload = f"MESSAGE={text}\nPRIORITY={priority}\nSYSLOG_IDENTIFIER={IDENTIFIER}\n".encode(errors="replace")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(payload, JOURNAL_SOCKET)
    except OSError:
        log.log(levelno, text)


def stream_stopped_message(environ) -> str:
    """What systemd says about how the stream service ended (it sets these for ExecStopPost)."""
    result = environ.get("SERVICE_RESULT", "success")
    if result == "success":
        return "Stream stopped"
    return f"Stream stopped with a problem ({result}: {environ.get('EXIT_CODE', '?')} {environ.get('EXIT_STATUS', '?')})"


def main(argv: list[str] | None = None, environ=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        return 2
    if argv == ["--stream-stopped"]:
        environ = os.environ if environ is None else environ
        if environ.get("SERVICE_RESULT") == "signal" and RESTART_ASKED.exists():     # ended on purpose, at once
            environ = {}
        if environ.get("SERVICE_RESULT", "success") != "success":
            event(stream_stopped_message(environ), "warning")
        elif NO_VIDEO.exists():                      # tried again and again without a picture: once was enough
            log.info(stream_stopped_message(environ))
        else:
            event(stream_stopped_message(environ))
    else:
        event(" ".join(argv))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
