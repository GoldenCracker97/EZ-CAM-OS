"""Frame watchdog: `python3 -m ezcam.watchdog`.

Restarts the pipeline when a camera is connected but no video reaches
MediaMTX for a while (a frozen capture that never exits by itself).
"""
from __future__ import annotations

import logging
import subprocess
import time

from .paths import PIPELINE_STATE
from .state import read_json
from .status import fetch_path_info

log = logging.getLogger("ezcam.watchdog")
INTERVAL_S = 2


class StallDetector:
    def __init__(self, stall_s: float = 10, grace_s: float = 15):
        self.stall_s = stall_s
        self.grace_s = grace_s
        self._reset()

    def _reset(self) -> None:
        self.grace_start: float | None = None
        self.last_bytes: int | None = None
        self.last_change = 0.0

    def update(self, now: float, camera_present: bool, bytes_received: int | None) -> bool:
        if not camera_present:
            self._reset()
            return False
        if self.grace_start is None:
            self.grace_start = now
            self.last_change = now
            self.last_bytes = bytes_received
            return False
        # Any change is progress: MediaMTX restarts the counter at 0 when a new publisher connects.
        if bytes_received is not None and bytes_received != self.last_bytes:
            self.last_bytes = bytes_received
            self.last_change = now
        if now - self.grace_start >= self.grace_s and now - self.last_change > self.stall_s:
            self._reset()
            self.grace_start = now
            self.last_change = now
            return True
        return False


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    detector = StallDetector()
    while True:
        state = read_json(PIPELINE_STATE, {})
        info = fetch_path_info()
        received = info.get("bytesReceived") if info else None
        if detector.update(time.monotonic(), state.get("camera") is not None, received):
            log.warning("No video for over %ss; restarting the stream", detector.stall_s)
            subprocess.run(["systemctl", "--no-block", "restart", "ezcam-pipeline.service"])
        time.sleep(INTERVAL_S)


if __name__ == "__main__":
    raise SystemExit(main())
