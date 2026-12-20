"""The microphone's level, gain and mute.

The stream's audio filter (audio_filter) takes live commands on a local control socket
(see control.py), so gain and mute change without restarting the stream, and sends the sound
level ten times a second to a local UDP port, where the watchdog reads it (AudioLevels).
"""
from __future__ import annotations

import threading

from .config import Config

CONTROL_PORT = 5555
LEVELS_PORT = 9995
STALE_S = 2.0          # no report for this long: no reading
WINDOW_S = 1.0         # the meter shows the loudest moment of the last second
SILENT_DB = -60.0      # quieter than this counts as silence


def mic_volume(cfg: Config) -> float:
    return 0.0 if cfg.mic_muted else 10 ** (cfg.mic_gain_db / 20)


def audio_filter(cfg: Config) -> str:
    # Two levels of escaping: ":" separates filter options, and the filter graph parser
    # takes one level of backslashes away before the option parser takes the next.
    ctl = f"tcp\\\\://127.0.0.1\\\\:{CONTROL_PORT}"
    levels = f"udp\\\\://127.0.0.1\\\\:{LEVELS_PORT}?pkt_size=64"     # small packets: sent as they come
    return (f"azmq=bind_address={ctl},volume@mic=volume={mic_volume(cfg):.3f},aresample=async=1000,"
            "asetnsamples=n=4800,"
            "astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=Peak_level+RMS_level,"
            f"ametadata=mode=print:file={levels}")


def _db(text: str) -> float | None:
    try:
        v = float(text)
    except ValueError:
        return None
    return None if v != v or v == float("-inf") else v


class AudioLevels:
    """Reads FFmpeg's level reports, which arrive as a byte stream cut into small packets."""

    def __init__(self):
        self.buf = ""
        self.peak: list[tuple[float, float | None]] = []
        self.rms: list[tuple[float, float | None]] = []
        self.last_report = None
        self.last_sound = None
        self.lock = threading.Lock()

    def feed(self, data: bytes, now: float) -> None:
        with self.lock:
            self.buf += data.decode(errors="replace")
            *lines, self.buf = self.buf.split("\n")
            for line in lines:
                key, _, value = line.partition("=")
                if key.endswith("Overall.Peak_level"):
                    db = _db(value)
                    self.peak.append((now, db))
                    self.last_report = now
                    if self.last_sound is None:
                        self.last_sound = now           # counting silence starts at the first report
                    if db is not None and db > SILENT_DB:
                        self.last_sound = now
                elif key.endswith("Overall.RMS_level"):
                    self.rms.append((now, _db(value)))
            self.peak = [p for p in self.peak if now - p[0] <= WINDOW_S]
            self.rms = [p for p in self.rms if now - p[0] <= WINDOW_S]

    def latest(self, now: float) -> dict | None:
        with self.lock:
            if self.last_report is None or now - self.last_report > STALE_S:
                return None
            peaks = [db for t, db in self.peak if db is not None and now - t <= WINDOW_S]
            rms = [db for t, db in self.rms if db is not None and now - t <= WINDOW_S]
            return {"peak_db": round(max(peaks), 1) if peaks else None,
                    "rms_db": round(max(rms), 1) if rms else None}

    def silent_for(self, now: float) -> float:
        with self.lock:
            if self.last_sound is None or self.last_report is None or now - self.last_report > STALE_S:
                return 0.0
            return now - self.last_sound
