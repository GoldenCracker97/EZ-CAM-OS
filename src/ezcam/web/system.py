"""Real side effects for the web app (the tests use a fake)."""
from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path

from ..events import IDENTIFIER, event
from ..hwreport import devices_report, format_timeline, journal_args
from ..recordings import RECORDINGS_DIR, disk_usage, list_recordings
from ..report import build_report
from ..control import send
from ..graph import VIDEO_CONTROL_PORT
from ..sync import SYNC_STATE, run_measurement
from ..encoder import from_dict
from ..camctl import camera_key, list_controls, reset_to_defaults, saved_audio_delay, saved_framerate, set_control
from ..devices import list_cameras, list_mics, mic_kind
from ..network import parse_hotspot_active, parse_wifi_status, parse_wired
from ..paths import (AUDIO_STATE, BRB_STATE, CONFIG_STATE, ENCODER_CACHE, OVERLAYS_DIR, TWITCH_CONTROL, HEALTH_STATE,
                     PIPELINE_STATE, SAVED_CONFIG, SAVED_DIR, VIEWER_SEEN, WORKSPACE_DIR)
from .. import killswitch
from ..actions import request as helper
from ..config import load_saved
from ..configsource import ApplyResult
from ..state import read_json, write_json_atomic
from ..status import fetch_path_info, outside_readers
from ..update import BOOT_STATE, UPDATE_STATE, read_build_info


def _out(args: list[str], timeout: float = 10) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


class Fresh:
    """Keeps an answer for a few seconds. Every open page asks the same every 2 s, and each question
    starts a program: with a phone and a computer open that took processor time from the stream.
    One that took long is kept longer, so a program that hangs doesn't take the page with it."""

    def __init__(self, seconds: float = 3, clock=None):
        self.seconds, self.clock, self.lock = seconds, clock or time.monotonic, threading.Lock()
        self.kept: dict[str, tuple[float, object]] = {}      # name -> (good until, answer)

    def get(self, name: str, make):
        with self.lock:                                  # others wait for the answer instead of asking too
            until, answer = self.kept.get(name, (None, None))
            asked = self.clock()
            if until is None or asked >= until:
                answer = make()
                now = self.clock()
                self.kept[name] = (now + max(self.seconds, 5 * (now - asked)), answer)
            return answer


def ask(action: str, **args) -> dict:
    """Ask the root helper. A failure goes on the timeline: the page alone may not show it."""
    answer = helper(action, **args)
    if not answer.get("ok") and answer.get("error") not in (None, "gone"):
        event(f"The status page could not do something ({action}): {answer['error']}", "error")
    return answer


