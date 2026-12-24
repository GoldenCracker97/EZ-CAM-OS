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
import re
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

from .audio import CONTROL_PORT, LEVELS_PORT, AudioLevels
from .devices import list_cameras, list_mics
from .events import event
from .health import (Behind, HealthMonitor, ProgressListener, cpu_percent, max_temp_c, mem_used_mb, read_cpu_times,
                     wifi_level_dbm)
from .config import load_saved
from .runner import clear_guards
from .twitch import TwitchControl
from .recordings import RECORDINGS_DIR, cleanup, want_recording
from .graph import PIP_FRAMES_PORT, VIDEO_CONTROL_PORT
from .control import card_command, mic_command, send
from .apply import mark_restart_asked
from .alive import ping
from .paths import (AUDIO_STATE, BRB_STATE, FPS_LIMIT, HEALTH_STATE, HEVC_SLOW, MEDIAMTX_API, NO_VIDEO, PIPELINE_STATE, SAVED_CONFIG,
                    TWITCH_CONTROL, VIEWER_SEEN)
from .state import read_json, write_json_atomic
from .status import fetch_path_info, outside_readers
from .killswitch import is_off as stream_is_off
from .workspace import busy as workspace_busy, duration
from .live import LIVE_PERIODS, LiveTracker, StreamlabsLive, TwitchThread, load_periods

log = logging.getLogger("ezcam.watchdog")
INTERVAL_S = 2
HEALTH_LOG_S = 60
RESTART_CHECK_S = 60
MIC_SILENT_S = 60


class StallDetector:
    def __init__(self, stall_s: float = 10, grace_s: float = 15):
        self.stall_s = stall_s
        self.grace_s = grace_s
        self._reset()

    def _reset(self) -> None:
        self.grace_start: float | None = None
        self.seen: dict[str, tuple[int | None, float]] = {}       # each sign of life, and when it last moved on
        self.started = None

    def update(self, now: float, camera_present: bool, bytes_received: int | None, started=None,
               frames: int | None = None) -> bool:
        """started: changes at each stream start (the stream runner's state time); a new start
        gets the full grace again, so a restart is never mistaken for a stall.
        frames: FFmpeg's own count, None while it says nothing. The surest sign of a picture: the
        data count jumps back to 0 when the server gives up on a stream, which looks like progress."""
        if not camera_present:
            self._reset()
            return False
        if started != self.started:
            self._reset()
            self.started = started
        signs = {"data": bytes_received, "frames": frames}
        if self.grace_start is None:
            self.grace_start = now
            self.seen = {name: (value, now) for name, value in signs.items()}
            return False
        # Any change is progress: both counts start at 0 again with the stream.
        for name, value in signs.items():
            if value != self.seen[name][0] and value is not None or (name == "frames" and value is None):
                self.seen[name] = (value, now)
        still_since = min(at for _, at in self.seen.values())
        if now - self.grace_start >= self.grace_s and now - still_since > self.stall_s:
            self._reset()
            self.grace_start = now
            self.seen = {name: (value, now) for name, value in signs.items()}
            return True
        return False


def _read_file(path: str) -> str:
    with open(path) as f:
        return f.read()


class NoVideo:
    """The restarts of a stream that gives no picture. One is worth a line, but a capture stick
    whose camera is switched off stays that way for hours: after three tries they come once a
    minute and leave the timeline alone, until there is video again."""

    LOUD = 3

    def __init__(self):
        self.tries, self.since = 0, 0.0
        self.flows = False                       # there was a picture between the last two looks
        self.before: tuple[int | None, int | None] = (None, None)

    @property
    def quiet(self) -> bool:
        return self.tries > self.LOUD

    @property
    def stall_s(self) -> float:
        """How long the watchdog waits for video before it tries again."""
        return 45 if self.tries >= self.LOUD else 10

    def stalled(self, now: float) -> tuple[str, str] | None:
        """The stream is about to be restarted: what to say about it, if anything."""
        waited = self.stall_s
        if not self.tries:
            self.since = now
        self.tries += 1
        if self.tries <= self.LOUD:
            return f"No video for over {waited}s; restarting the stream", "warning"
        if self.tries == self.LOUD + 1:
            return "Still no video from the camera. Is it switched on? Trying again every minute", "warning"
        return None

    def video(self, now: float) -> tuple[str, str] | None:
        """There is video: what to say, if its absence was news."""
        was_quiet, self.tries = self.quiet, 0
        return (f"The camera sends video again after {duration(now - self.since)}", "info") if was_quiet else None

    def look(self, now: float, received: int | None, frames: int | None = None) -> tuple[str, str] | None:
        """received: the stream server's byte count; frames: FFmpeg's count, if it reports."""
        data, count = self.before
        self.flows = received is not None and data is not None and received > data and (frames is None or frames != count)
        self.before = received, frames
        return self.video(now) if self.flows and self.tries else None


class LateVideo:
    """Notices a stream whose first picture comes only long after its start: it had to wait for the
    camera to be switched on. What the box switched off meanwhile, because streams without a picture
    look like failing decoding, was not to blame."""

    LATE_S = 10
    AGAIN_S = 3600             # not more often: a chip that really can't would be tried for ever

    def __init__(self):
        self.stream, self.since, self.shown = None, 0.0, True
        self.excused_at: float | None = None

    def update(self, now: float, stream, flows: bool) -> bool:
        if stream != self.stream:
            self.stream, self.since, self.shown = stream, now, False
        if self.shown or not flows:
            return False
        self.shown = True
        return now - self.since >= self.LATE_S and (self.excused_at is None or now - self.excused_at > self.AGAIN_S)


