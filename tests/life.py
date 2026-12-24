#!/usr/bin/env python3
"""A box's life in fast forward: weeks in a minute.

The real control logic (stream starter, watchdog, plug logic, settings logic, recording and Twitch
control, stop button) runs on a pretend box with its own clock. Random things happen to it: cameras
and microphones are plugged in and out, settings change, the stop button is pressed, the camera goes
dark, the stream server crashes or hangs, the clock is set, the box restarts. After each round it is
left alone for some minutes, and then it must do exactly what its settings say: the right camera, the
corner picture, sound, recording and Twitch as chosen, and no more restarts.

    python3 tests/life.py [seed] [rounds] [--say]

Pretended are only the edges: systemd, FFmpeg, the stream server's answers, and the USB devices.
"""
from __future__ import annotations

import io
import json
import logging
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import types
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
TMP = Path(tempfile.mkdtemp(prefix="ezcam-life-"))
STEP_S = 0.5


class Exec(BaseException):
    """The stream starter hands over to FFmpeg."""


class Killed(BaseException):
    """systemd ends the waiting stream starter."""


class Starter(threading.Thread):
    """ezcam.runner's real main(), run in turns with the rest of the pretend box."""

    def __init__(self):
        super().__init__(daemon=True)
        self.go, self.back = threading.Semaphore(0), threading.Semaphore(0)
        self.wake, self.killed, self.outcome = 0.0, False, None

    def run(self):
        self.go.acquire()
        try:
            runner.main()
        except Exec as e:
            self.outcome = ("exec", e.args[0])
        except Killed:
            self.outcome = ("killed", None)
        except BaseException:                          # noqa: BLE001 - shown as a finding
            self.outcome = ("crash", traceback.format_exc())
        self.back.release()

    def turn(self):
        self.go.release()
        self.back.acquire()

    def sleep(self, seconds: float):
        self.wake = W.mono + seconds
        self.back.release()
        self.go.acquire()
        if self.killed:
            raise Killed


class Answer(io.BytesIO):
    status = 200


