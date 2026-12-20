"""A status page with made-up sample data, for the browser checks in this folder (and pictures).

Run from the repository root: python3 tests/ui/sample_server.py [port]. Nothing here talks to a
real box; the WiFi name and everything else are samples.
"""
import random
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from test_web import FakeSystem  # noqa: E402
from ezcam import camctl  # noqa: E402
from ezcam.config import Config, save_atomic, to_text  # noqa: E402
from ezcam.web import create_app  # noqa: E402

port = int(sys.argv[1]) if len(sys.argv) > 1 else 8090
f = FakeSystem(Path(tempfile.mkdtemp()))
save_atomic(f.saved, to_text(Config(wifi_ssid="Home", wifi_password="hunter22", twitch_mode="manual")))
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
f.version = lambda: "v0.2.0"
f.update = {"installed": "v0.2.0", "latest": "v0.2.0", "available": False, "can_install": False, "reason": "",
            "phase": "idle", "checked_at": 9e9, "booted": "v0.2.0", "accepted": "v0.2.0", "previous": "v0.1.9",
            "older": ["v0.1.9", "v0.1.7"]}
f.health_state = lambda: {
    "at": time.time(), "cpu_percent": 38.4, "temp_c": 47.2, "mem_used_mb": 1320, "mem_total_mb": 7798, "wifi_dbm": -41,
    "stream": {"camera_fps": 60.0, "encode_fps": 60.0, "repeated": 0, "dropped": 0, "seconds": 5, "stutter": False,
               "expected_fps": 60.0}}
f.timeline = lambda lines: ("2026-12-20 09:14:30    Box started: version v0.2.0\n"
                            "2026-12-20 09:14:36    Stream starting: Cam Link 4K, 1920x1080 at 60 fps (YUYV)\n")
f.audio_state = lambda: {"at": time.time(), "peak_db": round(-14 + random.random() * 6, 1),
                         "rms_db": round(-24 + random.random() * 6, 1)}
BRIO = (ROOT / "tests" / "test_camctl.py").read_text().split('BRIO = """')[1].split('"""')[0].replace("\\t", "\t")
controls = camctl.list_controls("/dev/video0", run=lambda a, **k: SimpleNamespace(returncode=0, stdout=BRIO, stderr=""))
f.camera_controls = lambda: ("Logitech BRIO", controls)
f.set_camera_control = lambda n, v: True
create_app(f).run(port=port)