class ServerWatch:
    """Notices a stream server that runs but no longer answers: systemd only restarts one that ended."""

    def __init__(self, silent_s: float = 30):
        self.silent_s = silent_s
        self.last: float | None = None

    def update(self, now: float, answered: bool) -> bool:
        """True: restart it now (it then gets the same time again to start)."""
        if answered or self.last is None:
            self.last = now
        if now - self.last < self.silent_s:
            return False
        self.last = now
        return True


class ClockWatch:
    """Notices when the box's clock is set right (or wrong) while it runs."""

    def __init__(self, step_s: float = 2):
        self.step_s = step_s
        self.offset: float | None = None

    def update(self, wall: float, monotonic: float) -> float | None:
        """By how many seconds the clock was set since the last look, or None."""
        before, self.offset = self.offset, wall - monotonic
        step = 0.0 if before is None else self.offset - before
        return step if abs(step) >= self.step_s else None


class HealthReporter:
    """Feeds FFmpeg's progress reports to the monitor, with CPU load, temperature and WiFi signal."""

    def __init__(self, read_text=_read_file, temp=max_temp_c, quiet_s: float = 15):
        self.monitor = HealthMonitor()
        self.lag, self.behind, self.stream = Behind(), None, None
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

    def forget(self) -> None:
        """The stream is started again: its numbers so far say nothing about the next one."""
        self.lag, self.behind = Behind(), None
        self.monitor.new_stream()

    def step(self, now: float, got, expected_fps, stream=None) -> list[str]:
        """`got` is (arrival time, report) or None; stream changes at each start of the stream.
        Returns the lines to log."""
        if stream != self.stream:
            self.stream = stream
            self.forget()
        if got is None:
            if self.last_at is not None and now - self.last_at > self.quiet_s:
                self.monitor.reset()                 # no reports: the stream stopped
                self.last_at = self.cpu_before = self.behind = None
            return []
        at, report = got
        self.last_at = at
        self.behind = self.lag.feed(at, report)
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
                "behind_s": round(self.behind, 1) if self.behind is not None else None,
                "stream": dict(stream, expected_fps=self.expected_fps) if stream else None}


def hang_protection_line(sys_root: Path = Path("/sys")) -> tuple[str, str]:
    identity = _read_text(sys_root / "class" / "watchdog" / "watchdog0" / "identity")
    if identity:
        return f"Hang protection: on ({identity})", "info"
    return "Hang protection: this hardware has no watchdog the box can use", "info"


