"""Stream health: notice stutter and say what the box was doing at the time.

FFmpeg sends a short progress report every few seconds (see pipeline.py) with
how many frames it has encoded, repeated and dropped. The watchdog feeds those
reports to HealthMonitor, which writes a log line when the picture stutters and
a summary every five minutes.
"""
from __future__ import annotations

import select
import socket
import time
from pathlib import Path

PROGRESS_HOST = "127.0.0.1"
PROGRESS_PORT = 9998
PROGRESS_PERIOD_S = 5        # stutter is judged over this long
# FFmpeg (7) looks for the stop signal only when it reports: at 5 s, every restart of the stream kept
# viewers waiting up to 5 s longer.
FFMPEG_REPORT_S = 0.5


def parse_progress(text: str) -> dict | None:
    fields = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    try:
        report = {"frame": int(fields["frame"]), "dup": int(fields["dup_frames"]), "drop": int(fields["drop_frames"])}
    except (KeyError, ValueError):
        return None
    out = fields.get("out_time_us", "")              # how much video there is so far; "N/A" at first
    return dict(report, out_s=int(out) / 1_000_000 if out.isdigit() else None)


class Behind:
    """How far the stream has fallen behind real time.

    FFmpeg fills what the camera could not deliver with repeated pictures and encodes those too. On a box
    that is a little too slow, every second of video therefore takes longer than a second, and viewers see
    the past: at 55 of 60 pictures a second, 5 minutes of it after an hour. The camera's time stamps
    and `now` come from the same clock, so in step the difference between them stays as it is."""

    def __init__(self):
        self.best: float | None = None           # the smallest difference of this stream: in step
        self.frame = 0
        self.now: float | None = None            # the answer so far

    def feed(self, now: float, report: dict) -> float | None:
        if report["frame"] == self.frame:
            return self.now                      # no new picture: the camera is dark, which is no news about the box
        if report["frame"] < self.frame:
            self.best = None                     # a new stream
        self.frame, self.now = report["frame"], None
        if report.get("out_s") is not None:
            late = now - report["out_s"]
            self.best = late if self.best is None else min(self.best, late)
            self.now = late - self.best
        return self.now


class ProgressListener:
    """Receives FFmpeg's progress reports on a local UDP port."""

    def __init__(self, port: int = PROGRESS_PORT, every: float = PROGRESS_PERIOD_S):
        self.every = every                           # FFmpeg reports more often than is of use here
        self.last: tuple[float, dict] | None = None
        self.newest: tuple[float, dict] | None = None
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((PROGRESS_HOST, port))
        self.sock.setblocking(False)
        self.port = self.sock.getsockname()[1]

    def wait(self, timeout: float) -> tuple[float, dict] | None:
        """Wait up to `timeout` seconds; returns (arrival time, newest report) or None. One report every
        `every` seconds, and the first of a restarted FFmpeg (it counts from zero again) at once."""
        end = time.monotonic() + timeout
        while True:
            got = self._receive(max(0.0, end - time.monotonic()))
            if got and (self.last is None or got[0] - self.last[0] > self.every - FFMPEG_REPORT_S / 2
                        or got[1]["frame"] < self.last[1]["frame"]):
                self.last = got
                return got
            if time.monotonic() >= end:
                return None

    def frames(self, now: float | None = None, fresh_s: float = 5) -> int | None:
        """How many frames FFmpeg has sent so far; None unless it reported just now. It also reports
        while it waits for a camera that hangs: then the count stays the same."""
        now = time.monotonic() if now is None else now
        return self.newest[1]["frame"] if self.newest and now - self.newest[0] < fresh_s else None

    def _receive(self, timeout: float) -> tuple[float, dict] | None:
        newest = None
        ready, _, _ = select.select([self.sock], [], [], timeout)
        while ready:
            try:
                data = self.sock.recv(65535)
            except BlockingIOError:
                break
            report = parse_progress(data.decode(errors="replace"))
            if report is not None:
                newest = self.newest = (time.monotonic(), report)
            ready, _, _ = select.select([self.sock], [], [], 0)
        return newest

    def close(self) -> None:
        self.sock.close()