class World:
    """The pretend box around the real code."""

    def __init__(self):
        self.mono, self.offset = 60.0, 1_798_000_000.0
        self.said: list[tuple[float, str, str]] = []
        self.numbers, self.plugged, self.dark = {}, {}, set()
        self.server_up, self.server_next, self.server_hung, self.deaf = False, 60.0, False, 0
        self.record = False
        self.state, self.next, self.starter = "down", 61.0, None       # the stream service
        self.command, self.uses, self.at, self.ends = [], {}, 0.0, None
        self.frames, self.bytes, self.dark_for, self.ready = 0, 0, 0.0, False
        self.out_s = 0.0                               # how much video FFmpeg has made
        self.auto_restarts = self.crashes = 0
        self.starts: list[float] = []
        self.mic = self.card = None
        self.twitch, self.twitch_changes = False, 0
        self.viewer_wanted, self.viewer_since, self.reconnect = False, None, 2     # OBS, and how long it takes to come back
        self.live, self.live_problem = False, None     # what Twitch or Streamlabs say
        self.heavy = self.was_heavy = False            # too much to do for 60 fps or HEVC; was_heavy: since the last settings change
        self.busy = self.idle = 0.0
        self.viewer_seen_at = self.opened_at = -1e9
        self.stood_in = False                          # the Twitch backup took over while OBS was really closed
        self.replug_at = None
        self.problems: list[str] = []

    # ---------- time ----------
    def sleep(self, seconds: float):
        t = threading.current_thread()
        if isinstance(t, Starter):
            t.sleep(seconds)
        else:
            self.advance(seconds)

    def advance(self, seconds: float):
        end = self.mono + seconds
        while self.mono < end - 1e-9:
            self.mono = min(end, self.mono + STEP_S)
            self.tick()

    def fps(self) -> float:
        return float(self.command[self.command.index("-framerate") + 1])

    def read_text(self, path: str) -> str:
        return f"cpu  {self.busy:.0f} 0 0 {self.idle:.0f} 0 0 0 0\n" if path == "/proc/stat" else ""

    def tick(self):
        load = 0.97 if self.heavy else 0.5
        self.busy, self.idle = self.busy + 400 * STEP_S * load, self.idle + 400 * STEP_S * (1 - load)
        if self.server_next is not None and self.mono >= self.server_next:
            self.server_next, self.server_up, self.server_hung = None, True, False
            cfg = load_saved(P.SAVED_CONFIG).config
            self.record = cfg.recording and cfg.recording_mode == "always"
            P.MEDIAMTX_CONFIG.write_text("")                       # as its unit does before each start
            os.utime(P.MEDIAMTX_CONFIG, (time.time(),) * 2)
        if self.replug_at is not None and self.mono >= self.replug_at:
            self.replug_at = None
            replug.main()
        if self.state == "down" and self.next is not None and self.mono >= self.next:
            self.start()
        elif self.state == "wait" and self.mono >= self.starter.wake:
            self.turn()
        elif self.state == "run":
            self.stream()
        if self.viewer_wanted and self.ready and not self.server_hung:
            self.viewer_since = self.viewer_since if self.viewer_since is not None else self.mono + self.reconnect
        else:
            self.viewer_since = None
        if self.viewer:
            self.viewer_seen_at = self.mono
            if self.mono - self.viewer_since >= 5:     # the watchdog looks every 2 seconds: a shorter visit it can't know of
                self.stood_in = False

    @property
    def viewer(self) -> bool:
        return self.viewer_since is not None and self.mono >= self.viewer_since

    # ---------- the stream service ----------
    def start(self):
        self.next, self.ready = None, False
        self.starter = Starter()
        self.starter.start()
        self.state = "wait"
        self.turn()

    def turn(self):
        self.starter.turn()
        if self.starter.outcome is None:
            return
        kind, value = self.starter.outcome
        if kind == "crash":
            self.problems.append("the stream starter crashed:\n" + value)
            self.state, self.next = "down", self.mono + 10
        elif kind == "exec":
            self.state, self.command, self.at, self.ends = "run", value, self.mono, None
            self.frames, self.bytes, self.dark_for, self.mic, self.card, self.out_s = 0, 0, 0.0, None, None, 0.0
            self.starts.append(self.mono)
            at = [value[i + 1] for i, a in enumerate(value) if a == "-i"]
            self.uses = {c.dev: self.numbers[c.usb_path] for c in CAMERAS.values() if c.dev in at}
            mics = {m.alsa_device: self.numbers[m.usb_path] for m in MICS.values() if m.alsa_device in at}
            self.uses.update(mics)
            if killswitch.is_off():
                self.problems.append("the stream was started although it is switched off")
            if workspace.busy() is not None:
                self.problems.append("the stream was started while the Workspace needs the chip")

    def device_there(self, dev: str) -> bool:
        path = next((d.usb_path for d in [*CAMERAS.values()] if d.dev == dev), None) or next(
            (m.usb_path for m in MICS.values() if m.alsa_device == dev), None)
        return self.plugged.get(path, False) and self.numbers[path] == self.uses[dev]

    def stream(self):
        """FFmpeg for half a second."""
        first = self.command[self.command.index("-i") + 1]
        broken = not self.device_there(first) or not self.server_up
        if self.ends is None and broken:
            self.ends = self.mono + 1
        if self.ends is not None and self.mono >= self.ends:
            return self.end(auto=True)
        if broken or self.server_hung or self.mono - self.at < 2:
            return
        if first in self.dark:
            self.dark_for += STEP_S
            if self.dark_for > 10:                     # the server gives up on a sender that says nothing
                self.ready, self.bytes = False, 0
            return
        in_step = self.mono - self.at - 2
        if self.dark_for:                              # after a dark camera its time stamps jump ahead
            self.out_s = in_step
        self.dark_for, self.ready = 0.0, True
        slow = self.heavy and (self.fps() > 30 or "hevc_vaapi" in self.command)
        speed = 0.6 if slow else 1.5 if in_step - self.out_s > 1 else 1        # too slow: it falls behind; else it catches up
        self.out_s += STEP_S * speed
        self.frames += int(self.fps() * STEP_S * speed)
        self.bytes += 700_000

    def end(self, auto: bool, delay: float = 0.0):
        self.ready = False
        if self.state == "wait" and self.starter.outcome is None:
            self.starter.killed = True
            self.starter.turn()
        self.auto_restarts += auto
        self.state, self.next = "down", self.mono + (min(10, 2 * self.auto_restarts) if auto else delay)

    # ---------- programs ----------
    def run(self, args, **_kw):
        done = types.SimpleNamespace(returncode=0, stdout="", stderr="")
        if args[0] != "systemctl":
            done.returncode = 1 if args[0] == "v4l2-ctl" else 0
            return done
        unit, verb = args[-1], next(a for a in args[1:] if not a.startswith("-"))
        if unit == "ezcam-pipeline.service":
            if verb == "stop":
                self.end(auto=False)
                self.state, self.next = "stopped", None
            elif verb == "restart" or (verb == "try-restart" and self.state != "stopped"):
                self.auto_restarts = 0
                self.end(auto=False, delay=1 if self.state == "run" else 0.5)
            elif verb == "start" and self.state in ("stopped", "down"):
                self.auto_restarts, self.state, self.next = 0, "down", self.mono + 0.5
        elif unit == "mediamtx.service" and verb in ("restart", "try-restart"):
            self.server_up, self.server_next = False, self.mono + 1
            if self.state != "stopped":                # PartOf=
                self.end(auto=False, delay=1.5)
        elif unit == "ezcam-twitch.service" and verb in ("start", "stop"):
            if verb == "start" and load_saved(P.SAVED_CONFIG).config.twitch_mode == "backup":
                self.stood_in = self.stood_in or not self.viewer_wanted or self.mono - self.opened_at < 30
                if not self.stood_in:                  # (then it goes on until OBS is connected again)
                    self.problems.append("the Twitch backup went live although OBS is there and only reconnecting")
            self.twitch_changes += self.twitch != (verb == "start")
            self.twitch = verb == "start"
        return done

    # ---------- the stream server's answers ----------
    def urlopen(self, req, timeout=2, **_kw):
        url, method, data = (req, "GET", None) if isinstance(req, str) else (req.full_url, req.get_method(), req.data)
        if not self.server_up:
            raise urllib.error.URLError("refused")
        if self.server_hung or self.deaf:
            self.deaf = max(0, self.deaf - 1)
            self.sleep(timeout)
            raise TimeoutError("no answer")
        path = url.split("/v3/", 1)[1]
        if path == "paths/get/camera":
            out = {"name": "camera", "ready": self.ready, "bytesReceived": self.bytes, "readers": []}
        elif path == "config/paths/get/camera":
            out = {"record": self.record}
        elif path == "config/paths/patch/camera":
            self.record = json.loads(data).get("record", self.record)
            out = {}
        elif path.endswith("/list"):
            items = []
            if path.startswith("srtconns") and self.viewer:
                items.append({"id": "v", "state": "read", "path": "camera", "remoteAddr": "10.0.0.5:5000"})
            if path.startswith("rtspssessions" if load_saved(P.SAVED_CONFIG).config.stream_encryption else "rtspsessions") \
                    and self.state == "run" and self.ready:
                items.append({"id": "p", "state": "publish", "path": "camera", "remoteAddr": "127.0.0.1:5"})
            out = {"items": items}
        elif "/kick/" in path and method == "POST":
            if self.state == "run":
                self.end(auto=True)
            out = {}
        else:
            raise AssertionError(f"not pretended: {method} {url}")
        return Answer(json.dumps(out).encode())

    def send(self, port: int, command: str) -> bool:
        if self.state != "run" or self.mono - self.at < 3 or self.server_hung:
            return False
        if port == CONTROL_PORT:
            self.mic = command
        else:
            self.card = command
        return True

    def event(self, text: str, level: str = "info"):
        self.said.append((self.mono, " ".join(str(text).split()), level))
        if "--say" in sys.argv:
            print(f"      {self.mono:9.1f}  {level[0]} {text}")

    # ---------- devices ----------
    def plug(self, usb_path: str, there: bool):
        if self.plugged.get(usb_path) != there:
            self.plugged[usb_path] = there
            if there:
                self.numbers[usb_path] = str(int(self.numbers.get(usb_path, "0")) + 7)
            self.replug_at = self.mono + 1.5

    def cameras(self, *_a, **_k):
        return [c for c in CAMERAS.values() if self.plugged.get(c.usb_path)]

    def mics(self, *_a, **_k):
        return [m for m in MICS.values() if self.plugged.get(m.usb_path)]