def _read_text(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


class FpsGuard:
    """Steps an automatic frame rate down to 30 when the box itself cannot keep up.

    Only when the picture stutters while the processor is nearly full, for a whole
    minute: then it is the box, not the camera or the network.
    """

    def __init__(self, hold_s: float = 60, cpu_limit: float = 90, step_to: int = 30):
        self.hold_s, self.cpu_limit, self.step_to = hold_s, cpu_limit, step_to
        self.since = None

    def feed(self, now: float, stream: dict | None, cpu, expected_fps, auto: bool) -> int | None:
        """auto: the frame rate is automatic and not lowered already (a settings change undoes that)."""
        bad = (auto and stream is not None and stream.get("stutter")
               and isinstance(cpu, (int, float)) and cpu >= self.cpu_limit
               and isinstance(expected_fps, (int, float)) and expected_fps > self.step_to)
        if not bad:
            self.since = None
            return None
        if self.since is None:
            self.since = now
        if now - self.since < self.hold_s:
            return None
        self.since = None
        return self.step_to


class CodecGuard:
    """Switches HEVC back to H.264 when the graphics chip cannot encode it fast enough.

    Seen on the Celeron J4005 (UHD 600): HEVC at 1080p60 made the box read the camera at only
    22 of 60 fps while the processor sat at 34%, so FpsGuard (which looks at the processor)
    never stepped in. Here a stutter with the camera read below 85% of its rate for 20 s, while
    HEVC is in use, is enough. A settings change tries HEVC again.
    """

    def __init__(self, hold_s: float = 20, share: float = 0.85):
        self.hold_s, self.share = hold_s, share
        self.since = None

    def feed(self, now: float, stream: dict | None, codec, expected_fps) -> bool:
        fps = (stream or {}).get("camera_fps")
        bad = (codec == "hevc" and bool((stream or {}).get("stutter"))
               and isinstance(fps, (int, float)) and isinstance(expected_fps, (int, float))
               and 0 < fps < expected_fps * self.share)           # none at all is the camera's fault
        if not bad:
            self.since = None
            return False
        if self.since is None:
            self.since = now
        if now - self.since < self.hold_s:
            return False
        self.since = None
        return True


class LagGuard:
    """Notices a stream that falls further and further behind (see health.Behind), because the box
    can't keep up with it. One that is catching up, or has no picture at all, is left alone."""

    def __init__(self, limit_s: float = 8, hold_s: float = 10, rest_s: float = 600):
        self.limit_s, self.hold_s, self.rest_s = limit_s, hold_s, rest_s
        self.since: float | None = None

    def feed(self, now: float, stream: dict | None, behind: float | None, expected_fps) -> bool:
        fps = (stream or {}).get("encode_fps")
        bad = (isinstance(behind, (int, float)) and behind >= self.limit_s and isinstance(fps, (int, float))
               and isinstance(expected_fps, (int, float)) and 0 < fps < 0.98 * expected_fps)
        if not bad:
            self.since = None
            return False
        if self.since is None:
            self.since = now
        if now - self.since < self.hold_s:
            return False
        self.since = None
        return True

    def may_restart(self, started: float | None) -> bool:
        """Only to catch up: not a stream that was started, in step, a few minutes ago. `started`: wall clock."""
        return started is None or not 0 <= time.time() - started < self.rest_s


def easier(codec, fps, auto: bool, limited: int | None) -> tuple[str, int | None] | None:
    """What makes the stream easier for the box: H.264 instead of HEVC, then 30 pictures a second, then
    15. None when nothing is left, or the frame rate is the user's choice. limited: lowered to this already."""
    if codec == "hevc":
        return "codec", None
    if not auto or not isinstance(fps, (int, float)):
        return None
    step = 30 if fps > 30.5 and limited is None else 15
    return ("limit", step) if fps > step + 0.5 and (limited is None or limited > step) else None


def catch_up(lag: LagGuard, state: dict, cfg, behind: float | None) -> bool:
    """The stream is far behind and too slow: make it easier, or start it again in step. False when
    it goes on as it is, because it was started only minutes ago."""
    camera, limited = state.get("camera") or {}, read_json(FPS_LIMIT, {})
    step = easier(state.get("codec"), camera.get("fps"), state.get("framerate_auto", cfg.framerate is None), limited.get("limit"))
    if step is None:
        if not lag.may_restart(state.get("updated_at")):
            return False
        doing = "restarting it to catch up"
    elif step[0] == "codec":
        write_json_atomic(HEVC_SLOW, {"behind_s": behind})
        doing = "switching it to H.264 until the next settings change"
    else:
        write_json_atomic(FPS_LIMIT, {"limit": step[1], "from": limited.get("from") or camera.get("fps")})
        doing = f"lowering the frame rate to {step[1]} fps until the next restart or settings change"
    event(f"The box could not keep up, and the stream was {behind or 0:.0f} s behind; {doing}", "warning")
    mark_restart_asked()
    subprocess.run(["systemctl", "--no-block", "restart", "ezcam-pipeline.service"])
    return True


class ControlsWatch:
    """What was pressed is what the stream does: Mute, gain and the Be Right Back card. The page sends
    them to the running stream; pressed in the seconds while it starts, the command is lost, and the
    page said "muted" while the sound went on. So each is sent once more to every new stream, and
    again until it is taken (after five tries once a minute: each takes a second)."""

    def __init__(self, send=send):
        self.send = send
        self.stream = None
        self.taken: dict[int, str] = {}
        self.missed: dict[int, tuple[int, float]] = {}         # tries in vain, and the time of the last one

    def update(self, stream, streaming: bool, wanted: dict[int, str], now: float | None = None) -> None:
        """stream: changes with each start. wanted: control port -> command."""
        now = time.monotonic() if now is None else now
        if stream != self.stream:
            self.stream, self.taken, self.missed = stream, {}, {}
        for port, command in wanted.items() if streaming else ():
            tries, at = self.missed.get(port, (0, 0.0))
            if self.taken.get(port) == command or (tries >= 5 and now - at < 60):
                continue
            if self.send(port, command):
                self.taken[port] = command
                self.missed.pop(port, None)
            else:
                self.missed[port] = (tries + 1, now)


class RestartWatch:
    """Counts the stream service's automatic restarts (after a failure) over the last hour."""

    def __init__(self, warn_at: int = 4, window_s: float = 3600):
        self.warn_at, self.window_s = warn_at, window_s
        self.last = None
        self.times: list[float] = []
        self.warned_at = None

    def count(self, now: float) -> int:
        self.times = [t for t in self.times if now - t <= self.window_s]
        return len(self.times)

    def update(self, now: float, n_restarts: int) -> str | None:
        if self.last is not None and n_restarts > self.last:
            self.times += [now] * (n_restarts - self.last)
        self.last = n_restarts                       # a lower number: the counter was reset
        n = self.count(now)
        if n >= self.warn_at and (self.warned_at is None or now - self.warned_at >= self.window_s):
            self.warned_at = now
            return f"The stream has restarted {n} times in the last hour; the timeline shows why"
        return None


def _n_restarts(unit: str = "ezcam-pipeline.service") -> int | None:
    try:
        out = subprocess.run(["systemctl", "show", "-p", "NRestarts", "--value", unit],
                             capture_output=True, text=True, errors="replace", timeout=10).stdout.strip()
        return int(out)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def timeline_level(line: str) -> str | None:
    """How a stream health line goes on the timeline; None keeps it in the details only.

    Stutter starting and ending are news. The reminders while it lasts (every minute) and the
    regular summaries (every 5 minutes) are detail: the Health line has the same numbers.
    """
    if line.startswith(("Stutter continues", "Stream health")):
        return None
    return "warning" if line.startswith("Stutter:") else "info"


class Safely:
    """Runs one watchdog job so that its failure never stops the others (the watchdog also
    restarts the stream when video stops, so it must keep going). Logs each job's failure at
    most once a minute."""

    def __init__(self, every_s: float = 60):
        self.every_s = every_s
        self.logged: dict[str, float] = {}

    def run(self, name: str, fn, *args, default=None, now: float | None = None):
        try:
            return fn(*args)
        except Exception as e:                       # noqa: BLE001 - any failure, the loop goes on
            now = time.monotonic() if now is None else now
            if now - self.logged.get(name, -self.every_s) >= self.every_s:
                self.logged[name] = now
                log.warning("Watchdog job '%s' failed: %s: %s", name, type(e).__name__, e)
            return default


def write_audio_state(levels, now: float, wall: float, path=AUDIO_STATE) -> None:
    """The mic level for the page, which polls it a few times a second (tmpfs, tiny)."""
    latest = levels.latest(now) or {"peak_db": None, "rms_db": None}
    try:
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps({"at": wall, **latest}))
        os.replace(tmp, path)
    except OSError:
        pass


