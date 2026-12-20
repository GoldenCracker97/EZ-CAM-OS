"""Backup recordings: the stream kept on the box's drive, so nothing is lost if the network fails.

The stream server writes the files (see mediamtx.render_config) and deletes them after the
keep time. This module decides when to record, keeps space free, and lists the files and the
drive's use for the page.
"""
from __future__ import annotations

import re
import shutil
import time
from pathlib import Path

from .config import Config

RECORDINGS_DIR = Path("/data/recordings/camera")   # the stream server adds the stream name
_NAME = re.compile(r"^(\d{4})-(\d\d)-(\d\d)_(\d\d)-(\d\d)-(\d\d)-\d+\.(mp4|ts)$")
FREE_SHARE = 0.10            # always leave a tenth of the data partition free
CURRENT_S = 15               # a file written to this recently is the one being recorded


def want_recording(cfg: Config, viewer: bool, data_ok: bool) -> bool:
    """Record now? Only onto the data partition; by default only while Streamlabs or OBS watches."""
    if not cfg.recording or not data_ok:
        return False
    return cfg.recording_mode == "always" or viewer


def _files(folder: Path) -> list[Path]:
    try:
        return sorted((p for p in folder.iterdir() if _NAME.match(p.name) and p.is_file()), key=lambda p: p.name)
    except OSError:
        return []


def list_recordings(folder: Path = RECORDINGS_DIR, now: float | None = None) -> list[dict]:
    """Newest first: name, start time, size, and whether it is still being written."""
    now = time.time() if now is None else now
    out = []
    files = _files(folder)
    for i, p in enumerate(files):
        st = p.stat()
        y, mo, d, h, mi, s = _NAME.match(p.name).groups()[:6]
        out.append({"name": p.name, "start": f"{y}-{mo}-{d} {h}:{mi}:{s}", "size": st.st_size,
                    "current": i == len(files) - 1 and now - st.st_mtime < CURRENT_S})
    return list(reversed(out))


def cleanup(folder: Path = RECORDINGS_DIR, max_gb: int = 0, disk=shutil.disk_usage) -> int:
    """Delete the oldest recordings until they fit `max_gb` (0: no cap) and a tenth of the
    partition is free. Never the newest file, which may still be written. Returns how many."""
    files = _files(folder)[:-1]
    removed = 0
    for p in files:
        total, _used, free = disk(folder)
        over_cap = max_gb and sum(f.stat().st_size for f in _files(folder)) > max_gb * 1e9
        if not over_cap and free >= FREE_SHARE * total:
            break
        try:
            p.unlink(missing_ok=True)
            removed += 1
        except OSError:
            break
    return removed


def disk_usage(folder: Path = RECORDINGS_DIR, disk=shutil.disk_usage) -> dict:
    """The data partition's space and how much of it the recordings use, in bytes."""
    try:
        total, used, free = disk(folder if folder.exists() else folder.parent)
    except OSError:
        total = used = free = 0
    size = 0
    for p in _files(folder):
        try:
            size += p.stat().st_size
        except OSError:
            pass
    return {"total": int(total), "used": int(used), "free": int(free), "recordings": size}
