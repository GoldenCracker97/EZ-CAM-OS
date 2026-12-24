"""A status page with made-up sample data, for the browser checks in this folder (and pictures).

Run from the repository root: python3 tests/ui/sample_server.py [port]. Nothing here talks to a
real box; the WiFi name and everything else are samples.
"""
import os
import random
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from flask import request  # noqa: E402
from test_web import FakeSystem  # noqa: E402
from ezcam import camctl  # noqa: E402
from ezcam.config import Config, save_atomic, to_text  # noqa: E402
from ezcam.web import create_app  # noqa: E402

port = int(sys.argv[1]) if len(sys.argv) > 1 else 8090
f = FakeSystem(Path(tempfile.mkdtemp()))
save_atomic(f.saved, to_text(Config(wifi_ssid="Home", wifi_password="hunter22", twitch_mode="manual", live_detection="twitch",
                                     twitch_channel="sample_channel", twitch_client_id="sampleid", twitch_client_secret="samplesecret")))
f.live = {"on": True, "since": time.time() - 4325, "source": "twitch", "problem": None}
t0 = time.monotonic()
f.pipeline_state = lambda: {
    "status": "starting", "camera": {"id": "x", "name": "Cam Link 4K", "kind": "camlink", "width": 1920,
                                     "height": 1080, "fps": 60.0, "pixfmt": "YUYV", "interlaced": False},
    "camera_fallback": False, "camera_setting": "auto", "audio": {"kind": "usb-mic", "name": "AT2020USB+"},
    "audio_fallback": False, "audio_setting": "auto", "encoder": "vaapi"}
f.path_info = lambda: {"ready": True, "readers": [{"type": "rtspSession", "id": "a"}],
                       "bytesReceived": int((time.monotonic() - t0) * 12_000_000 / 8)}
f.outside_readers = lambda: [{"kind": "rtsp", "address": "192.168.1.20"}]
f.uptime_s = lambda: 3 * 3600 + 12 * 60
f.version = lambda: "v0.2.6"
f.update = {"installed": "v0.2.6", "latest": "v0.2.6", "available": False, "can_install": False, "reason": "",
            "phase": "idle", "checked_at": 9e9, "booted": "v0.2.6", "accepted": "v0.2.6", "previous": "v0.2.5",
            "older": ["v0.1.9", "v0.1.7"]}
f.health_state = lambda: {
    "at": time.time(), "cpu_percent": 38.4, "temp_c": 47.2, "mem_used_mb": 1320, "mem_total_mb": 7798, "wifi_dbm": -41,
    "stream": {"camera_fps": 60.0, "encode_fps": 60.0, "repeated": 0, "dropped": 0, "seconds": 5, "stutter": False,
               "expected_fps": 60.0}}
f.timeline = lambda lines: ("2026-12-20 09:14:30    Box started: version v0.2.6\n"
                            "2026-12-20 09:14:36    Stream starting: Cam Link 4K, 1920x1080 at 60 fps (YUYV)\n")
f.audio_state = lambda: {"at": time.time(), "peak_db": round(-14 + random.random() * 6, 1),
                         "rms_db": round(-24 + random.random() * 6, 1)}
BRIO = (ROOT / "tests" / "test_camctl.py").read_text().split('BRIO = """')[1].split('"""')[0].replace("\\t", "\t")
controls = camctl.list_controls("/dev/video0", run=lambda a, **k: SimpleNamespace(returncode=0, stdout=BRIO, stderr=""))
f.camera_controls = lambda: ("Logitech BRIO", controls)
f.set_camera_control = lambda n, v: True
# Workspace samples: a finished 4-hour stream, the piece being recorded now, and one saved video.
rec = f.recordings_dir()
s0 = time.mktime((2026, 12, 21, 16, 33, 0, 0, 0, -1))
s1 = float(int(time.time() - 4325))
pieces = [("2026-12-21_16-33-00-000000.mp4", s0, s0 + 4 * 3600, 33_000_000_000),
          (time.strftime("%Y-%m-%d_%H-%M-%S-000000.mp4", time.localtime(s1)), s1, time.time(), 2_000_000_000)]
for name, a, e, _ in pieces:
    (rec / name).write_bytes(b"x")
    os.utime(rec / name, (e, e))


def keep_recording():
    while True:
        os.utime(rec / pieces[1][0])
        time.sleep(4)


threading.Thread(target=keep_recording, daemon=True).start()
f.recs = [{"name": n, "start": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(a)), "size": z, "start_ts": a,
           "end": e, "current": i == 1, "live": True} for i, (n, a, e, z) in enumerate(pieces)][::-1] + [
    {"name": "2026-12-20_10-00-00-000000.mp4", "start": "2026-12-20 10:00:00", "size": 4_500_000_000,
     "start_ts": 1_797_759_600.0, "end": 1_797_760_190.0, "current": False}]
from ezcam.workspace import Queue  # noqa: E402
(f.saved_dir() / "2026-12-20_1000-1009_archive.mp4").write_bytes(b"v" * 1000)
Queue(f.tmp / "workspace" / "queue.json").save([{
    "id": "sample", "stream_id": "2026-12-20_10-00-00-000000", "stream_start_ts": 1_797_759_600.0,
    "pieces": ["2026-12-20_10-00-00-000000.mp4"], "trim": [0, 590], "state": "done", "percent": 100,
    "settings": {"preset": "archive", "resolution": "720p30", "codec": "hevc", "mbps": 2.5},
    "delete_originals": False, "output": "2026-12-20_1000-1009_archive.mp4", "size": 190_000_000,
    "estimate_bytes": 196_000_000, "error": None, "left_s": 0}])
app = create_app(f)


@app.get("/sample/version/<version>")
def set_version(version):
    """For the checks: as if the box had been updated."""
    f.version = lambda: version
    return "ok"


@app.after_request
def collect_errors(response):
    """For the checks: the page's script notes its own errors (window.pageErrors)."""
    if request.path == "/static/app.js" and response.status_code == 200:
        response.direct_passthrough = False
        response.set_data(b"window.pageErrors = []; addEventListener('error', (e) => pageErrors.push(e.message)); "
                          b"addEventListener('unhandledrejection', (e) => pageErrors.push(String(e.reason)));\n" + response.get_data())
    return response


app.run(port=port, threaded=True)
