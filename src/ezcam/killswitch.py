"""The stream's kill switch: off at once, and off until it is pressed again or the box restarts.

The mark is a file in /run, which is memory: a restart of the box clears it, and nothing else on
the box removes it. While it is there the stream service (ezcam.runner) leaves the camera and the
microphone alone, whoever restarts it: a settings change, the watchdog or a finished workspace job.
"""
from __future__ import annotations

import json
import time
import urllib.request

from .paths import MEDIAMTX_API, STREAM_OFF
from .state import write_json_atomic

PUBLISHER_LISTS = ("rtspsessions", "rtspssessions")      # how FFmpeg sends the stream to the stream server


def is_off() -> bool:
    return STREAM_OFF.exists()


def set_off(off: bool) -> None:
    if off:
        write_json_atomic(STREAM_OFF, {"at": time.time()})
    else:
        STREAM_OFF.unlink(missing_ok=True)


def cut(api: str = MEDIAMTX_API, opener=urllib.request.urlopen) -> int:
    """Disconnect whatever sends video to the stream server, now: every viewer loses the picture
    with it. Stopping the service does the same, but a stuck FFmpeg could take seconds."""
    n = 0
    for kind in PUBLISHER_LISTS:
        try:
            with opener(f"{api}/v3/{kind}/list", timeout=2) as r:
                items = json.load(r).get("items") or []
        except (OSError, ValueError):
            continue                                     # this kind is switched off, or no answer
        for item in items:
            if item.get("state") != "publish":
                continue
            try:
                opener(urllib.request.Request(f"{api}/v3/{kind}/kick/{item['id']}", method="POST"), timeout=2).close()
                n += 1
            except (OSError, KeyError):
                pass                                     # gone by itself in the meantime
    return n
