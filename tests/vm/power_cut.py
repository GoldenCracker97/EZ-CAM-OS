#!/usr/bin/env python3
"""Runs inside the test VM, as root, for tests/vm/dev.py --power-cut: `write` keeps the box saving
until the plug is pulled, `look` checks at the next start what that left behind."""
import itertools
import json
import os
import ssl
import subprocess
import sys
import time
import urllib.request
from pathlib import Path


def sh(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, errors="replace").stdout.strip()


def write():
    ctx = ssl._create_unverified_context()
    for n in itertools.count():
        for path, data in (("/api/settings", {"audio_delay_ms": n % 2000}),
                           ("/api/camera/controls", {"name": "brightness", "value": n % 255})):
            try:
                urllib.request.urlopen(urllib.request.Request("https://127.0.0.1" + path, json.dumps(data).encode(),
                                                              {"Content-Type": "application/json"}), timeout=20, context=ctx).close()
            except OSError:
                pass


def look():
    for _ in range(90):
        if sh("systemctl", "is-active", "ezcam-web", "ezcam-watchdog", "mediamtx").split() == ["active"] * 3:
            break
        time.sleep(2)
    mounted, conf, controls = os.path.ismount("/data"), Path("/data/ezcam.conf"), Path("/data/camera-controls.json")
    text = conf.read_text() if conf.exists() else ""
    said = sh("journalctl", "-t", "ezcam-event", "-b", "-o", "cat", "--no-pager")
    unhappy = sh("systemctl", "--failed", "--no-legend", "--plain")
    try:
        controls_ok = not controls.exists() or isinstance(json.loads(controls.read_text()), dict)
    except ValueError:
        controls_ok = False
    problems = [name for name, ok in (
        ("the data partition is not there", mounted),
        ("the settings are not whole", "wifi_ssid = \n" not in text and all(x in text for x in ("wifi_ssid = ", "hostname = smoketest", "brb_enabled = true", "ssh_enabled = true"))),
        ("the camera's settings can't be read", controls_ok),
        ("the timeline says nothing about it", "last shutdown was not clean" in said),
        ("something failed to start", not unhappy)) if not ok]
    if problems:
        print("FAIL after the power cut: " + "; ".join(problems), said, unhappy, sep="\n")
    else:
        print(f"ok   after the power cut: settings whole ({text.split('audio_delay_ms = ')[1].split()[0]} saves), nothing failed to start")
    return len(problems)


if __name__ == "__main__":
    sys.exit(write() if sys.argv[1:] == ["write"] else look())