def mic_silence_line(was_silent: bool, silent_s: float) -> tuple[str, str] | None:
    if not was_silent and silent_s >= MIC_SILENT_S:
        return "The microphone has been silent for over a minute", "warning"
    if was_silent and silent_s < MIC_SILENT_S:
        return "The microphone has sound again", "info"
    return None


def listen_for_levels(levels, port: int = LEVELS_PORT) -> None:
    """Background thread: read the stream's level reports and keep the page's copy fresh."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", port))
        sock.settimeout(0.2)
    except OSError as e:
        log.warning("Mic level reading is off: %s", e)
        return
    while True:
        try:
            levels.feed(sock.recv(65536), time.monotonic())
        except socket.timeout:
            pass
        except OSError:
            time.sleep(1)
        write_audio_state(levels, time.monotonic(), time.time())


class PipFrames:
    """Counts the second camera's frames from the stream's per-frame lines (UDP, small packets)."""

    def __init__(self, window_s: float = 5, gone_s: float = 10):
        self.window_s, self.gone_s = window_s, gone_s
        self.buf = ""
        self.times: list[float] = []
        self.lock = threading.Lock()

    def feed(self, data: bytes, now: float) -> None:
        with self.lock:
            self.buf += data.decode(errors="replace")
            *lines, self.buf = self.buf.split("\n")
            self.times += [now for line in lines if line.startswith("ezcam.pip=")]
            self.times = [t for t in self.times if now - t <= self.gone_s]

    def rate(self, now: float) -> float | None:
        with self.lock:
            if not self.times or now - self.times[-1] > self.gone_s:
                return None
            recent = [t for t in self.times if now - t <= self.window_s]
            return round(len(recent) / self.window_s, 1)


def listen_for_pip_frames(frames: PipFrames, port: int = PIP_FRAMES_PORT) -> None:
    """Background thread: read the second camera's frame lines."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", port))
        sock.settimeout(0.5)
    except OSError as e:
        log.warning("Second camera counting is off: %s", e)
        return
    while True:
        try:
            frames.feed(sock.recv(65536), time.monotonic())
        except socket.timeout:
            pass
        except OSError:
            time.sleep(1)


class TwitchRunner:
    """Starts and stops ezcam-twitch.service as TwitchControl decides, and says so on the timeline."""

    REASONS = {"always": "always on", "manual": "started on the page",
               "backup": "backup: Streamlabs or OBS dropped out"}

    def __init__(self, run=subprocess.run, restarts=lambda: _n_restarts("ezcam-twitch.service")):
        self.run, self.restarts = run, restarts
        self.control = TwitchControl()
        self.live = False
        self.reason = None
        self.stops_seen = 0
        self._forget()

    def _forget(self) -> None:
        self.refused = False
        self.looked, self.counted, self.drops = float("-inf"), None, []

    def update(self, now: float, cfg, viewer: bool, streaming: bool | None, control: dict, live: bool | None = None) -> None:
        self.control.manual = bool(control.get("manual"))
        if int(control.get("stop_backup") or 0) > self.stops_seen:
            self.stops_seen = int(control.get("stop_backup") or 0)
            self.control.stop_backup()
        want = self.control.decide(now, cfg, viewer, streaming, live)
        if want == self.live:
            if want and now - self.looked >= 5:
                self.looked = now
                self._look(now)
            return
        self.live = want
        self._forget()
        if want:
            self.reason = cfg.twitch_mode
            self.run(["systemctl", "--no-block", "start", "ezcam-twitch.service"])
            event(f"Live on Twitch from the box ({self.REASONS.get(cfg.twitch_mode, cfg.twitch_mode)})",
                  "warning" if cfg.twitch_mode == "backup" else "info")
        else:
            self.reason = None
            self.run(["systemctl", "--no-block", "stop", "ezcam-twitch.service"])
            event("Stopped streaming to Twitch from the box")

    def _look(self, now: float) -> None:
        """With a wrong stream key Twitch hangs up at once, and the service starts again and again:
        that is not live, whatever the box wants."""
        n = self.restarts()
        if n is None:
            return
        self.drops += [now] * max(0, n - (n if self.counted is None else self.counted))
        self.counted = n
        self.drops = [t for t in self.drops if now - t <= 90]
        if not self.refused and len(self.drops) >= 3:
            self.refused = True
            event("Twitch does not take the stream: the connection keeps ending. Is the stream key right, and does the "
                  "internet work? The box goes on trying", "warning")
        elif self.refused and (not self.drops or now - self.drops[-1] > 45):
            self.refused, self.drops = False, []
            event("Twitch takes the stream now")

    def state(self) -> dict:
        return {"live": self.live, "reason": self.reason, "refused": self.refused}


