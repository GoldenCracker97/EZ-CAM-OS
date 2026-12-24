"""Parse v4l2-ctl output and choose the best capture mode."""
from __future__ import annotations

import re
from dataclasses import dataclass

RAW_FORMATS = ("NV12", "YUYV")
KNOWN_FORMATS = RAW_FORMATS + ("MJPG",)
MAX_W, MAX_H, MAX_AUTO_FPS = 1920, 1080, 60.0

_FMT_RE = re.compile(r"\[\d+\]:\s*'(\w+)'")
_SIZE_RE = re.compile(r"Size:\s*\w+\s+(\d+)x(\d+)")
_FPS_RE = re.compile(r"\(([\d.]+)\s*fps\)")
_FPS_RANGE_RE = re.compile(r"\(([\d.]+)-([\d.]+)\s*fps\)")      # some cameras name a range, not a list
USUAL_FPS = (60.0, 50.0, 30.0, 25.0, 24.0, 15.0)


@dataclass(frozen=True)
class Mode:
    pixfmt: str
    width: int
    height: int
    fps: float


def parse_formats(text: str) -> list[Mode]:
    modes: list[Mode] = []
    fmt = None
    size = None
    for line in text.splitlines():
        if m := _FMT_RE.search(line):
            fmt, size = m.group(1), None
        elif m := _SIZE_RE.search(line):
            size = (int(m.group(1)), int(m.group(2)))
        elif (m := _FPS_RE.search(line)) and fmt and size:
            modes.append(Mode(fmt, size[0], size[1], round(float(m.group(1)), 3)))
        elif (m := _FPS_RANGE_RE.search(line)) and fmt and size:
            low, high = sorted((float(m.group(1)), float(m.group(2))))
            modes += [Mode(fmt, size[0], size[1], fps) for fps in sorted({*USUAL_FPS, round(high, 3)}) if low <= fps <= high]
    return modes


def parse_interlaced(text: str) -> bool:
    for line in text.splitlines():
        if line.strip().startswith("Field"):
            value = line.split(":", 1)[1].strip()
            return value.lower() != "none"
    return False


def choose_mode(modes: list[Mode], framerate: int | None) -> Mode | None:
    known = [m for m in modes if m.pixfmt in KNOWN_FORMATS]
    if not known:
        return None
    usable = [m for m in known if m.width <= MAX_W and m.height <= MAX_H]
    if usable:
        best_pixels = max(m.width * m.height for m in usable)
    else:  # e.g. a 4K HDMI input: take the smallest larger mode; the stream is scaled down
        usable = known
        best_pixels = min(m.width * m.height for m in usable)
    at_size = [m for m in usable if m.width * m.height == best_pixels]
    fps_values = sorted({m.fps for m in at_size})
    limit = float(framerate) if framerate is not None else MAX_AUTO_FPS
    under = [f for f in fps_values if f <= limit]
    target = max(under) if under else min(fps_values)
    candidates = [m for m in at_size if m.fps == target]
    for fmt in KNOWN_FORMATS:  # NV12, YUYV, then MJPG
        for m in candidates:
            if m.pixfmt == fmt:
                return m
    return None
