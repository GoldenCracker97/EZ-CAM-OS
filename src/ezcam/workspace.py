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
import re
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path

from .paths import RENDER_NODE, WORKSPACE_BUSY
from .state import fsync_dir, read_json, write_json_atomic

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


def _sound(job) -> bool:
    """A job as add_job writes it. A damaged queue file must stop neither the queue nor the page."""
    def number(x) -> bool:
        return isinstance(x, (int, float)) and not isinstance(x, bool)

    return (isinstance(job, dict) and isinstance(job.get("id"), str) and isinstance(job.get("state"), str)
            and isinstance(job.get("settings"), dict) and isinstance(job["settings"].get("preset"), str)
            and validate_settings(job["settings"]) is None
            and isinstance(job.get("pieces"), list) and all(isinstance(p, str) for p in job["pieces"])
            and isinstance(job.get("trim"), list) and len(job["trim"]) == 2 and all(map(number, job["trim"]))
            and number(job.get("stream_start_ts")) and number(job.get("estimate_bytes")))


class Queue:
    """The job list, shared by the page and the job service; locked while either changes it."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> list[dict]:
        jobs = read_json(self.path, {}).get("jobs")
        return [j for j in jobs if _sound(j)] if isinstance(jobs, list) else []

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


_ID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{4}$")


def _new_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)


def add_job(queue: Queue, sources_root: Path, recordings_dir: Path, stream: dict, trim: tuple[float, float],
            settings: dict, delete_originals: bool) -> dict:
    """Queue a job and protect its pieces with hard links (no copy, no extra space)."""
    job_id = _new_id()
    folder = Path(sources_root) / job_id
    folder.mkdir(parents=True, exist_ok=True)
    try:
        for name in stream["pieces"]:
            os.link(Path(recordings_dir) / name, folder / name)
    except FileNotFoundError:                 # the clean-up deleted a piece just now
        remove_links(sources_root, job_id)
        raise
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


def sweep_links(sources_root: Path, jobs: list[dict], now: float | None = None, min_age_s: float = 600) -> None:
    """Links of a job that is done, or that never got into the queue (the power went out while it was
    added), only hold on to the space of the recordings. A fresh folder may be a job being added."""
    keep, now = {j["id"] for j in jobs if j["state"] != "done"}, time.time() if now is None else now
    try:
        folders = [p for p in Path(sources_root).iterdir() if _ID.match(p.name) and p.name not in keep]
    except OSError:
        return
    for folder in folders:
        with contextlib.suppress(OSError):
            if now - folder.stat().st_mtime > min_age_s:
                remove_links(sources_root, folder.name)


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


# ---------- the job service (ezcam-workspace.service) ----------

FREE_SHARE = 0.10                        # the tenth of the partition always kept free


def _label(job: dict) -> str:
    return time.strftime("%b %d %H:%M stream", time.localtime(job.get("stream_start_ts") or 0))


def _settings_text(s: dict) -> str:
    if is_join(s):
        return "Join only"
    name = PRESETS.get(s.get("preset"), {}).get("label", "Custom")
    return f"{name}, {s['resolution']} {'HEVC' if s['codec'] == 'hevc' else 'H.264'}, {float(s['mbps']):g} Mbps"


def duration(seconds: float) -> str:
    h, m = divmod(round(seconds / 60), 60)
    return f"{h} h {m:02d} m" if h else f"{m} m"


def _update(queue: Queue, job_id: str, **changes) -> None:
    with queue.locked():
        jobs = queue.load()
        for j in jobs:
            if j["id"] == job_id:
                j.update(changes)
        queue.save(jobs)


def _waiting(queue: Queue) -> list[dict]:
    return [j for j in queue.load() if j["state"] == "waiting"]


def restore(env) -> None:
    """After a stop, a crash or a restart of the box: bring the stream back if a job stopped it,
    and mark a job that was cut off as interrupted (its partial file is deleted)."""
    if busy() is not None:
        clear_busy()
        env.start_stream()
    with env.queue.locked():
        jobs = env.queue.load()
        for j in jobs:
            if j["state"] == "running":
                j["state"], j["percent"], j["left_s"] = "interrupted", 0, None
                if j.get("output"):
                    (Path(env.saved_dir) / (j["output"] + ".part")).unlink(missing_ok=True)
                    j["output"] = None
        env.queue.save(jobs)
        sweep_links(env.sources_root, jobs)


def _write_out(path: Path) -> None:
    """Wait until a finished file is on the drive: until then a power cut may lose it, for up to half a minute."""
    with open(path, "rb") as f:
        os.fsync(f.fileno())


def _save_speed(env, kind: str, speed: float) -> None:
    data = read_json(env.speed_path, {})
    data[kind] = round(speed, 2)
    write_json_atomic(env.speed_path, data)


def run_queue(env) -> int:
    """Run the waiting jobs in order. The stream stops just before the first shrink job and comes
    back after the last one; a failed job doesn't stop the queue, Cancel does."""
    restore(env)
    saved = Path(env.saved_dir)
    saved.mkdir(parents=True, exist_ok=True)
    stopped, shrinks_run = False, 0
    try:
        while True:
            waiting = _waiting(env.queue)
            if not waiting:
                break
            job = waiting[0]
            shrink = not is_join(job["settings"])
            seconds = job["trim"][1] - job["trim"][0]
            needed = job["estimate_bytes"] * 1.1 + FREE_SHARE * env.total_bytes()
            if env.free_bytes() < needed:
                _update(env.queue, job["id"], state="failed", error="Not enough space")
                env.event(f"Workspace: {_label(job)} failed: Not enough space", "warning")
                continue
            if shrink and not stopped:
                total = sum(1 for j in waiting if not is_join(j["settings"]))
                set_busy({"job": job["id"], "n": 0, "total": shrinks_run + total, "percent": 0, "left_s": None})
                env.event("Stream stopped for the workspace", "warning")
                env.stop_stream()
                stopped = True
            taken = {p.name for p in saved.iterdir()} | {p.name[:-5] for p in saved.glob("*.part")}
            name = output_name(job["stream_start_ts"], seconds, preset_slug(job["settings"]), taken)
            part = saved / (name + ".part")
            folder = Path(env.sources_root) / job["id"]
            listing = folder / "list.txt"
            listing.write_text("".join(f"file '{folder / p}'\n" for p in job["pieces"]))
            _update(env.queue, job["id"], state="running", output=name, percent=0, left_s=None)
            env.event(f"Workspace: {_label(job)} started ({_settings_text(job['settings'])})")
            started, last = env.now(), [0.0]

            def progress(percent: float, job_id=job["id"], started=started) -> None:
                now = env.now()
                if now - last[0] < 1 and percent < 100:
                    return
                last[0] = now
                left = (now - started) * (100 - percent) / percent if percent > 0 else None
                _update(env.queue, job_id, percent=percent, left_s=round(left) if left is not None else None)
                mark = busy()
                if mark is not None and mark.get("job") == job_id:
                    set_busy({**mark, "percent": percent, "left_s": round(left) if left is not None else None})

            if shrink:
                shrinks_run += 1
                set_busy({**(busy() or {}), "job": job["id"], "n": shrinks_run, "percent": 0, "left_s": None})
            try:
                code, error = env.run_ffmpeg(build_command(job, listing, part, env.recorded_height()), progress)
            except KeyboardInterrupt:
                part.unlink(missing_ok=True)
                _update(env.queue, job["id"], state="cancelled", output=None, percent=0, left_s=None)
                env.event(f"Workspace: {_label(job)} cancelled", "warning")
                return 0
            elapsed = max(1e-6, env.now() - started)
            if code == 0 and part.exists():
                try:
                    _write_out(part)                 # before anything it replaces is deleted
                except OSError as e:
                    code, error = 1, str(e)
            if code == 0 and part.exists():
                part.rename(saved / name)
                fsync_dir(saved)
                size = (saved / name).stat().st_size
                _update(env.queue, job["id"], state="done", percent=100, left_s=0, size=size)
                _save_speed(env, "shrink" if shrink else "join", seconds / elapsed)
                env.event(f"Workspace: {_label(job)} done: {name} ({size / 1e9:.1f} GB, {duration(elapsed)})")
                if job.get("delete_originals"):
                    # FFmpeg also reports success when a piece could not be read and the rest is missing.
                    got = env.seconds_of(saved / name)
                    if got is not None and got >= seconds - max(5, seconds * 0.01):
                        for p in job["pieces"]:
                            (Path(env.recordings_dir) / p).unlink(missing_ok=True)
                    else:
                        env.event(f"Workspace: {name} is shorter than expected, so the original recordings were kept. "
                                  "Check it before deleting them", "warning")
                remove_links(env.sources_root, job["id"])
            else:
                part.unlink(missing_ok=True)
                _update(env.queue, job["id"], state="failed", output=None, error=error or f"FFmpeg stopped ({code})")
                env.event(f"Workspace: {_label(job)} failed: {error or code}", "warning")
            if stopped and not any(not is_join(j["settings"]) for j in _waiting(env.queue)):
                clear_busy()
                env.start_stream()
                env.event("Stream back after the workspace")
                stopped = False
    finally:
        if stopped or busy() is not None:
            clear_busy()
            env.start_stream()
            env.event("Stream back after the workspace")
    return 0


