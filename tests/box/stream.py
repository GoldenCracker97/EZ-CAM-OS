#!/usr/bin/env python3
"""Runs in the container with the box's own FFmpeg: what differs between FFmpeg versions, on the real
stream server. Prints ok or FAIL for each check.

- FFmpeg stops at once when asked. Version 7 only looked every 5 seconds with our old settings, which
  version 6 on the development machine never showed.
- Recording settings change while a viewer watches, and the viewer keeps the stream.
"""
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from ezcam import mediamtx, watchdog  # noqa: E402
from ezcam.config import Config  # noqa: E402
from ezcam.devices import AudioSource  # noqa: E402
from ezcam.encoder import SOFTWARE  # noqa: E402
from ezcam.modes import Mode  # noqa: E402
from ezcam.pipeline import build_ffmpeg_command  # noqa: E402

failed = False


def check(name, ok, detail=""):
    global failed
    failed |= not ok
    print(f"{'ok  ' if ok else 'FAIL'} {name}{': ' + str(detail) if detail != '' else ''}", flush=True)


def our_command(url):
    """The box's real command, with a test picture and tone in place of the camera and microphone."""
    cmd = build_ffmpeg_command("/dev/video0", Mode("YUYV", 640, 360, 30.0), False, AudioSource("silent", None), SOFTWARE, 2, url=url)
    at = cmd.index("-i") + 1
    start = max(i for i in range(at) if cmd[i] == "-f")
    return cmd[:start] + ["-re", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=30"] + cmd[at + 1:]


def main():
    tmp = Path(tempfile.mkdtemp())
    os.path.ismount = lambda p: True                     # the data partition
    watchdog.event = lambda *a: None
    cfg = Config(recording=False)
    (tmp / "server.yml").write_text(mediamtx.render_config(cfg, "k", "c", data_ok=True).replace("/data/recordings", str(tmp)))
    server = subprocess.Popen([ROOT / "os/system/mkosi.extra/usr/local/bin/mediamtx", tmp / "server.yml"], cwd=tmp,
                              stdout=open(tmp / "server.log", "w"), stderr=subprocess.STDOUT)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", 9997), 0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    camera = None
    try:
        took = []
        for after in (2.0, 3.1, 4.3):
            camera = subprocess.Popen(our_command("rtsp://127.0.0.1:8554/camera"), stderr=open(tmp / "camera.log", "a"))
            time.sleep(after)
            if camera.poll() is not None:
                check("the box's command runs with this FFmpeg", False, (tmp / "camera.log").read_text()[-600:])
                return 1
            asked = time.monotonic()
            camera.terminate()
            camera.wait(20)
            took.append(round(time.monotonic() - asked, 1))
        check("the stream stops within a second when asked", max(took) < 1.0, f"{took} s")

        camera = subprocess.Popen(our_command("rtsp://127.0.0.1:8554/camera"), stderr=open(tmp / "camera.log", "a"))
        time.sleep(4)
        viewer = subprocess.Popen(["ffmpeg", "-nostdin", "-loglevel", "error", "-rtsp_transport", "tcp", "-i",
                                   "rtsp://127.0.0.1:8554/camera", "-t", "14", "-map", "0:v", "-f", "null", "-", "-progress", tmp / "seen"])
        time.sleep(2)
        control = watchdog.RecordingControl(watchdog._api_get_camera_config, watchdog._api_set_record)
        for name, cfg, want in (("on", Config(), True), ("shorter files", Config(recording_file_minutes=5), True),
                                ("always", Config(recording_mode="always"), True), ("off", Config(recording=False), False)):
            sent = mediamtx.apply_recording(cfg)
            control.update(time.monotonic(), cfg, True, True)
            time.sleep(1.5)
            state = watchdog._api_get_camera_config() or {}
            check(f"recording {name}, without a restart", sent and state.get("record") is want, state.get("recordSegmentDuration"))
        viewer.wait(30)
        frames = [int(l.split("=")[1]) for l in (tmp / "seen").read_text().split() if l.startswith("frame=")][-1]
        check("the viewer kept the stream all the while", viewer.returncode == 0 and frames > 360, f"{frames} of about 420 frames")
        check("recordings were made", len(list(tmp.rglob("*.mp4"))) >= 2)
    finally:
        for p in (camera, server):
            if p and p.poll() is None:
                p.terminate()
                p.wait(20)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