class System:
    def __init__(self):
        self._fresh = Fresh()
        self._slow = Fresh(300)

    def saved_config_path(self) -> Path:
        return SAVED_CONFIG

    def pipeline_state(self) -> dict:
        return read_json(PIPELINE_STATE, {})

    def config_state(self) -> dict:
        return read_json(CONFIG_STATE, {})

    def path_info(self):
        return fetch_path_info()

    def wifi_status(self):
        # --rescan no: by default nmcli starts a new WiFi scan when its results are over
        # 30 s old, and a scan takes the radio off its channel and stalls the stream.
        return parse_wifi_status(self._fresh.get("wifi", lambda: _out(
            ["nmcli", "-t", "-f", "ACTIVE,SSID,SIGNAL", "device", "wifi", "list", "--rescan", "no"], timeout=4)))

    def _devices(self) -> str:
        return self._fresh.get("devices", lambda: _out(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"],
                                                         timeout=4))

    def outside_readers(self):
        return outside_readers()

    def wired_status(self):
        return parse_wired(self._devices())

    def health_state(self) -> dict:
        return read_json(HEALTH_STATE, {})

    def uptime_s(self) -> float:
        try:
            return float(Path("/proc/uptime").read_text().split()[0])
        except (OSError, ValueError, IndexError):
            return time.monotonic()

    def cameras(self):
        return list_cameras()

    def mics(self) -> list[tuple[str, str]]:
        """(name, kind) of every USB microphone, for the chooser."""
        cameras = list_cameras()
        return [(m.name, mic_kind(m, cameras)) for m in list_mics()]

    def hotspot_password(self, cfg) -> str:
        from ..network import hotspot_password
        return hotspot_password(cfg)

    def hotspot_active(self) -> bool:
        return parse_hotspot_active(self._devices())

    def logs(self, lines: int) -> str:
        return _out(["journalctl", "--merge", "-n", str(lines), "--no-pager", "-o", "short",
                     "-u", "ezcam-*", "-u", "mediamtx"], timeout=15) or "No logs available."

    def timeline(self, lines: int) -> str:
        """The newest timeline lines (see ezcam.events), across restarts."""
        return format_timeline(_out(["journalctl", "--merge", "-t", IDENTIFIER, "-n", str(lines), "--no-pager", "-o", "json"],
                                    timeout=15))

    def log_chunks(self, span: str):
        """The whole journal for a time span (all services and the kernel), a piece at a time:
        kept logs can be far too large to hold in memory."""
        try:
            proc = subprocess.Popen(["journalctl", "--merge", *journal_args(span), "--no-pager", "-o", "short-iso"],
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError:
            yield b"No logs available.\n"
            return
        try:
            while chunk := proc.stdout.read(65536):
                yield chunk
        finally:
            proc.kill()
            proc.wait()

    def report(self) -> dict:
        """The stability report over the kept logs (last day and week), worked out every 5 minutes at most:
        a week of logs takes a while to read."""
        return self._slow.get("report", self._make_report)

    def _make_report(self) -> dict:
        now = time.time()
        fields = ["--no-pager", "-o", "json", "--output-fields=MESSAGE"]     # just the text and the time
        timeline = _out(["journalctl", "--merge", "-t", IDENTIFIER, "--since", "-7d", *fields], timeout=30)
        health = _out(["journalctl", "--merge", "-u", "ezcam-watchdog", "--since", "-7d", *fields], timeout=60)
        return build_report(timeline, health, now)

    def _camera(self) -> dict | None:
        cam = self.pipeline_state().get("camera")
        return cam if cam and cam.get("dev") else None

    def camera_controls(self):
        cam = self._camera()
        return (cam["name"], list_controls(cam["dev"])) if cam else (None, [])

    def set_camera_control(self, name: str, value: int) -> bool:
        cam = self._camera()
        if not cam or not set_control(cam["dev"], name, value):
            return False
        return self.save_camera_settings(camera_key(cam), {name: value})

    def camera_framerate(self) -> int | None:
        cam = self._camera()
        return saved_framerate(camera_key(cam)) if cam else None

    def set_camera_framerate(self, value: int | None) -> bool:
        cam = self._camera()
        if not cam:
            return False
        return self.save_camera_settings(camera_key(cam), {"framerate": value})

    def camera_audio_delay(self) -> int | None:
        cam = self._camera()
        return saved_audio_delay(camera_key(cam)) if cam else None

    def set_camera_audio_delay(self, ms: int) -> bool:
        cam = self._camera()
        if not cam:
            return False
        return self.save_camera_settings(camera_key(cam), {"audio_delay_ms": ms})

    def reset_camera_controls(self) -> bool:
        cam = self._camera()
        if not cam:
            return False
        reset_to_defaults(cam["dev"])
        return self.save_camera_settings(camera_key(cam), {})

    def twitch_control(self) -> dict:
        return read_json(TWITCH_CONTROL, {"manual": False, "stop_backup": 0})

    def set_twitch_control(self, data: dict) -> None:
        write_json_atomic(TWITCH_CONTROL, data)

    _sync_thread = None

    def sync_state(self) -> dict:
        return read_json(SYNC_STATE, {"state": "idle"})

    def start_sync(self, cfg) -> bool:
        """Measure in the background; one test at a time, and only while the camera streams."""
        if self._sync_thread is not None and self._sync_thread.is_alive():
            return False
        if self.pipeline_state().get("status") != "starting" or not (self.path_info() or {}).get("ready"):
            return False
        enc = from_dict(read_json(ENCODER_CACHE, {"kind": "software"}))
        own = self.camera_audio_delay()
        self._sync_thread = threading.Thread(target=run_measurement, args=(cfg, enc), daemon=True,
                                             kwargs={"current_ms": own if own is not None else cfg.audio_delay_ms})
        self._sync_thread.start()
        return True

    def camera_controls_path(self) -> Path:
        from ..camctl import STORE
        return STORE

    def overlays_dir(self) -> Path:
        return OVERLAYS_DIR

    def viewer_seen(self) -> bool:
        return VIEWER_SEEN.exists()

    # ---- the kill switch ----
    def stream_off(self) -> bool:
        return killswitch.is_off()

    def set_stream_off(self, off: bool) -> None:
        killswitch.set_off(off)

    def cut_stream(self) -> int:
        return killswitch.cut()

    def brb_state(self) -> dict:
        return read_json(BRB_STATE, {"on": False})

    def set_brb_state(self, data: dict) -> None:
        write_json_atomic(BRB_STATE, data)

    def send_video_command(self, command: str) -> bool:
        return send(VIDEO_CONTROL_PORT, command)

    def audio_state(self) -> dict:
        return read_json(AUDIO_STATE, {})

    def recordings_dir(self) -> Path:
        return RECORDINGS_DIR

    # ---- Workspace ----
    def workspace_queue(self):
        from ..workspace import Queue
        return Queue(WORKSPACE_DIR / "queue.json")

    def workspace_sources(self) -> Path:
        return WORKSPACE_DIR / "sources"

    def saved_dir(self) -> Path:
        return SAVED_DIR

    def live_state(self) -> dict:
        from ..live import LIVE_STATE
        return read_json(LIVE_STATE, {})

    def workspace_busy(self):
        from ..workspace import busy
        return busy()

    def workspace_speed(self) -> dict:
        return read_json(WORKSPACE_DIR / "speed.json", {})

    # ---------- privileged: asked of the root helper (ezcam.actions), never done here ----------

    def save_settings(self, text: str) -> ApplyResult | None:
        """Save the settings file; None when the helper didn't (nothing changed then)."""
        r = ask("save_settings", text=text)
        if not r.get("ok"):
            return None
        return ApplyResult(load_saved(SAVED_CONFIG).config, set(r["changed"]), list(r["warnings"]))

    def save_camera_settings(self, camera: str, changes: dict) -> bool:
        """Keep settings for one camera (None removes one; no changes at all forgets the camera)."""
        return bool(ask("camera_settings", camera=camera, changes=changes).get("ok"))

    def start_workspace(self) -> bool:
        return bool(ask("workspace_start").get("ok"))

    def stop_workspace(self) -> bool:
        return bool(ask("workspace_stop").get("ok"))

    def workspace_add_job(self, stream: dict, trim: tuple[float, float], settings: dict, delete_originals: bool) -> dict:
        """{"ok": True, "job": ...} or {"ok": False, "error": "gone"|...}."""
        return ask("workspace_add", stream_id=stream["id"], trim=list(trim), settings=settings,
                   delete_originals=delete_originals)

    def workspace_remove_job(self, job_id: str) -> bool:
        return bool(ask("workspace_remove", id=job_id).get("ok"))

    def delete_recordings(self, names: list[str]) -> int | None:
        """How many were deleted; None when the helper couldn't."""
        return ask("delete_recordings", names=names).get("deleted")

    def delete_saved(self, names: list[str]) -> int | None:
        return ask("delete_saved", names=names).get("deleted")

    def recordings(self) -> list[dict]:
        from ..live import LIVE_PERIODS, load_periods
        return list_recordings(RECORDINGS_DIR, periods=load_periods(LIVE_PERIODS))

    def disk(self) -> dict:
        return disk_usage(RECORDINGS_DIR)

    def devices_report(self) -> str:
        return devices_report(cameras=[(c.name, c.dev) for c in list_cameras()])

    def run_actions(self, actions, cfg) -> bool:
        # The helper reads the saved settings itself; the page only says what to redo.
        return bool(ask("run_actions", actions=list(actions)).get("ok"))

    def version(self) -> str:
        return read_build_info()["version"]

    def update_state(self) -> dict:
        return {**read_json(UPDATE_STATE, {}), **read_json(BOOT_STATE, {})}

    def start_update_check(self) -> bool:
        return bool(ask("update_check").get("ok"))

    def start_update_install(self) -> bool:
        return bool(ask("update_install").get("ok"))

    def start_go_back(self, version: str) -> bool:
        # Checked against the offered list here, and again by the helper.
        return bool(ask("go_back", version=version).get("ok"))

    def reboot_soon(self) -> bool:
        return bool(ask("reboot").get("ok"))
