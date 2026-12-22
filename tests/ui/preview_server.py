"""The real stream server with a stand-in camera, behind the real status page, for preview.js.

python3 tests/ui/preview_server.py <page port> <h264|hevc>. The stream has a password and
encryption, and the page has a password of its own ("page-pw"). SIGUSR1 restarts the stream
server and the camera, like a settings change does on the box. Needs scripts/fetch-mediamtx.sh.
"""
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from test_web import FakeSystem  # noqa: E402
from ezcam.config import Config, save_atomic, to_text  # noqa: E402
from ezcam.mediamtx import publish_url, render_config  # noqa: E402
from ezcam.preview import build_preview_command  # noqa: E402
from ezcam.tls import ensure_certificate  # noqa: E402
from ezcam.web import create_app  # noqa: E402

port, codec = int(sys.argv[1]), sys.argv[2]
tmp = Path(tempfile.mkdtemp())
cfg = Config(wifi_ssid="Home", web_password="page-pw", stream_password="Stream-pw&1", stream_encryption=True,
             video_codec=codec)
key, cert = ensure_certificate(tmp / "tls", "ezcam", [])
make = tmp / "preview.sh"
make.write_text("#!/bin/sh\nexec " + shlex.join(build_preview_command(cfg)) + "\n")
make.chmod(0o755)
(tmp / "mediamtx.yml").write_text(render_config(cfg, key, cert).replace("/usr/bin/python3 -m ezcam.preview", str(make)))
video = (["-c:v", "libx265", "-x265-params", "log-level=error:keyint=30:bframes=0"] if codec == "hevc"
         else ["-c:v", "libx264", "-tune", "zerolatency", "-profile:v", "high", "-bf", "0", "-g", "30"])
CAMERA = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-re", "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=30",
          "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", *video, "-preset", "ultrafast", "-pix_fmt", "yuv420p",
          "-c:a", "aac", "-ac", "2", "-f", "rtsp", "-rtsp_transport", "tcp", publish_url(cfg)]
running = []


def start():
    running.append(subprocess.Popen([ROOT / "os/system/mkosi.extra/usr/local/bin/mediamtx", tmp / "mediamtx.yml"],
                                    stdout=open(tmp / "server.log", "ab"), stderr=subprocess.STDOUT))
    time.sleep(1.5)
    running.append(subprocess.Popen(CAMERA, stdout=open(tmp / "camera.log", "ab"), stderr=subprocess.STDOUT))


def stop():
    for p in running[::-1]:
        p.terminate()
    for p in running:
        p.wait(10)
    running.clear()


def end(*_):
    stop()
    os._exit(0)


signal.signal(signal.SIGUSR1, lambda *_: (stop(), start()))
signal.signal(signal.SIGTERM, end)
start()
f = FakeSystem(tmp)
save_atomic(f.saved, to_text(cfg))
f.pipeline_state = lambda: {
    "status": "starting", "camera": {"id": "x", "name": "Cam Link 4K", "kind": "camlink", "width": 1280, "height": 720,
                                     "fps": 30.0, "pixfmt": "YUYV", "interlaced": False},
    "camera_fallback": False, "camera_setting": "auto", "audio": {"kind": "usb-mic", "name": "AT2020USB+"},
    "audio_fallback": False, "audio_setting": "auto", "encoder": "vaapi"}
f.path_info = lambda: {"ready": True, "readers": [], "bytesReceived": 1}
create_app(f).run(port=port, threaded=True)