W = World()
time.monotonic, time.time, time.sleep = (lambda: W.mono), (lambda: W.offset + W.mono), W.sleep
subprocess.run, urllib.request.urlopen = W.run, W.urlopen
os.path.ismount = lambda _p: True
os.fsync = lambda _fd: None


def _hand_over(_name, command):
    raise Exec(command)


os.execvp = _hand_over

import ezcam.paths as P  # noqa: E402

for _name, _value in list(vars(P).items()):
    if isinstance(_value, Path) and str(_value).startswith(("/run/ezcam", "/data")):
        setattr(P, _name, TMP / str(_value)[1:])
import ezcam.events  # noqa: E402

ezcam.events.event = W.event
import ezcam.devices as devices  # noqa: E402
from ezcam.devices import Camera, Mic, mic_id  # noqa: E402

CAMERAS = {
    "brio": Camera("046d:085e@2-4", "Logitech BRIO", "/dev/video0", "webcam", "2-4", "046d", "085e"),
    "c920": Camera("046d:082d@1-1", "HD Pro Webcam C920", "/dev/video4", "webcam", "1-1", "046d", "082d"),
    "link": Camera("0fd9:0066@2-1", "Cam Link 4K", "/dev/video8", "camlink", "2-1", "0fd9", "0066")}
MICS = {
    "at": Mic("AT2020USB", "AT2020USB+", "plughw:CARD=AT2020USB,DEV=0", "1-2", "0909", "001c"),
    "c920": Mic("C920", "HD Pro Webcam C920", "plughw:CARD=C920,DEV=0", "1-1", "046d", "082d"),
    "brio": Mic("BRIO", "Logitech BRIO", "plughw:CARD=BRIO,DEV=0", "2-4", "046d", "085e")}