class RecordingControl:
    """Switches backup recording on while Streamlabs or OBS is connected (recording_mode
    "streaming"), through the stream server's API. Looks again every `check_s`, because a
    restarted stream server comes back with recording off.

    It goes on for `hold_s` after they drop out: that may be the network failing, which is what the
    backup is for, and a stream restart then leaves no gap."""

    def __init__(self, get_state, set_record, check_s: float = 6, hold_s: float = 300):
        self.get_state, self.set_record, self.check_s, self.hold_s = get_state, set_record, check_s, hold_s
        self.on = None
        self.checked = None
        self.wanted_at: float | None = None          # when a viewer (or being live) last asked for it

    def update(self, now: float, cfg, viewer: bool, data_ok: bool, live: bool | None = None) -> None:
        if cfg.recording_mode == "always" and cfg.recording:
            self.on, self.checked, self.wanted_at = data_ok, None, None      # look at once when that is changed
            return                                   # the stream server records by itself
        want = want_recording(cfg, viewer, data_ok, live)
        by_live = live is not None and cfg.live_detection != "off" and cfg.live_record_only
        if want:
            self.wanted_at = now
        elif (self.on and self.wanted_at is not None and now - self.wanted_at < self.hold_s
              and cfg.recording and data_ok and not by_live):
            want = True
        if want == self.on and self.checked is not None and now - self.checked < self.check_s:
            return
        self.checked = now
        state = self.get_state()
        if state is None:
            return                                   # the stream server is not answering
        if bool(state.get("record")) != want and self.set_record(want):
            if want:
                event(f"Recording started: keeping the last {cfg.recording_keep_hours} h on the box")
            elif self.on:
                why = ("" if not (cfg.recording and data_ok) else ": no longer live" if by_live else
                       "" if self.wanted_at is None else
                       f": Streamlabs or OBS has been gone for {round(self.hold_s / 60)} minutes")
                event("Recording stopped" + why)
        if not want:
            self.wanted_at = None
        self.on = want


def _api_get_camera_config(api: str = MEDIAMTX_API) -> dict | None:
    try:
        with urllib.request.urlopen(f"{api}/v3/config/paths/get/camera", timeout=2) as r:
            return json.load(r)
    except (OSError, ValueError):
        return None


def _api_set_record(record: bool, api: str = MEDIAMTX_API) -> bool:
    req = urllib.request.Request(f"{api}/v3/config/paths/patch/camera", method="PATCH",
                                 data=json.dumps({"record": record}).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=2):
            return True
    except OSError:
        return False


class SrtWatch:
    """The SRT viewers' link quality since the last look: packets resent, lost and too late."""

    GONE_S = 15         # a viewer who stopped answering is disconnected well before that

    def __init__(self):
        self.before: dict[str, dict] | None = None      # None: the first look only takes a baseline
        self.loss: tuple[float, set[str], dict] | None = None       # when, whose, the totals

    def update(self, conns: list[dict], now: float | None = None) -> dict | None:
        readers = [c for c in conns if c.get("state") == "read"]
        totals = {"viewers": len(readers), "resent": 0, "lost": 0, "dropped": 0, "rtt_ms": 0}
        seen, losers = {}, set()
        for c in readers:
            old = c if self.before is None else self.before.get(c["id"], {})
            dropped = totals["dropped"]
            for key, field in (("resent", "packetsRetrans"), ("lost", "packetsSendLoss"), ("dropped", "packetsSendDrop")):
                totals[key] += max(0, int(c.get(field) or 0) - int(old.get(field) or 0))
            totals["rtt_ms"] = max(totals["rtt_ms"], round(float(c.get("msRTT") or 0)))
            seen[c["id"]] = c
            if totals["dropped"] > dropped:
                losers.add(c["id"])
        self.before = seen
        if losers:
            self.loss = (time.monotonic() if now is None else now, losers, totals)
        return totals if readers else None

    def real_loss(self, now: float, conns) -> dict | None:
        """The last loss, once, if a viewer who had it is still there a while later. The last packets
        to a computer that is shut down or put to sleep are never answered either: that is no bad WiFi.
        `conns` asks the stream server."""
        if self.loss is None or now - self.loss[0] < self.GONE_S:
            return None
        (_, losers, totals), self.loss = self.loss, None
        return totals if losers & {c["id"] for c in conns() if c.get("state") == "read"} else None


def srt_drop_line(srt: dict | None, latency_ms: int) -> str | None:
    if not srt or not srt["dropped"]:
        return None
    return (f"An SRT viewer lost {srt['dropped']} packets that could not be resent in time ({latency_ms} ms allowed, "
            f"{srt['rtt_ms']} ms round trip). Raise the SRT delay under Settings, Stream, or improve the WiFi")


def cleanup_lines(deleted: int, old: int, live: int) -> list[tuple[str, str]]:
    """What the clean-up says: deleting what is past its keep time is routine, making room is not."""
    files = lambda n: f"{n} file{'' if n == 1 else 's'}"            # noqa: E731
    said = [(old, f"Recordings: deleted {old} old file{'' if old == 1 else 's'}, as set under Settings, Recording", "info"),
            (deleted - old - live, f"Recordings: deleted {files(deleted - old - live)} to keep space free", "warning"),
            (live, f"Recordings: deleted {files(live)} made while you were live, to keep space free", "warning")]
    return [(line, level) for n, line, level in said if n > 0]


def fetch_srt_conns(api: str = MEDIAMTX_API, timeout: float = 2) -> list[dict]:
    try:
        with urllib.request.urlopen(f"{api}/v3/srtconns/list", timeout=timeout) as r:
            return json.load(r).get("items") or []
    except (OSError, ValueError):
        return []


