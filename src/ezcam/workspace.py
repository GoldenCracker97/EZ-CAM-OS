"""The Workspace: shrink and join recordings into one file each, on the box.

The page edits a queue (/data/workspace/queue.json); ezcam-workspace.service runs it. Shrinking
uses the graphics chip, so the stream is stopped while a shrink job runs (the user confirmed a
warning first) and always brought back afterwards. Joining only copies, and never stops the
stream. Queued pieces are hard-linked into /data/workspace/sources/<job>/ so the normal clean-up
can't take them away before their job runs.

Pieces are MediaMTX fMP4 files; FFmpeg's concat demuxer joins them, and a trim is applied with
-ss/-to after the input (exact cuts when re-encoding, nearest keyframe when copying).
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import secrets
import time
from pathlib import Path

from .paths import RENDER_NODE, WORKSPACE_BUSY
from .state import read_json, write_json_atomic

PRESETS = {
    "smaller": {"label": "Smaller", "resolution": "1080p60", "codec": "hevc", "mbps": 6},
    "archive": {"label": "Archive", "resolution": "720p30", "codec": "hevc", "mbps": 2.5},
    "plays-anywhere": {"label": "Plays anywhere", "resolution": "720p30", "codec": "h264", "mbps": 4},
    "join": {"label": "Join only", "resolution": None, "codec": None, "mbps": None},
}
RESOLUTIONS = {"1080p60": (1080, None), "1080p30": (1080, 30), "720p30": (720, 30), "480p30": (480, 30)}
MBPS_RANGE = {"1080p60": (1, 20), "1080p30": (1, 12), "720p30": (0.5, 8), "480p30": (0.3, 4)}
AUDIO_MBPS = 0.16                        # the recordings' AAC sound, copied as it is


def busy() -> dict | None:
    """The mark left while a shrink job has the stream stopped, or None."""
    if not WORKSPACE_BUSY.exists():
        return None
    return read_json(WORKSPACE_BUSY, {}) or {"job": None}


def set_busy(info: dict) -> None:
    write_json_atomic(WORKSPACE_BUSY, info)


def clear_busy() -> None:
    WORKSPACE_BUSY.unlink(missing_ok=True)


def is_join(settings: dict) -> bool:
    return settings.get("preset") == "join"


def validate_settings(s: dict) -> str | None:
    """An error to show, or None when the settings can be queued."""
    preset = s.get("preset")
    if preset not in PRESETS and preset != "custom":
        return "Pick a preset."
    if is_join(s):
        return None
    if s.get("resolution") not in RESOLUTIONS:
        return "Pick a resolution."
    if s.get("codec") not in ("hevc", "h264"):
        return "Pick HEVC or H.264."
    low, high = MBPS_RANGE[s["resolution"]]
    try:
        mbps = float(s.get("mbps"))
    except (TypeError, ValueError):
        return "Set the quality."
    if not low <= mbps <= high:
        return f"Quality must be {low:g} to {high:g} Mbps at this resolution."
    return None


def estimate_bytes(settings: dict, seconds: float, source_bytes_per_s: float) -> int:
    if is_join(settings):
        return int(source_bytes_per_s * seconds)
    return int((float(settings["mbps"]) + AUDIO_MBPS) * 1_000_000 / 8 * seconds)


def preset_slug(settings: dict) -> str:
    preset = settings.get("preset")
    return {"join": "join"}.get(preset, preset if preset in PRESETS else "custom")


def output_name(start_ts: float, seconds: float, preset_slug: str, taken: set[str]) -> str:
    start, end = time.localtime(start_ts), time.localtime(start_ts + seconds)
    base = f"{time.strftime('%Y-%m-%d_%H%M', start)}-{time.strftime('%H%M', end)}_{preset_slug}"
    name, n = f"{base}.mp4", 2
    while name in taken:
        name, n = f"{base}-{n}.mp4", n + 1
    return name


class Queue:
    """The job list, shared by the page and the job service; locked while either changes it."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> list[dict]:
        jobs = read_json(self.path, {}).get("jobs")
        return jobs if isinstance(jobs, list) else []

    def save(self, jobs: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"jobs": jobs}, indent=1))
        os.replace(tmp, self.path)

    @contextlib.contextmanager
    def locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path.with_suffix(".lock"), "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)


