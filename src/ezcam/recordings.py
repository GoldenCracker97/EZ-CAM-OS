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


def want_recording(cfg: Config, viewer: bool, data_ok: bool, live: bool | None = None) -> bool:
    """Record now? Only onto the data partition; by default only while Streamlabs or OBS watches,
    or, when the box knows whether she is live (live detection), only while she is live."""
    if not cfg.recording or not data_ok:
        return False
    if cfg.recording_mode == "always":
        return True
    if live is not None and cfg.live_detection != "off" and cfg.live_record_only:
        return live
    return viewer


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
        start_ts = time.mktime((int(y), int(mo), int(d), int(h), int(mi), int(s), 0, 0, -1))
        out.append({"name": p.name, "start": f"{y}-{mo}-{d} {h}:{mi}:{s}", "size": st.st_size,
                    "start_ts": start_ts, "end": st.st_mtime,
                    "current": i == len(files) - 1 and now - st.st_mtime < CURRENT_S})
    return list(reversed(out))


def group_streams(items: list[dict], gap_s: float = 30) -> list[dict]:
    """Runs of back-to-back pieces (from list_recordings), newest first. A piece that starts more
    than gap_s after the previous one's last write begins a new stream. The stream still being
    recorded is left out: it isn't finished."""
    runs: list[list[dict]] = []
    for item in sorted(items, key=lambda i: i["start_ts"]):
        if runs and item["start_ts"] - runs[-1][-1]["end"] <= gap_s:
            runs[-1].append(item)
        else:
            runs.append([item])
    out = []
    for run in runs:
        if any(i.get("current") for i in run):
            continue
        first, last = run[0], run[-1]
        out.append({"id": first["name"].rsplit(".", 1)[0], "start": first["start"], "start_ts": first["start_ts"],
                    "end_ts": last["end"], "seconds": round(last["end"] - first["start_ts"]),
                    "size": sum(i["size"] for i in run), "pieces": [i["name"] for i in run]})
    return list(reversed(out))


def cleanup(folder: Path = RECORDINGS_DIR, max_gb: int = 0, disk=shutil.disk_usage, keep_hours: int = 0,
            now: float | None = None) -> int:
    """Delete recordings older than keep_hours, then the oldest until they fit `max_gb` (0: no
    cap) and a tenth of the partition is free. Never the newest file, which may still be written.
    Returns how many."""
    now = time.time() if now is None else now
    files = _files(folder)[:-1]
    removed = 0
    if keep_hours:
        for p in list(files):
            try:
                if now - p.stat().st_mtime > keep_hours * 3600:
                    p.unlink(missing_ok=True)
                    files.remove(p)
                    removed += 1
            except OSError:
                pass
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


AUDIO_MBPS = 0.16      # the stream's AAC sound


def estimate(disk: dict, cfg: Config) -> dict:
    """Space recordings can use, and about how many hours that holds at the current bitrate.

    They may use their own space plus the free space, less the tenth of the partition always
    kept free, and no more than recording_max_gb when that is set.
    """
    total, free, rec = disk.get("total", 0), disk.get("free", 0), disk.get("recordings", 0)
    available = max(0, int(rec + free - FREE_SHARE * total)) if total else 0
    if cfg.recording_max_gb:
        available = min(available, cfg.recording_max_gb * 1_000_000_000)
    per_hour = int((cfg.video_bitrate_mbps + AUDIO_MBPS) * 1_000_000 / 8 * 3600)
    # Whole pieces are deleted, so up to one more piece than the keep time stays on the box.
    keep = cfg.recording_keep_hours * per_hour + per_hour * cfg.recording_file_minutes // 60
    return {"available_bytes": available, "bytes_per_hour": per_hour,
            "hours": round(available / per_hour, 1) if per_hour else 0.0,
            "keep_needs_bytes": keep, "fits": bool(available) and keep <= available}