class ViewerDropWatch:
    """Sums the stream server's "reader is too slow" drops: a viewer whose network fell behind.

    Only that viewer loses frames; the stream itself is fine. One timeline line a minute at most.
    """

    _DROP = re.compile(r"\[session (\w+)\] reader is too slow, discarding (\d+) frames")
    _CREATED = re.compile(r"\[session (\w+)\] created by (\S+?):\d+\s*$")
    _LOCAL = ("127.0.0.1", "[::1]", "::1")

    def __init__(self, window_s: float = 60):
        self.window_s = window_s
        self.frames = 0               # other computers' viewers
        self.own = 0                  # the box's own readers (lip-sync test, Twitch output)
        self.local: set[str] = set()
        self.since = None
        self.lock = threading.Lock()

    def feed(self, line: str, now: float) -> None:
        c = self._CREATED.search(line)
        if c and c.group(2) in self._LOCAL:
            with self.lock:
                self.local.add(c.group(1))
            return
        m = self._DROP.search(line)
        if m:
            with self.lock:
                if m.group(1) in self.local:
                    self.own += int(m.group(2))
                else:
                    self.frames += int(m.group(2))
                if self.since is None:
                    self.since = now

    def flush(self, now: float) -> str | None:
        with self.lock:
            if self.since is None or now - self.since < self.window_s:
                return None
            frames, own, self.frames, self.own, self.since = self.frames, self.own, 0, 0, None
        parts = []
        if frames:
            parts.append(f"A viewer's network fell behind: {frames} frames were dropped for that viewer in the "
                         "last minute. The stream itself was fine")
        if own:
            parts.append(f"The box's own reader (lip-sync test or Twitch output) fell behind: {own} frames were "
                         "dropped for it in the last minute. The stream itself was fine")
        return ". ".join(parts) or None

    def follow(self) -> None:
        """Read the stream server's log as it is written (in a background thread)."""
        while True:
            try:
                proc = subprocess.Popen(["journalctl", "-u", "mediamtx", "-f", "-n", "0", "-o", "cat"],
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, errors="replace")
            except OSError:
                return
            for line in proc.stdout:
                self.feed(line, time.monotonic())
            proc.wait()                              # it ends when the journal is restarted: follow the new one
            time.sleep(10)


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


class LiveWatch:
    """Knows whether you're live, from the source the settings name (Twitch or Streamlabs). The
    checker runs in its own thread; a settings change replaces it."""

    def __init__(self, tracker=None, make_twitch=TwitchThread, make_streamlabs=StreamlabsLive):
        self.tracker = tracker or LiveTracker()
        self.make_twitch, self.make_streamlabs = make_twitch, make_streamlabs
        self.key = None
        self.checker = None
        self.addresses: list[str] = []
        self.manual = ""

    def _replace(self, cfg) -> None:
        if self.checker is not None:
            self.checker.stop()
        self.checker = None
        self.manual = cfg.streamlabs_address
        if cfg.live_detection == "twitch":
            self.checker = self.make_twitch(cfg.twitch_client_id, cfg.twitch_client_secret, cfg.twitch_channel)
        elif cfg.live_detection == "streamlabs":
            self.checker = self.make_streamlabs(
                lambda: self.manual or (self.addresses[0] if self.addresses else None), cfg.streamlabs_token)
        if self.checker is not None:
            self.checker.start()

    def update(self, now: float, cfg, outside_addresses: list[str]) -> tuple[bool | None, list]:
        key = (cfg.live_detection, cfg.twitch_channel, cfg.twitch_client_id, cfg.twitch_client_secret,
               cfg.streamlabs_token, cfg.streamlabs_address)
        self.addresses = list(outside_addresses)
        if key != self.key:
            self.key = key
            self._replace(cfg)
        live, problem = self.checker.state(now) if self.checker is not None else (None, None)
        lines = self.tracker.update(now, cfg, live, problem)
        return self.tracker.live_now(), lines


class ViewerWatch:
    """Says when streaming software (OBS, Streamlabs) starts or stops reading the stream."""

    def __init__(self):
        self.connected = False
        self.addresses: list[str] = []

    def update(self, outside: list | None) -> str | None:
        """outside: status.outside_readers(), the readers on other computers."""
        if outside is None:                          # the stream server is not answering: no news
            return None
        self.addresses = [r["address"] for r in outside if r.get("address")]
        now = bool(outside)
        if now == self.connected:
            return None
        self.connected = now
        return "Streaming software connected" if now else "Streaming software disconnected"


def health_line(snapshot: dict) -> str:
    """One line of the box's numbers, logged every minute so a problem can be traced back in time."""
    s = snapshot.get("stream")
    stream = (f"camera {s['camera_fps']:g} of {s['expected_fps']:g} fps, {s['repeated']} repeated and "
              f"{s['dropped']} dropped in {s['seconds']} s") if s and s.get("expected_fps") else "no stream"
    if isinstance(snapshot.get("pip_fps"), (int, float)):
        stream += f", second camera {snapshot['pip_fps']:g} fps"
    if (snapshot.get("behind_s") or 0) >= 1:
        stream += f", {snapshot['behind_s']:g} s behind"
    box = []
    if snapshot.get("cpu_percent") is not None:
        box.append(f"CPU {snapshot['cpu_percent']}%")
    if snapshot.get("temp_c") is not None:
        box.append(f"{round(snapshot['temp_c'])}°C")
    if snapshot.get("mem_used_mb") is not None:
        box.append(f"memory {snapshot['mem_used_mb']} of {snapshot['mem_total_mb']} MB")
    if snapshot.get("wifi_dbm") is not None:
        box.append(f"WiFi {snapshot['wifi_dbm']} dBm")
    line = f"Health: {stream}; " + ", ".join(box) if box else f"Health: {stream}"
    srt = snapshot.get("srt")
    if srt:
        line += (f"; SRT: {srt['viewers']} viewer{'s' if srt['viewers'] != 1 else ''}, {srt['resent']} packets resent, "
                 f"{srt['dropped']} too late, {srt['rtt_ms']} ms round trip")
    return line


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
    guard = FpsGuard()
    codec_guard = CodecGuard()
    drops = ViewerDropWatch()
    srt_watch = SrtWatch()
    recorder = RecordingControl(_api_get_camera_config, _api_set_record)
    twitch = TwitchRunner()
    live_watch = LiveWatch()
    subprocess.run(["systemctl", "--no-block", "stop", "ezcam-twitch.service"])   # start from a known state
    levels = AudioLevels()
    threading.Thread(target=listen_for_levels, args=(levels,), daemon=True).start()
    pip_frames = PipFrames()
    threading.Thread(target=listen_for_pip_frames, args=(pip_frames,), daemon=True).start()
    mic_was_silent = False
    cleaned = 0.0
    srt_last = None
    threading.Thread(target=drops.follow, daemon=True).start()
    restarts = RestartWatch()
    restarts_checked = 0.0
    event(*hang_protection_line())
    health_logged = time.monotonic()
    safe = Safely()
    server, no_video, clock, controls, late = ServerWatch(), NoVideo(), ClockWatch(), ControlsWatch(), LateVideo()
    lag = LagGuard()
    NO_VIDEO.unlink(missing_ok=True)
    while True:
        ping()                                       # WatchdogSec in the unit: a watchdog that hangs is restarted
        try:
            health_logged, cleaned, srt_last, mic_was_silent, restarts_checked = _loop_once(
                safe, detector, reporter, listener, viewers, devices, guard, codec_guard, drops, srt_watch, recorder, twitch,
                levels, restarts, health_logged, cleaned, srt_last, mic_was_silent, restarts_checked,
                pip_frames=pip_frames, live_watch=live_watch, server=server, no_video=no_video, clock=clock, controls=controls, late=late, lag=lag)
        except Exception as e:                       # noqa: BLE001 - last resort: never let the watchdog die
            safe.run("loop", _raise, e)
            time.sleep(INTERVAL_S)