devices.list_cameras, devices.list_mics = W.cameras, W.mics
devices.plug_number = lambda usb_path, *_a, **_k: W.numbers.get(usb_path)

import ezcam.camctl as camctl  # noqa: E402

camctl.STORE = TMP / "data/camera-controls.json"
from ezcam import apply, discovery, killswitch, network, replug, runner, status, workspace  # noqa: E402
from ezcam import watchdog as wd  # noqa: E402
from ezcam.audio import CONTROL_PORT  # noqa: E402
from ezcam.config import Config, load_saved, save_atomic, to_text  # noqa: E402
from ezcam.control import card_command, mic_command  # noqa: E402
from ezcam.encoder import EncoderChoice, from_dict, to_dict  # noqa: E402
from ezcam.modes import Mode  # noqa: E402
from ezcam.state import read_json, write_json_atomic  # noqa: E402

for _fn in (camctl.saved_framerate, camctl.saved_audio_delay, camctl.apply_saved):
    _fn.__defaults__ = tuple(camctl.STORE if isinstance(d, Path) else d for d in _fn.__defaults__ or ())
network.apply_network = discovery.publish = lambda *a, **k: True
wd._n_restarts = lambda *_a: W.auto_restarts
wd.cleanup = lambda *a, **k: 0
runner.query_modes = lambda dev: ([Mode("MJPG", 1920, 1080, fps) for fps in ([60.0, 30.0] if dev == "/dev/video0" else [30.0])]
                                  + [Mode("MJPG", 1280, 720, 30.0)], False)


def _encoder():
    if not P.ENCODER_CACHE.exists():
        write_json_atomic(P.ENCODER_CACHE, to_dict(EncoderChoice("vaapi", "iHD", mjpeg_hw_decode=True, hevc=True)))
    return from_dict(read_json(P.ENCODER_CACHE, {}))


runner._encoder = _encoder


class Listener:
    """FFmpeg's progress reports."""
    last = -99.0

    def wait(self, timeout: float):
        W.advance(timeout)
        if W.state != "run" or W.mono - W.at < 1 or W.mono - self.last < 5:
            return None
        self.last = W.mono
        return W.mono, {"frame": W.frames, "dup": 0, "drop": 0, "out_s": W.out_s}

    def frames(self):
        return W.frames if W.state == "run" and W.mono - W.at >= 1 else None


class Source:
    """What Twitch or Streamlabs say about being live."""

    def __init__(self, *_a):
        pass

    def start(self):
        pass

    stop = start

    def state(self, _now):
        return (None, W.live_problem) if W.live_problem else (W.live, None)


class Watchdog:
    """The real loop, one pass at a time."""

    def __init__(self):
        W.run(["systemctl", "--no-block", "stop", "ezcam-twitch.service"])
        P.NO_VIDEO.unlink(missing_ok=True)
        self.fixed = [wd.Safely(), wd.StallDetector(), wd.HealthReporter(read_text=W.read_text, temp=lambda: 50.0), Listener(),
                      wd.ViewerWatch(), wd.DeviceWatch(), wd.FpsGuard(), wd.CodecGuard(), wd.ViewerDropWatch(), wd.SrtWatch(),
                      wd.RecordingControl(wd._api_get_camera_config, wd._api_set_record), wd.TwitchRunner(run=W.run, restarts=lambda: 0),
                      wd.AudioLevels(), wd.RestartWatch()]
        self.moving = (W.mono, 0.0, None, False, 0.0)          # health logged, cleaned, srt, mic was silent, restarts looked at
        self.more = dict(pip_frames=wd.PipFrames(), live_watch=wd.LiveWatch(make_twitch=Source, make_streamlabs=Source), server=wd.ServerWatch(), no_video=wd.NoVideo(),
                         clock=wd.ClockWatch(), controls=wd.ControlsWatch(send=W.send), late=wd.LateVideo(), lag=wd.LagGuard())
        self.fixed[0].run = self._run

    def _run(self, name, fn, *args, default=None, now=None):
        try:
            return fn(*args)
        except Exception:                              # noqa: BLE001 - the real one goes on; here it is a finding
            W.problems.append(f"the watchdog's job “{name}” failed:\n{traceback.format_exc()}")
            return default

    def look(self):
        self.moving = wd._loop_once(*self.fixed, *self.moving, **self.more)