class RealEnv:
    """The box: systemd for the stream, the data partition, FFmpeg."""

    def __init__(self):
        from .paths import SAVED_DIR, WORKSPACE_DIR
        from .recordings import RECORDINGS_DIR
        self.queue = Queue(WORKSPACE_DIR / "queue.json")
        self.sources_root = WORKSPACE_DIR / "sources"
        self.saved_dir = SAVED_DIR
        self.recordings_dir = RECORDINGS_DIR
        self.speed_path = WORKSPACE_DIR / "speed.json"

    def stop_stream(self) -> None:
        subprocess.run(["systemctl", "stop", "ezcam-pipeline.service"], timeout=60)

    def start_stream(self) -> None:
        subprocess.run(["systemctl", "--no-block", "start", "ezcam-pipeline.service"], timeout=30)

    def free_bytes(self) -> int:
        return shutil.disk_usage(self.saved_dir.parent).free

    def total_bytes(self) -> int:
        return shutil.disk_usage(self.saved_dir.parent).total

    def recorded_height(self) -> int:
        """The recordings' picture height (from the newest job's first piece), 1080 if unknown."""
        jobs = _waiting(self.queue)
        if jobs:
            first = Path(self.sources_root) / jobs[0]["id"] / jobs[0]["pieces"][0]
            try:
                out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                      "stream=height", "-of", "csv=p=0", str(first)],
                                     capture_output=True, text=True, errors="replace", timeout=30).stdout.strip()
                return int(out.splitlines()[0])
            except (OSError, ValueError, IndexError, subprocess.SubprocessError):
                pass
        return 1080

    def seconds_of(self, path: Path) -> float | None:
        """How long a video is, or None when it can't be told."""
        try:
            out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                                 capture_output=True, text=True, errors="replace", timeout=60).stdout.strip()
            return float(out.splitlines()[0])
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            return None

    def now(self) -> float:
        return time.monotonic()

    def event(self, line: str, level: str = "info") -> None:
        from .events import event
        event(line, level)

    def run_ffmpeg(self, cmd: list[str], on_progress) -> tuple[int, str]:
        total = None
        if "-to" in cmd and "-ss" in cmd:
            total = float(cmd[cmd.index("-to") + 1]) - float(cmd[cmd.index("-ss") + 1])
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace")
        errors: list[str] = []
        reader = threading.Thread(target=lambda: errors.extend(proc.stderr), daemon=True)
        reader.start()
        try:
            for line in proc.stdout:
                pct = parse_progress(line.strip(), total or 0)
                if pct is not None:
                    on_progress(pct)
            code = proc.wait()
        except KeyboardInterrupt:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
            raise
        reader.join(timeout=2)
        last = next((e.strip() for e in reversed(errors) if e.strip()), "")
        return code, last


def _on_sigterm(signum, frame):
    raise KeyboardInterrupt


def main(argv: list[str] | None = None) -> int:
    import logging
    import signal
    import sys
    argv = sys.argv[1:] if argv is None else argv
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    env = RealEnv()
    if "--restore" in argv:
        restore(env)
        return 0
    signal.signal(signal.SIGTERM, _on_sigterm)        # Cancel on the page stops the service
    return run_queue(env)


if __name__ == "__main__":
    raise SystemExit(main())