# ---------- what the box was doing ----------

def read_cpu_times(text: str) -> tuple[int, int] | None:
    """(busy, total) from the first line of /proc/stat."""
    first = text.splitlines()[0].split() if text.strip() else []
    if len(first) < 6 or first[0] != "cpu":
        return None
    try:
        values = [int(v) for v in first[1:9]]
    except ValueError:
        return None
    idle = values[3] + (values[4] if len(values) > 4 else 0)   # idle + waiting for the disk
    return sum(values) - idle, sum(values)


def cpu_percent(before, after) -> float | None:
    if not before or not after or after[1] <= before[1]:
        return None
    return round(100.0 * (after[0] - before[0]) / (after[1] - before[1]), 1)


def wifi_level_dbm(text: str) -> int | None:
    """Signal level of the first interface in /proc/net/wireless."""
    for line in text.splitlines()[2:]:
        parts = line.split()
        if len(parts) >= 4 and parts[0].endswith(":"):
            try:
                return int(float(parts[3]))
            except ValueError:
                return None
    return None


def mem_used_mb(text: str) -> tuple[int, int] | None:
    """(used, total) in MB from /proc/meminfo; used is what programs could not get back."""
    fields = {}
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        fields[name] = rest.split()[0] if rest.split() else ""
    try:
        total, available = int(fields["MemTotal"]), int(fields["MemAvailable"])
    except (KeyError, ValueError):
        return None
    return (total - available) // 1024, total // 1024


def max_temp_c(root: Path = Path("/sys/class/thermal")) -> float | None:
    temps = []
    for zone in Path(root).glob("thermal_zone*/temp"):
        try:
            temps.append(int(zone.read_text().strip()) / 1000)
        except (OSError, ValueError):
            continue
    return max(temps) if temps else None


def _context(cpu, temp, wifi, cpu_peak=None) -> str:
    parts = []
    if cpu is not None:
        parts.append(f"CPU {cpu:.0f}%" + (f" (peak {cpu_peak:.0f}%)" if cpu_peak is not None else ""))
    if temp is not None:
        parts.append(f"{temp:.0f}°C")
    if wifi is not None:
        parts.append(f"WiFi {wifi} dBm")
    return "".join(", " + p for p in parts)


# ---------- the monitor ----------

# Less than this share of repeated frames is no stutter worth an alert. A webcam that was off for hours
# runs about 4% short for its first quarter of an hour (a BRIO: 57.5 of 60 fps), hardly to be seen.
STUTTER_SHARE = 0.05


def uneven(repeated: int, dropped: int) -> bool:
    """Frames came at the wrong moments: some had to be repeated and others dropped. Only repeated
    ones mean that the camera delivers too few."""
    return dropped > 0 and 2 * dropped >= repeated


