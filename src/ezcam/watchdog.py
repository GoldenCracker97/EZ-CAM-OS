"""Frame watchdog: `python3 -m ezcam.watchdog`.

Restarts the pipeline when a camera is connected but no video reaches
MediaMTX for a while (a frozen capture that never exits by itself). It also
logs stutter: repeated or dropped frames, with what the box was doing then.
"""
from __future__ import annotations

from collections import Counter
import json
import logging
import os
import subprocess
import time

from .devices import list_cameras, list_mics
from .events import event
from .health import (HealthMonitor, ProgressListener, cpu_percent, max_temp_c, mem_used_mb, read_cpu_times,
                     wifi_level_dbm)
from .paths import HEALTH_STATE, PIPELINE_STATE
from .state import read_json
from .status import STREAMLABS_READER_TYPES, fetch_path_info

log = logging.getLogger("ezcam.watchdog")
INTERVAL_S = 2
HEALTH_LOG_S = 60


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


def _read_text(path: str) -> str:
    with open(path) as f:
        return f.read()


class HealthReporter:
    """Feeds FFmpeg's progress reports to the monitor, with CPU load, temperature and WiFi signal."""

    def __init__(self, read_text=_read_text, temp=max_temp_c, quiet_s: float = 15):
        self.monitor = HealthMonitor()
        self.read_text = read_text
        self.temp = temp
        self.quiet_s = quiet_s
        self.last_at: float | None = None
        self.cpu_before = None
        self.page_cpu_before = None
        self.expected_fps = None

    def _read(self, path: str) -> str:
        try:
            return self.read_text(path)
        except OSError:
            return ""

    def step(self, now: float, got, expected_fps) -> list[str]:
        """`got` is (arrival time, report) or None; returns the lines to log."""
        if got is None:
            if self.last_at is not None and now - self.last_at > self.quiet_s:
                self.monitor.reset()                 # no reports: the stream stopped
                self.last_at = self.cpu_before = None
            return []
        at, report = got
        self.last_at = at
        self.expected_fps = expected_fps
        cpu_now = read_cpu_times(self._read("/proc/stat"))
        cpu = cpu_percent(self.cpu_before, cpu_now)
        self.cpu_before = cpu_now
        return self.monitor.feed(at, report, expected_fps=expected_fps, cpu=cpu, temp=self.temp(),
                                 wifi=wifi_level_dbm(self._read("/proc/net/wireless")))


    def snapshot(self, wall_now: float) -> dict:
        """The numbers the status page shows: the box right now, and the stream's newest interval."""
        cpu_now = read_cpu_times(self._read("/proc/stat"))
        cpu = cpu_percent(self.page_cpu_before, cpu_now)
        self.page_cpu_before = cpu_now
        mem = mem_used_mb(self._read("/proc/meminfo"))
        stream = self.monitor.latest
        return {"at": wall_now, "cpu_percent": cpu, "temp_c": self.temp(),
                "mem_used_mb": mem[0] if mem else None, "mem_total_mb": mem[1] if mem else None,
                "wifi_dbm": wifi_level_dbm(self._read("/proc/net/wireless")),
                "stream": dict(stream, expected_fps=self.expected_fps) if stream else None}


class DeviceWatch:
    """Says when a camera or microphone is plugged in or out (names, as the page shows them)."""

    def __init__(self):
        self.before = None

    def update(self, cameras: list[str], mics: list[str]) -> list[str]:
        now = (Counter(cameras), Counter(mics))
        before, self.before = self.before, now
        if before is None:
            return []
        lines = []
        for what, old, new in (("Camera", before[0], now[0]), ("Microphone", before[1], now[1])):
            lines += [f"{what} disconnected: {n}" for n in sorted((old - new).elements())]
            lines += [f"{what} connected: {n}" for n in sorted((new - old).elements())]
        return lines


class ViewerWatch:
    """Says when streaming software (OBS, Streamlabs) starts or stops reading the stream."""

    def __init__(self):
        self.connected = False

    def update(self, info: dict | None) -> str | None:
        if info is None:                             # the stream server is not answering: no news
            return None
        now = any(r.get("type") in STREAMLABS_READER_TYPES for r in info.get("readers") or [])
        if now == self.connected:
            return None
        self.connected = now
        return "Streaming software connected" if now else "Streaming software disconnected"


def health_line(snapshot: dict) -> str:
    """One line of the box's numbers, logged every minute so a problem can be traced back in time."""
    s = snapshot.get("stream")
    stream = (f"camera {s['camera_fps']:g} of {s['expected_fps']:g} fps, {s['repeated']} repeated and "
              f"{s['dropped']} dropped in {s['seconds']} s") if s and s.get("expected_fps") else "no stream"
    box = []
    if snapshot.get("cpu_percent") is not None:
        box.append(f"CPU {snapshot['cpu_percent']}%")
    if snapshot.get("temp_c") is not None:
        box.append(f"{round(snapshot['temp_c'])}°C")
    if snapshot.get("mem_used_mb") is not None:
        box.append(f"memory {snapshot['mem_used_mb']} of {snapshot['mem_total_mb']} MB")
    if snapshot.get("wifi_dbm") is not None:
        box.append(f"WiFi {snapshot['wifi_dbm']} dBm")
    return f"Health: {stream}; " + ", ".join(box) if box else f"Health: {stream}"


def write_snapshot(snapshot: dict, path=HEALTH_STATE) -> None:
    """Plain write: the file is tiny, lives in memory (/run) and is rewritten every few seconds."""
    try:
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(snapshot))
        os.replace(tmp, path)
    except OSError:
        pass


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    detector = StallDetector()
    reporter = HealthReporter()
    try:
        listener = ProgressListener()
    except OSError as e:
        log.warning("Stutter logging is off: %s", e)
        listener = None
    viewers = ViewerWatch()
    devices = DeviceWatch()
    health_logged = time.monotonic()
    while True:
        state = read_json(PIPELINE_STATE, {})
        camera = state.get("camera")
        info = fetch_path_info()
        received = info.get("bytesReceived") if info else None
        change = viewers.update(info)
        if change:
            event(change)
        for line in devices.update([c.name for c in list_cameras()], [m.name for m in list_mics()]):
            event(line)
        if detector.update(time.monotonic(), camera is not None, received):
            event(f"No video for over {detector.stall_s}s; restarting the stream", "warning")
            subprocess.run(["systemctl", "--no-block", "restart", "ezcam-pipeline.service"])
        if listener is None:
            time.sleep(INTERVAL_S)
        else:
            got = listener.wait(INTERVAL_S)          # this is also the pause between checks
            for line in reporter.step(time.monotonic(), got, (camera or {}).get("fps")):
                if line.startswith("Stutter continues"):
                    log.info(line)                   # once a minute while it lasts: detail, not timeline
                else:
                    event(line, "warning" if line.startswith("Stutter:") else "info")
        snapshot = reporter.snapshot(time.time())
        write_snapshot(snapshot)
        if time.monotonic() - health_logged >= HEALTH_LOG_S:
            health_logged = time.monotonic()
            log.info(health_line(snapshot))


if __name__ == "__main__":
    raise SystemExit(main())