class Life:
    def __init__(self, seed: int):
        self.rnd = random.Random(seed)
        (TMP / "run/ezcam-page").mkdir(parents=True, exist_ok=True)
        (TMP / "run/ezcam").mkdir(parents=True, exist_ok=True)
        save_atomic(P.SAVED_CONFIG, to_text(Config(wifi_ssid="Home", stream_password="Stream-pw-1", twitch_stream_key="live_1")))
        for name in ("brio", "c920", "at"):
            W.plug({**CAMERAS, **MICS}[name].usb_path, True)
        self.watchdog = Watchdog()
        self.did: list[str] = []
        self.rounds = 0

    @property
    def cfg(self) -> Config:
        return load_saved(P.SAVED_CONFIG).config

    def pass_time(self, seconds: float):
        end = W.mono + seconds
        while W.mono < end:
            self.watchdog.look()

    # ---------- what happens to a box ----------
    def settings(self, **values):
        from ezcam.configsource import apply_text
        text = to_text(Config(**{**vars(self.cfg), **values}))
        changed = apply_text(text, P.SAVED_CONFIG).changed
        actions = apply.actions_for(changed)
        if actions:
            apply.run_actions(actions, self.cfg, run=W.run)
        if "pipeline" in actions:
            W.was_heavy = W.heavy                      # a settings change tries everything again

    def e_plug(self):
        path = self.rnd.choice([*CAMERAS.values(), *MICS.values()]).usb_path
        W.plug(path, not W.plugged.get(path))
        return f"{'plugged in' if W.plugged[path] else 'unplugged'} {path}"

    def e_quick_replug(self):
        paths = [p for p, there in W.plugged.items() if there]
        if not paths:
            return None
        used = [d.usb_path for d in CAMERAS.values() if d.dev in W.uses and d.usb_path in paths]
        path = self.rnd.choice(used if used and self.rnd.random() < 0.7 else paths)
        W.plug(path, False)
        W.advance(self.rnd.choice([0.5, 0.5, 1, 3]))
        W.plug(path, True)
        return f"unplugged for a moment {path}"

    def e_dark(self):
        dev = self.rnd.choice([*CAMERAS.values()]).dev
        W.dark ^= {dev}
        return f"{dev} {'gives no picture' if dev in W.dark else 'gives a picture'}"

    NAMES = [c.name for c in CAMERAS.values()]
    OPTIONS = {
        "camera": ["auto", "auto", *NAMES], "pip_camera": ["", *NAMES], "mic": ["auto", "auto", "none", "AT2020USB+", NAMES[1]],
        "video_codec": ["h264", "hevc"], "logo_enabled": [True, False], "brb_enabled": [True, False], "framerate": [None, None, 30, 60],
        "stream_encryption": [True, False], "srt_latency_ms": [120, 300, 800], "recording": [True, True, False],
        "recording_mode": ["always", "streaming"], "recording_file_minutes": [1, 60, 240],
        "twitch_mode": ["off", "manual", "backup", "always"], "twitch_stream_key": ["live_1", "live_2", "live_3", ""],
        "live_detection": ["off", "twitch", "streamlabs"], "live_record_only": [True, False], "live_backup_guard": [True, False],
        "twitch_backup_minutes": [1, 10], "mic_muted": [True, False], "mic_gain_db": [-6, 0, 9], "hostname": ["ezcam", "studio"]}
    OFTEN = ("camera", "pip_camera", "twitch_mode")

    def e_setting(self):
        name = self.rnd.choice([*self.OPTIONS, *self.OFTEN, *self.OFTEN])
        value = self.rnd.choice(self.OPTIONS[name])
        self.settings(**{name: value})
        return f"{name} = {value}"

    def another_setup(self):
        """No two boxes are set up alike."""
        self.settings(**{name: self.rnd.choice(values) for name, values in self.OPTIONS.items()})
        self.did.append(f"{W.mono:9.1f}  a new set of settings")

    def back_to_normal(self):
        """Most of the time a box streams, with OBS there. Left to chance, most rounds would pass with it switched off."""
        for wrong, mend in ((killswitch.is_off(), self.e_stop_button), (workspace.busy() is not None, self.e_workspace),
                            (not W.viewer_wanted, self.e_viewer)):
            if wrong and self.rnd.random() < 0.8:
                self.did.append(f"{W.mono:9.1f}  {mend()}")
        if self.rnd.random() < 0.7:
            W.dark.clear()
        if self.rnd.random() < 0.5:
            W.heavy = False
        if not W.cameras() and self.rnd.random() < 0.9:
            W.plug(self.rnd.choice([*CAMERAS.values()]).usb_path, True)

    def e_stop_button(self):
        off = not killswitch.is_off()
        killswitch.set_off(off)
        if off:
            control = read_json(P.TWITCH_CONTROL, {})
            write_json_atomic(P.TWITCH_CONTROL, {**control, "manual": False, "stop_backup": int(control.get("stop_backup") or 0) + 1})
            apply.run_actions(["pipeline"], self.cfg, run=W.run)
            killswitch.cut()
        return "stream switched " + ("off" if off else "on")

    def e_card(self):
        on = not read_json(P.BRB_STATE, {}).get("on")
        write_json_atomic(P.BRB_STATE, {"on": on})
        W.send(5556, card_command(on))
        return f"Be right back card {'on' if on else 'off'}"

    def e_go_live(self):
        control = read_json(P.TWITCH_CONTROL, {})
        write_json_atomic(P.TWITCH_CONTROL, {**control, "manual": not control.get("manual")})
        return f"Go live: {not control.get('manual')}"

    def e_viewer(self):
        W.viewer_wanted, W.reconnect, W.opened_at = not W.viewer_wanted, self.rnd.choice([1, 3, 11]), W.mono
        return f"OBS {'opened' if W.viewer_wanted else 'closed'}"

    def e_live(self):
        W.live, W.live_problem = self.rnd.choice([(True, None), (True, None), (False, None), (False, "Can't reach Twitch")])
        return f"live: {W.live_problem or W.live}"

    def e_heavy(self):
        W.heavy = not W.heavy
        W.was_heavy = W.was_heavy or W.heavy
        return f"{'too much' if W.heavy else 'not too much'} to do"

    def e_workspace(self):
        if workspace.busy() is None:
            workspace.set_busy({"job": "x"})
            W.run(["systemctl", "stop", "ezcam-pipeline.service"])
            return "the Workspace starts shrinking"
        workspace.clear_busy()
        W.run(["systemctl", "--no-block", "start", "ezcam-pipeline.service"])
        return "the Workspace is done"

    def e_server_crash(self):
        W.server_up, W.server_next = False, W.mono + 2
        return "the stream server crashed"

    def e_server_hang(self):
        W.server_hung = W.server_up
        return "the stream server hangs"

    def e_deaf(self):
        W.deaf = self.rnd.choice([1, 2, 3])
        return f"the stream server misses {W.deaf} questions"

    def e_ffmpeg_dies(self):
        if W.state == "run":
            W.crashes += 1
            W.end(auto=True)
        return "FFmpeg crashed"

    def e_clock(self):
        W.offset += self.rnd.choice([-86400, -40, 3, 3600, 400 * 86400]) + self.rnd.random() / 10
        return "the clock was set"

    def e_watchdog(self):
        self.watchdog = Watchdog()
        return "the watchdog restarted"

    def e_reboot(self):
        W.end(auto=False)
        shutil.rmtree(TMP / "run")
        (TMP / "run/ezcam-page").mkdir(parents=True)
        (TMP / "run/ezcam").mkdir(parents=True)
        W.offset, W.mono = W.offset + W.mono - 5, 5.0
        W.starts, W.said, W.replug_at, W.viewer_since, W.at = [], [], None, None, 0.0
        W.viewer_seen_at, W.opened_at, W.stood_in = -1e9, -1e9, False
        W.server_up, W.server_hung, W.deaf, W.server_next, W.record = False, False, 0, 8.0, False
        W.state, W.next, W.auto_restarts, W.twitch, W.crashes, W.was_heavy = "down", 9.0, 0, False, 0, W.heavy
        self.watchdog = Watchdog()
        return "the box restarted"

    EVENTS = {"plug": 6, "quick_replug": 5, "dark": 2, "setting": 10, "stop_button": 3, "card": 2, "go_live": 2, "viewer": 4, "live": 2, "heavy": 2,
              "workspace": 1, "server_crash": 1, "server_hang": 1, "deaf": 2, "ffmpeg_dies": 1, "clock": 1, "watchdog": 1, "reboot": 1}

    def happen(self):
        name = self.rnd.choices(list(self.EVENTS), list(self.EVENTS.values()))[0]
        what = getattr(self, "e_" + name)()
        if what:
            self.did.append(f"{W.mono:9.1f}  {what}")
            if "--say" in sys.argv:
                print("   *", self.did[-1])

    # ---------- what it must do then ----------
    def wrong(self, since: float) -> list[str]:
        cfg, state, cams, bad = self.cfg, read_json(P.PIPELINE_STATE, {}), W.cameras(), []
        starts = [t for t in W.starts if t > since]
        streams = W.state == "run" and W.ready
        if W.server_hung or not W.server_up:
            bad.append("the stream server was not brought back")
        if killswitch.is_off() or workspace.busy() is not None:
            if W.state == "run":
                bad.append("it streams although it must not")
            if W.twitch:
                bad.append("Twitch goes on although the stream is off")
            return bad
        if not cams:
            return bad + ([] if state.get("status") == "no_camera" else [f"no camera, but it says {state.get('status')}"])
        if W.state != "run":
            return bad + [f"no stream: {W.state}, {state.get('status')}"]
        named = [c for c in cams if c.name == cfg.camera]
        others = [c for c in cams if c.name != cfg.pip_camera] or cams
        may = named or [c for c in others if c.kind == "camlink"] or others
        used = next((c for c in CAMERAS.values() if c.dev == W.command[W.command.index("-i") + 1]), None)
        if used not in may:
            bad.append(f"it uses {used and used.name}, not {' or '.join(c.name for c in may)}")
        elif not W.device_there(used.dev):
            bad.append("it holds a camera that was plugged in again since")
        corner = next((c for c in cams if c.name == cfg.pip_camera and c != used), None)
        in_corner = (state.get("pip") or {}).get("dev")
        if (corner.dev if corner else None) != in_corner:
            bad.append(f"corner: {in_corner}, not {corner and corner.name}")
        elif corner and not W.device_there(corner.dev):
            bad.append("the corner camera was plugged in again since")
        off = state.get("extras_off") or read_json(P.HWDECODE_STATE, {}).get("off") or not _encoder().mjpeg_hw_decode
        excused = self.watchdog.more["late"].excused_at               # once an hour; then at the next ordinary start
        if off and W.crashes < 3 and not (excused and W.mono - excused < 3700):
            bad.append("extras or hardware decoding stay switched off")
        elif off:                                      # rightly: then there is no corner and no card to check
            return bad
        if (P.FPS_LIMIT.exists() or P.HEVC_SLOW.exists()) and not W.was_heavy:
            bad.append("frame rate or HEVC lowered for no reason")
        if W.heavy and used and used.dev not in W.dark and streams:
            if "hevc_vaapi" in W.command:
                bad.append("HEVC, although the box can't keep up with it")
            if W.fps() > 30 and cfg.framerate is None:
                bad.append("60 fps, although the box can't keep up with them")
        far = read_json(P.HEALTH_STATE, {}).get("behind_s") or 0
        if far > (250 if W.heavy and W.fps() > 30 else 9):
            bad.append(f"the stream is {far} s behind")
        if cfg.framerate == 60 and used and used.dev == "/dev/video0" and W.fps() != 60:
            bad.append("60 fps were chosen, and it gives 30")
        why = replug.reason(state, cfg, cams, W.mics(), plugged=lambda path: W.numbers.get(path))
        if why:
            bad.append(f"it should have restarted: {why}")
        heard = (state.get("audio") or {}).get("id")
        mics, on_cameras = W.mics(), {c.usb_path for c in cams}
        # Automatic: a microphone of its own first, else the streaming camera's; never one of an idle webcam.
        fit = ([] if cfg.mic == "none" else [m for m in mics if m.name == cfg.mic] or [m for m in mics if m.usb_path not in on_cameras]
               or [m for m in mics if used and m.usb_path == used.usb_path])
        if heard not in ([mic_id(m) for m in fit] or [None]):
            bad.append(f"it listens to {heard}, not {' or '.join(m.name for m in fit) or 'nothing'} (mic = {cfg.mic})")
        if used and used.dev in W.dark:
            if len(starts) > 6:
                bad.append(f"{len(starts)} tries in a few minutes with a dark camera")
            if W.twitch:
                bad.append("Twitch goes on without a picture")
            return bad
        if not streams:
            return bad + ["no picture, though the camera works"]
        if len(starts) > W.heavy:                      # overloaded with 60 fps the user chose: now and then, to catch up
            bad.append(f"it restarted {len(starts)} more times with nothing going on")
        key = bool(cfg.twitch_stream_key)
        manual = bool(read_json(P.TWITCH_CONTROL, {}).get("manual"))
        if cfg.twitch_mode != "backup" and W.twitch != (key and (cfg.twitch_mode == "always" or cfg.twitch_mode == "manual" and manual)):
            bad.append(f"Twitch is {'on' if W.twitch else 'off'} with mode {cfg.twitch_mode}, key {key}, Go live {manual}")
        if cfg.twitch_mode == "backup" and W.twitch and (W.viewer or W.mono - W.viewer_seen_at > cfg.twitch_backup_minutes * 60 + 10):
            bad.append("the Twitch backup goes on although OBS is there, or for too long")
        known = cfg.live_detection != "off" and not W.live_problem
        wanted = W.live if known and cfg.live_record_only else W.viewer
        if W.record != (cfg.recording and (cfg.recording_mode == "always" or wanted)):
            bad.append(f"recording is {W.record}: {cfg.recording}, {cfg.recording_mode}, viewer {W.viewer}, "
                       f"live {W.live if known else 'unknown'}, only while live {cfg.live_record_only}")
        if W.mic != mic_command(cfg):
            bad.append(f"the microphone is at {W.mic}, not {mic_command(cfg)}")
        card = card_command(bool(read_json(P.BRB_STATE, {}).get("on")))
        if cfg.brb_enabled and W.card != card:
            bad.append(f"the Be right back card: {W.card}, not {card}")
        return bad

    def page(self) -> list[str]:
        """Does the status page tell the truth?"""
        cfg, state, cams, bad = self.cfg, read_json(P.PIPELINE_STATE, {}), W.cameras(), []
        info = {"ready": W.ready, "bytesReceived": W.bytes, "readers": []}
        now = status.pipeline_now(state, killswitch.is_off(), workspace.busy() is not None, W.ready)
        s = status.summarize(cfg, now, {"source": "saved", "warnings": []}, info, None, W.mono, 12.0 if W.ready else 0.0,
                             health=status.health_summary(read_json(P.HEALTH_STATE, {}), time.time()), outside=self.viewers())
        shown = next((w for w in ("None", "null", "undefined", "nan") if any(w in v.split() for v in s.values() if isinstance(v, str))), None)
        if shown:
            bad.append(f"a text says {shown}: {[v for v in s.values() if isinstance(v, str)]}")
        dark = W.state == "run" and W.command[W.command.index("-i") + 1] in W.dark
        want = ("off" if killswitch.is_off() else "workspace" if workspace.busy() is not None else "no_camera" if not cams
                else "no_signal" if dark else "streaming")
        if s["camera_status"] != want:
            bad.append(f"it says {s['camera_status']}, but it is {want}")
        if s["twitch_live"] != W.twitch or s["streamlabs_connected"] != W.viewer:
            bad.append(f"it says Twitch {s['twitch_live']}, OBS {s['streamlabs_connected']}; it is {W.twitch}, {W.viewer}")
        corner_missing = bool(cfg.pip_camera) and want in ("streaming", "no_signal") and not state.get("pip")
        may = {"restarted": True, "corner": corner_missing, "Restart the box to try them again": W.crashes >= 3,
               "silent": W.mono - W.at > 55, "Frame rate lowered": W.was_heavy, "HEVC could not keep up": W.was_heavy,
               "stuttering": W.heavy, "frames per second": W.heavy, "seconds behind": W.heavy}
        for warning in s["warnings"]:
            if not any(ok for word, ok in may.items() if word in warning):
                bad.append(f"a warning out of nowhere: {warning}")
        if corner_missing and not any("corner" in w for w in s["warnings"]):
            bad.append("the corner is empty and nothing explains it")
        return bad

    def viewers(self):
        try:
            return status.outside_readers()
        except Exception:                                  # noqa: BLE001 - not what is tested here
            return None

    # What must never touch a running stream.
    HARMLESS = ("viewer", "deaf", "card", "watchdog")

    def harmless(self) -> list[str]:
        before, twitch, live_now = len(W.starts), W.twitch_changes, W.twitch
        name = self.rnd.choice(self.HARMLESS)
        what = getattr(self, "e_" + name)()
        self.did.append(f"{W.mono:9.1f}  (alone) {what}")
        self.pass_time(40)
        bad = []
        if len(W.starts) != before:
            bad.append(f"the stream was restarted because {what}")
        if live_now and name == "deaf" and W.twitch_changes != twitch:
            bad.append(f"the broadcast to Twitch was cut because {what}")
        return bad

    def round(self) -> list[str]:
        self.did = self.did[-30:]
        if self.rounds % 6 == 0:
            self.another_setup()
        self.rounds += 1
        self.back_to_normal()
        for _ in range(self.rnd.randint(1, 5)):
            self.happen()
            self.pass_time(self.rnd.choice([0, 0, 1, 2, 5, 12, 40]))
        self.pass_time(140)
        since = W.mono
        self.pass_time(200)
        bad = [*dict.fromkeys(W.problems), *self.wrong(since), *self.page()]
        lines = [t for t in W.said if t[0] > since]
        used_dark = W.state == "run" and W.command[W.command.index("-i") + 1] in W.dark
        catching_up = W.heavy and any("restarting it to catch up" in t[1] for t in lines)     # with 60 fps the user chose
        if len(lines) > (8 if catching_up else 6 if used_dark else 3):
            bad.append(f"{len(lines)} timeline lines with nothing going on: {[t[1] for t in lines][:5]}")
        if not bad and W.state == "run" and W.ready and self.rnd.random() < 0.5:
            bad += self.harmless()
        W.problems = []
        return bad


def main(argv: list[str]) -> int:
    numbers = [int(a) for a in argv if a.isdigit()]
    seed, rounds = (numbers + [1, 100][len(numbers):])[:2]
    logging.disable(logging.CRITICAL)
    life, found, began = Life(seed), 0, W.offset + W.mono
    life.pass_time(60)
    for n in range(rounds):
        bad = life.round()
        if bad:
            found += 1
            print(f"FAIL seed {seed}, round {n + 1}:")
            for b in bad:
                print("     -", b)
            print("     What happened before:")
            for d in life.did[-12:]:
                print("       ", d)
            for t in W.said[-14:]:
                print(f"        | {t[0]:9.1f}  {t[1][:150]}")
            if found >= 3:
                break
    days = abs(W.offset + W.mono - began) / 86400
    print(f"{'ok  ' if not found else 'FAIL'} seed {seed}: {n + 1} rounds, {len(W.starts)} stream starts since the last restart, "
          f"{found} with something wrong" + (f" ({days:.1f} days on its clock)" if days < 60 else ""))
    shutil.rmtree(TMP, ignore_errors=True)
    return bool(found)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