def _raise(e: Exception):
    raise e


def watch_server(server: ServerWatch | None, answered: bool) -> None:
    if server is not None and server.update(time.monotonic(), answered):
        event("The stream server no longer answers; restarting it", "warning")
        mark_restart_asked()                         # the stream follows it, which is no failure of the stream
        subprocess.run(["systemctl", "--no-block", "restart", "mediamtx.service"])


def _loop_once(safe, detector, reporter, listener, viewers, devices, guard, codec_guard, drops, srt_watch,
               recorder, twitch,
               levels, restarts, health_logged, cleaned, srt_last, mic_was_silent, restarts_checked,
               pip_frames=None, live_watch=None, server=None, no_video=None, clock=None, controls=None, late=None, lag=None):
    """One pass of the watchdog. Each job runs through `safe`, so one failing job (a bad answer
    from the stream server, a device that vanished mid-read) never stops the stall check."""
    state = read_json(PIPELINE_STATE, {})
    camera = state.get("camera")
    # Stopped on purpose, by the Workspace or the kill switch: nothing to repair.
    paused = workspace_busy() is not None or stream_is_off()
    info = safe.run("stream server", fetch_path_info)
    received = info.get("bytesReceived") if info else None
    change = safe.run("viewers", lambda: viewers.update(outside_readers()))
    if change:
        event(change)
    if viewers.connected and not VIEWER_SEEN.exists():
        safe.run("setup checklist", VIEWER_SEEN.touch)       # a step of the page's setup checklist
    for line in safe.run("devices", lambda: devices.update([c.name for c in list_cameras()],
                                                            [m.name for m in list_mics()]), default=[]):
        event(line)
    safe.run("stream server watch", watch_server, server, info is not None)
    no_video = no_video or NoVideo()
    frames = listener.frames() if listener is not None else None
    line = no_video.look(time.monotonic(), received, frames)
    if line:
        event(*line)
    detector.stall_s = no_video.stall_s
    if not paused and detector.update(time.monotonic(), camera is not None, received, started=state.get("updated_at"),
                                      frames=frames):
        line = no_video.stalled(time.monotonic())
        if line:
            event(*line)
        subprocess.run(["systemctl", "--no-block", "restart", "ezcam-pipeline.service"])
    if late is not None and late.update(time.monotonic(), state.get("updated_at"), no_video.flows) \
            and camera is not None and not paused and clear_guards():
        late.excused_at = time.monotonic()
        event("It was the camera: hardware decoding, the second camera, logo and Be Right Back card are back on")
        mark_restart_asked()
        subprocess.run(["systemctl", "--no-block", "restart", "ezcam-pipeline.service"])
    if no_video.quiet != NO_VIDEO.exists():
        safe.run("no video mark", NO_VIDEO.touch if no_video.quiet else NO_VIDEO.unlink)
    step = clock.update(time.time(), time.monotonic()) if clock is not None else None
    if step and camera is not None and not paused:
        # FFmpeg stamps picture and sound with the clock's time: after a jump the picture freezes, or
        # the same frame is sent thousands of times.
        by = f"{abs(step):.0f} s" if abs(step) < 90 else duration(abs(step))
        event(f"The box's clock was set {by} {'ahead' if step > 0 else 'back'}; restarting the "
              "stream so picture and sound go on in step")
        mark_restart_asked()
        subprocess.run(["systemctl", "--no-block", "restart", "ezcam-pipeline.service"])
        # It is busy making up for the jump and hears no request to stop: the stream would be gone for 8 s more.
        subprocess.run(["systemctl", "kill", "--signal=KILL", "ezcam-pipeline.service"])
    if listener is None:
        time.sleep(INTERVAL_S)
    else:
        got = listener.wait(INTERVAL_S)          # this is also the pause between checks
        for line in reporter.step(time.monotonic(), got, (camera or {}).get("fps"), state.get("updated_at")):
            level = timeline_level(line)
            if level is None:
                log.info(line)
            else:
                event(line, level)
    snapshot = reporter.snapshot(time.time())
    now = time.monotonic()
    if now - restarts_checked >= RESTART_CHECK_S:
        restarts_checked = now
        n = _n_restarts()
        warning = restarts.update(now, n) if n is not None else None
        if warning:
            event(warning, "warning")
    snapshot["restarts_last_hour"] = restarts.count(now)
    snapshot["pip_fps"] = pip_frames.rate(now) if pip_frames is not None and state.get("pip") else None
    dropped = drops.flush(now)
    if dropped:
        event(dropped, "warning")
    cfg = load_saved(SAVED_CONFIG).config                 # read once per pass
    if controls is not None:
        wanted = {CONTROL_PORT: mic_command(cfg)}
        if (state.get("extras") or {}).get("brb"):           # only then the card is part of the stream
            wanted[VIDEO_CONTROL_PORT] = card_command(bool(read_json(BRB_STATE, {}).get("on")))
        safe.run("controls", controls.update, state.get("updated_at"), bool(camera and info and info.get("ready")), wanted)
    data_ok = os.path.ismount(SAVED_CONFIG.parent)
    live = None
    if live_watch is not None:
        live, lines = safe.run("live detection", live_watch.update, time.time(), cfg, viewers.addresses,
                               default=(None, []))
        for line, level in lines:
            event(line, level)
    safe.run("recording", recorder.update, now, cfg, viewers.connected, data_ok, live)
    streaming = False if paused else None if info is None else bool(info.get("ready"))
    safe.run("twitch", twitch.update, now, cfg, viewers.connected, streaming, read_json(TWITCH_CONTROL, {}), live)
    snapshot["twitch"] = safe.run("twitch", twitch.state)
    if data_ok and now - cleaned >= 60:
        cleaned = now
        live_on = cfg.live_detection != "off"
        deleted_old: list[str] = []
        deleted_live: list[str] = []
        n = safe.run("recording cleanup", lambda: cleanup(
            RECORDINGS_DIR, cfg.recording_max_gb, keep_hours=cfg.recording_keep_hours,
            live_periods=load_periods(LIVE_PERIODS) if live_on else (),
            live_keep_days=cfg.live_keep_days if live_on else 0, deleted_live=deleted_live, deleted_old=deleted_old), default=0)
        for line, level in cleanup_lines(n, len(deleted_old), len(deleted_live)):
            event(line, level)
    snapshot["srt"] = srt_last                   # updated once a minute below
    silent_s = levels.silent_for(now)
    quiet = (state.get("audio") or {}).get("kind") in ("usb-mic", "webcam-mic", "camera-audio") and not cfg.mic_muted
    snapshot["mic_silent_s"] = round(silent_s) if quiet else 0
    line = mic_silence_line(mic_was_silent, snapshot["mic_silent_s"])
    if line:
        event(*line)
        mic_was_silent = not mic_was_silent
    safe.run("snapshot", write_snapshot, snapshot)
    # automatic: neither this camera nor the general setting fixes the frame rate
    auto = state.get("framerate_auto", cfg.framerate is None) and not FPS_LIMIT.exists()
    # The guards go by the time of the report, not of this look: when the stream stops, its last
    # report would otherwise count on and on, and the box be blamed for a hung stream server.
    seen = reporter.last_at
    step = None if paused else safe.run("frame rate guard", guard.feed, seen, reporter.monitor.latest,
                                        snapshot.get("cpu_percent"), (camera or {}).get("fps"), auto)
    if step:
        fps = (camera or {}).get("fps")
        write_json_atomic(FPS_LIMIT, {"limit": step, "from": fps})
        event(f"The box could not keep up at {fps:g} fps (CPU {snapshot.get('cpu_percent')}%); lowering the "
              f"frame rate to {step} fps until the next restart or settings change", "warning")
        mark_restart_asked()                     # a change on purpose, not a failed start
        subprocess.run(["systemctl", "--no-block", "restart", "ezcam-pipeline.service"])
        reporter.forget()                        # one guard acts, and none goes by what was before
    elif not paused and safe.run("codec guard", codec_guard.feed, seen, reporter.monitor.latest, state.get("codec"),
                               (camera or {}).get("fps"), default=False):
        write_json_atomic(HEVC_SLOW, {"fps": (reporter.monitor.latest or {}).get("camera_fps")})
        event(f"HEVC could not keep up: the camera was read at {(reporter.monitor.latest or {}).get('camera_fps')} "
              f"of {(camera or {}).get('fps'):g} fps; switching the stream to H.264 until the next settings change",
              "warning")
        mark_restart_asked()
        subprocess.run(["systemctl", "--no-block", "restart", "ezcam-pipeline.service"])
        reporter.forget()
    # Without a graphics chip, the virtual machine of the tests (test_camera) is always too slow.
    elif lag is not None and not paused and not cfg.test_camera and safe.run(
            "lag guard", lag.feed, seen, reporter.monitor.latest, snapshot.get("behind_s"), (camera or {}).get("fps"), default=False):
        if catch_up(lag, state, cfg, snapshot.get("behind_s")):
            reporter.forget()
    if time.monotonic() - health_logged >= HEALTH_LOG_S:
        health_logged = time.monotonic()
        srt_last = safe.run("srt", lambda: srt_watch.update(fetch_srt_conns()))   # once a minute
        snapshot["srt"] = srt_last
        log.info(health_line(snapshot))
    too_late = safe.run("srt", srt_drop_line, safe.run("srt", srt_watch.real_loss, time.monotonic(), fetch_srt_conns), cfg.srt_latency_ms)
    if too_late:
        event(too_late, "warning")
    return health_logged, cleaned, srt_last, mic_was_silent, restarts_checked


if __name__ == "__main__":
    raise SystemExit(main())