def _new_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)


def add_job(queue: Queue, sources_root: Path, recordings_dir: Path, stream: dict, trim: tuple[float, float],
            settings: dict, delete_originals: bool) -> dict:
    """Queue a job and protect its pieces with hard links (no copy, no extra space)."""
    job_id = _new_id()
    folder = Path(sources_root) / job_id
    folder.mkdir(parents=True, exist_ok=True)
    for name in stream["pieces"]:
        os.link(Path(recordings_dir) / name, folder / name)
    start, end = float(trim[0]), float(trim[1])
    rate = stream["size"] / stream["seconds"] if stream.get("seconds") else 0
    job = {"id": job_id, "stream_id": stream["id"], "stream_start_ts": stream["start_ts"],
           "pieces": list(stream["pieces"]), "trim": [start, end], "settings": dict(settings),
           "delete_originals": bool(delete_originals), "state": "waiting", "percent": 0, "left_s": None,
           "error": None, "output": None, "size": None,
           "estimate_bytes": estimate_bytes(settings, end - start, rate)}
    with queue.locked():
        jobs = queue.load()
        jobs.append(job)
        queue.save(jobs)
    return job


REMOVABLE = ("waiting", "done", "failed", "cancelled", "interrupted")


def remove_links(sources_root: Path, job_id: str) -> None:
    folder = Path(sources_root) / job_id
    if folder.is_dir():
        for p in folder.iterdir():
            p.unlink(missing_ok=True)
        folder.rmdir()


def remove_job(queue: Queue, sources_root: Path, job_id: str) -> bool:
    with queue.locked():
        jobs = queue.load()
        job = next((j for j in jobs if j["id"] == job_id), None)
        if job is None or job["state"] not in REMOVABLE:
            return False
        queue.save([j for j in jobs if j["id"] != job_id])
    remove_links(sources_root, job_id)
    return True


def _num(x: float) -> str:
    return f"{x:g}"


def build_command(job: dict, list_path: Path, out_path: Path, recorded_height: int) -> list[str]:
    s, (start, end) = job["settings"], job["trim"]
    trim = ["-ss", _num(start), "-to", _num(end)]
    tail = ["-movflags", "+faststart", "-progress", "pipe:1", "-f", "mp4", str(out_path)]
    if is_join(s):
        return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-f", "concat", "-safe", "0", "-i", str(list_path), *trim, "-map", "0", "-c", "copy", *tail]
    height, fps = RESOLUTIONS[s["resolution"]]
    filters = []
    if height != recorded_height:
        filters.append(f"scale_vaapi=w=-2:h={height}")
    if fps:
        filters.append(f"fps={fps}")
    rate = float(s["mbps"])
    gop = str(2 * (fps or 60))
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
           "-init_hw_device", f"vaapi=va:{RENDER_NODE}", "-hwaccel", "vaapi", "-hwaccel_device", "va",
           "-hwaccel_output_format", "vaapi",
           "-f", "concat", "-safe", "0", "-i", str(list_path), *trim, "-map", "0:v:0", "-map", "0:a:0?"]
    if filters:
        cmd += ["-vf", ",".join(filters)]
    return cmd + ["-c:v", f"{s['codec']}_vaapi", "-rc_mode", "CBR", "-b:v", f"{_num(rate)}M",
                  "-maxrate", f"{_num(rate)}M", "-bufsize", f"{_num(rate * 2)}M", "-g", gop,
                  "-c:a", "copy", *tail]


def parse_progress(line: str, total_s: float) -> float | None:
    """Percent done from one line of FFmpeg's -progress output, or None."""
    if not line.startswith("out_time_us=") or total_s <= 0:
        return None
    try:
        done = int(line.split("=", 1)[1]) / 1_000_000
    except ValueError:
        return None
    return round(max(0.0, min(100.0, done * 100 / total_s)), 1)
