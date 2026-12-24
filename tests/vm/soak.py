#!/usr/bin/env python3
"""Runs inside the test VM, as root: thousands of questions, saves and lost connections, as from pages left
open for days. Nothing may grow: memory, threads, open files.

    soak.py [MINUTES]
"""
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

CTX = ssl._create_unverified_context()
SERVICES = ("ezcam-web", "ezcam-actions", "ezcam-watchdog", "ezcam-netwatch", "mediamtx", "ezcam-pipeline")


def look() -> dict:
    found = {}
    for name in SERVICES:
        pid = subprocess.run(["systemctl", "show", "-p", "MainPID", "--value", name], capture_output=True, text=True).stdout.strip()
        status = Path(f"/proc/{pid}/status").read_text()
        found[name] = (int(pid), int(re.search(r"VmRSS:\s+(\d+)", status).group(1)) // 1024,
                       int(re.search(r"Threads:\s+(\d+)", status).group(1)), len(os.listdir(f"/proc/{pid}/fd")))
    return found


def ask(path, data=None):
    req = urllib.request.Request(f"https://127.0.0.1{path}", data=None if data is None else json.dumps(data).encode(),
                                 headers={"Content-Type": "application/json"} if data is not None else {})
    try:
        with urllib.request.urlopen(req, timeout=60, context=CTX) as r:
            return r.read()
    except (urllib.error.HTTPError, OSError) as e:
        return repr(e).encode()


def round_(n):
    for path in ("/api/status", "/", "/static/app.js", "/api/recordings", "/api/update", "/api/logs?view=timeline"):
        ask(path)
    ask("/api/settings", {"theme": ("default", "christmas")[n % 2]})
    for port in (80, 443):
        try:
            with socket.create_connection(("127.0.0.1", port), 10) as s:
                s.sendall(b"GET /api")
        except OSError:
            pass


def main() -> int:
    for _ in range(120):                                 # the services were restarted just now
        if ask("/api/status").startswith(b"{"):
            break
        time.sleep(2)
    end = time.monotonic() + 60 * float(sys.argv[1] if len(sys.argv) > 1 else 10)
    for n in range(20):
        round_(n)
    time.sleep(15)
    before, n = look(), 0
    while time.monotonic() < end:
        round_(n)
        n += 1
    time.sleep(40)                                       # connections that were left are let go of
    after = look()
    bad = False
    for name in SERVICES:
        (p0, mb0, t0, f0), (p1, mb1, t1, f1) = before[name], after[name]
        grew = p0 != p1 or mb1 > mb0 * 1.2 + 6 or t1 > t0 + 4 or f1 > f0 + 6
        bad |= grew
        print(f"{'FAIL' if grew else 'ok  '} {name}: {mb0} -> {mb1} MB, {t0} -> {t1} threads, {f0} -> {f1} open files"
              + (" (it was restarted)" if p0 != p1 else ""))
    print(f"{n} rounds")
    return bad


if __name__ == "__main__":
    sys.exit(main())
