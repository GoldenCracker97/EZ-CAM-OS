"""Backup recordings: the stream kept on the box's drive, so nothing is lost if the network fails.

The stream server writes the files (see mediamtx.render_config) and deletes them after the
keep time. This module decides when to record, keeps space free, and lists the files and the
drive's use for the page.
"""
from __future__ import annotations

import os
import re
import shutil
import time
from pathlib import Path

from .config import Config

RECORDINGS_DIR = Path("/data/recordings/camera")   # the stream server adds the stream name
_NAME = re.compile(r"^(\d{4})-(\d\d)-(\d\d)_(\d\d)-(\d\d)-(\d\d)-\d+\.(mp4|ts)$")
FREE_SHARE = 0.10            # always leave a tenth of the data partition free
CURRENT_S = 15               # a file written to this recently is the one being recorded
LIGHT_S = 6                  # the recording light goes out this long after the last write (one comes every second)
START_S = 90                 # wanting to record for longer than this without a file is a problem


def want_recording(cfg: Config, viewer: bool, data_ok: bool, live: bool | None = None) -> bool:
    """Record now? Only onto the data partition; by default only while Streamlabs or OBS watches,
    or, when the box knows whether you're live (live detection), only while you're live."""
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


def _start_ts(name: str) -> float:
    y, mo, d, h, mi, s = _NAME.match(name).groups()[:6]
    return time.mktime((int(y), int(mo), int(d), int(h), int(mi), int(s), 0, 0, -1))


def _overlaps(start: float, end: float, periods) -> bool:
    return any(start <= (e if e is not None else float("inf")) and end >= s for s, e in periods)


def list_recordings(folder: Path = RECORDINGS_DIR, now: float | None = None, periods=()) -> list[dict]:
    """Newest first: name, start time, size, whether it is still being written, and whether it
    overlaps a time you were live (live detection's periods)."""
    now = time.time() if now is None else now
    out = []
    files = _files(folder)
    for i, p in enumerate(files):
        try:
            st = p.stat()
        except OSError:                              # deleted while this list is made
            continue
        y, mo, d, h, mi, s = _NAME.match(p.name).groups()[:6]
        start_ts = _start_ts(p.name)
        out.append({"name": p.name, "start": f"{y}-{mo}-{d} {h}:{mi}:{s}", "size": st.st_size,
                    "start_ts": start_ts, "end": st.st_mtime, "live": _overlaps(start_ts, st.st_mtime, periods),
                    "current": i == len(files) - 1 and now - st.st_mtime < CURRENT_S})
    return list(reversed(out))


def recording_since(folder: Path = RECORDINGS_DIR, now: float | None = None, cache: dict | None = None) -> float | None:
    """When the recording that is being written right now began, over back-to-back pieces; None
    when nothing is being written. Asked every few seconds: `cache` remembers the answer for a
    piece, so only the newest file is looked at."""
    now = time.time() if now is None else now
    cache = {} if cache is None else cache
    try:
        names = [n for n in os.listdir(folder) if _NAME.match(n)]
        newest = max(names, default=None)
        if newest is None or now - os.stat(folder / newest).st_mtime >= LIGHT_S:
            return None
        if cache.get("name") != newest:
            since = _start_ts(newest)
            for name in sorted(names, reverse=True)[1:]:
                if since - os.stat(folder / name).st_mtime > 30:
                    break
                since = _start_ts(name)
            cache.update(name=newest, since=since)
    except OSError:                                  # deleted between the list and the look
        return None
    return cache["since"]


def recording_light(cfg: Config, since: float | None, streaming: bool, viewer: bool, live: bool | None,
                    wanted_s: float, now: float | None = None) -> dict:
    """The page's recording light: is the box recording, for how long, and if not, why not.
    `wanted_s`: how long the box should have been recording by now."""
    now = time.time() if now is None else now
    on = since is not None and streaming                 # without a stream nothing is written, whatever the file's age
    light = {"on": on, "for_s": None, "problem": False, "text": "Recording"}
    if on:
        light["for_s"] = max(0, round(now - since))
    elif not cfg.recording:
        light["text"] = "Not recording. It's turned off under Settings, Recording."
    elif not streaming:
        light["text"] = "Not recording: there is no stream to record."
    elif want_recording(cfg, viewer, True, live):
        light["problem"] = wanted_s > START_S
        light["text"] = ("Not recording, although it should be. Check the space on the Recordings tab."
                         if light["problem"] else "Starting to record…")
    elif live is not None and cfg.live_detection != "off" and cfg.live_record_only:
        light["text"] = "Not recording. Starts when you're live."
    else:
        light["text"] = "Not recording. Starts when Streamlabs or OBS connects."
    return light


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
                    "size": sum(i["size"] for i in run), "pieces": [i["name"] for i in run],
                    "live": any(i.get("live") for i in run)})
    return list(reversed(out))


def cleanup(folder: Path = RECORDINGS_DIR, max_gb: int = 0, disk=shutil.disk_usage, keep_hours: int = 0,
            now: float | None = None, live_periods=(), live_keep_days: int = 0, deleted_live: list | None = None,
            deleted_old: list | None = None) -> int:
    """Delete recordings older than keep_hours (those made while you were live: older than
    live_keep_days), then the oldest until they fit `max_gb` (0: no cap) and a tenth of the
    partition is free; space wins over live. Never the newest file, nor one written to just now:
    after the clock was set right, the one being recorded can have an old name.
    Returns how many; names of live recordings deleted for space go into `deleted_live`, names of
    those past their keep time into `deleted_old`."""
    now = time.time() if now is None else now

    def being_written(p: Path) -> bool:
        try:
            return abs(now - p.stat().st_mtime) < 60
        except OSError:
            return False

    files = [p for p in _files(folder)[:-1] if not being_written(p)]
    removed = 0

    def is_live(p: Path) -> bool:
        return bool(live_periods) and _overlaps(_start_ts(p.name), p.stat().st_mtime, live_periods)

    if keep_hours:
        for p in list(files):
            try:
                limit = live_keep_days * 86400 if live_keep_days and is_live(p) else keep_hours * 3600
                if now - p.stat().st_mtime > limit:
                    p.unlink(missing_ok=True)
                    files.remove(p)
                    removed += 1
                    if deleted_old is not None:
                        deleted_old.append(p.name)
            except OSError:
                pass
    for p in files:
        total, _used, free = disk(folder)
        over_cap = max_gb and sum(f.stat().st_size for f in _files(folder)) > max_gb * 1e9
        if not over_cap and free >= FREE_SHARE * total:
            break
        try:
            if not over_cap and p.stat().st_nlink > 1:
                continue                         # the Workspace queue holds it too: deleting it here frees nothing
            if deleted_live is not None and is_live(p):
                deleted_live.append(p.name)
            p.unlink(missing_ok=True)
            removed += 1
        except OSError:
            break
    return removed


def disk_usage(folder: Path = RECORDINGS_DIR, disk=shutil.disk_usage) -> dict:
    """The data partition's space and how much of it the recordings use, in bytes."""
    there = next((f for f in (folder, *folder.parents) if f.exists()), folder)      # made with the first recording
    try:
        total, used, free = disk(there)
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