class HealthMonitor:
    def __init__(self, warmup_s: float = 10, repeat_s: float = 60, calm_s: float = 15, summary_s: float = 300):
        self.warmup_s = warmup_s      # FFmpeg always repeats a few frames while it starts
        self.repeat_s = repeat_s      # a long stutter is logged this often
        self.calm_s = calm_s          # smooth for this long = the stutter is over
        self.summary_s = summary_s
        self.reset()

    def reset(self) -> None:
        """Forget everything (no reports for a while: the stream stopped)."""
        self._rebaseline()
        self.sum_start: float | None = None
        self._clear_summary()

    def new_stream(self) -> None:
        """The next report comes from another FFmpeg. Its count alone doesn't tell: after a very short
        stream, the next one can have more pictures at its first report."""
        self._rebaseline()

    def _rebaseline(self) -> None:
        self.latest: dict | None = None       # the newest interval, for the status page
        self.prev: tuple[float, dict] | None = None
        self.started: float | None = None
        self._clear_episode()

    def _clear_episode(self) -> None:
        self.in_stutter = False
        self.calm = 0.0
        self.last_log = 0.0
        self.pend = [0, 0, 0.0]       # repeated, dropped, seconds since the last line
        self.total = [0, 0, 0.0]      # the same for the whole stutter

    def _clear_summary(self) -> None:
        self.sum = {"dt": 0.0, "camera_frames": 0, "dup": 0, "drop": 0, "cpu": 0.0, "cpu_n": 0, "cpu_peak": None}

    def feed(self, now: float, report: dict, expected_fps=None, cpu=None, temp=None, wifi=None) -> list[str]:
        """Take one progress report; returns the lines to log."""
        if self.prev is None or report["frame"] < self.prev[1]["frame"]:
            self._rebaseline()                       # first report, or FFmpeg was restarted
            self.prev, self.started = (now, report), now
            if self.sum_start is None:
                self.sum_start = now
            return []
        then, last = self.prev
        self.prev = (now, report)
        dt = now - then
        if dt <= 0:
            return []
        frames, dup, drop = (report[k] - last[k] for k in ("frame", "dup", "drop"))
        camera_frames = frames - dup + drop

        s = self.sum
        s["dt"] += dt
        s["camera_frames"] += camera_frames
        s["dup"] += dup
        s["drop"] += drop
        if cpu is not None:
            s["cpu"] += cpu
            s["cpu_n"] += 1
            s["cpu_peak"] = cpu if s["cpu_peak"] is None else max(s["cpu_peak"], cpu)

        out = []
        if now - self.started >= self.warmup_s:
            out += self._judge(now, dt, frames, dup, drop, camera_frames, expected_fps, cpu, temp, wifi)
        if dt >= 1:                                   # shorter than that is too little to measure a rate
            self.latest = {"camera_fps": round(camera_frames / dt, 1), "encode_fps": round(frames / dt, 1),
                           "repeated": dup, "dropped": drop, "seconds": round(dt), "stutter": self.in_stutter}
        if now - self.sum_start >= self.summary_s:
            avg_cpu = s["cpu"] / s["cpu_n"] if s["cpu_n"] else None
            out.append(f"Stream health, last {round(s['dt'] / 60)} min: camera {s['camera_frames'] / s['dt']:.1f} fps, "
                       f"{s['dup']} frames repeated, {s['drop']} dropped" + _context(avg_cpu, temp, wifi, s["cpu_peak"]))
            self.sum_start = now
            self._clear_summary()
        return out

    def _judge(self, now, dt, frames, dup, drop, camera_frames, expected_fps, cpu, temp, wifi) -> list[str]:
        if not frames and not dup and not drop:
            return []                                 # no picture at all: the watchdog restarts the stream and says so
        limit = max(5, round(STUTTER_SHARE * expected_fps * dt)) if expected_fps else 5
        slow_encode = bool(expected_fps) and frames / dt < 0.9 * expected_fps
        bad = dup >= limit or drop >= limit or slow_encode
        if not bad:
            if not self.in_stutter:
                return []
            self.calm += dt
            if self.calm < self.calm_s:
                return []
            line = (f"Stream is smooth again: the stutter lasted about {round(self.total[2])}s "
                    f"({self.total[0]} frames repeated, {self.total[1]} dropped)")
            self._clear_episode()
            return [line]

        self.calm = 0.0
        for counts in (self.pend, self.total):
            counts[0] += dup
            counts[1] += drop
            counts[2] += dt
        why = ""
        if expected_fps:
            if slow_encode:
                why = f" (the box encoded {frames / dt:.1f} of {expected_fps:g} fps)"
            elif not uneven(dup, drop):
                why = f" (camera delivered {camera_frames / dt:.1f} of {expected_fps:g} fps)"
            else:       # the right number of frames, at the wrong moments
                why = f" (frames arrived unevenly; the camera delivered {camera_frames / dt:.1f} of {expected_fps:g} fps)"
        if not self.in_stutter:
            self.in_stutter = True
            line = f"Stutter: {dup} frames repeated, {drop} dropped in {round(dt)}s" + why
        elif now - self.last_log >= self.repeat_s:
            line = (f"Stutter continues: {self.pend[0]} frames repeated, {self.pend[1]} dropped "
                    f"in the last {round(self.pend[2])}s" + why)
        else:
            return []
        self.last_log = now
        self.pend = [0, 0, 0.0]
        return [line + _context(cpu, temp, wifi)]
