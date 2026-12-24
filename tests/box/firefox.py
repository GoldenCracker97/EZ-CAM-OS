#!/usr/bin/env python3
"""Runs in the container: the live preview in a real Firefox for 40 seconds, with only the page's login.

Every other browser check uses Chromium. Firefox counts no frames for a live connection, and that made
the page think the picture was frozen and start it again every 26 seconds, on a real box.
"""
import json
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PORT = 8095
PREFS = """user_pref("network.proxy.type", 0);
user_pref("network.http.phishy-userpass-length", 255);
user_pref("media.autoplay.default", 0);
"""
LOOK = """const v = document.querySelector('#preview_video'), n = document.querySelector('#preview_note');
return {width: v.videoWidth, note: n.hidden ? '' : n.textContent, playing: !v.paused,
        asked: performance.getEntriesByType('resource').filter((r) => r.name.includes('/api/preview')).length};"""


class Marionette:
    """Firefox's own remote control: JSON messages with their length in front."""

    def __init__(self, port=2828):
        for _ in range(120):
            try:
                self.s = socket.create_connection(("127.0.0.1", port), 60)
                break
            except OSError:
                time.sleep(0.5)
        self.n = 0
        self.receive()
        self("WebDriver:NewSession", {"capabilities": {"alwaysMatch": {"acceptInsecureCerts": True}}})

    def receive(self):
        size = b""
        while not size.endswith(b":"):
            size += self.s.recv(1)
        data = b""
        while len(data) < int(size[:-1]):
            data += self.s.recv(65536)
        return json.loads(data)

    def __call__(self, command, params=None):
        self.n += 1
        message = json.dumps([0, self.n, command, params or {}])
        self.s.sendall(f"{len(message)}:{message}".encode())
        _kind, _id, error, result = self.receive()
        if error:
            raise RuntimeError(f"{command}: {error.get('message')}")
        return result


def main():
    profile = Path(tempfile.mkdtemp())
    (profile / "user.js").write_text(PREFS)
    page = subprocess.Popen([sys.executable, ROOT / "tests/ui/preview_server.py", str(PORT), "vp8"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    fox = subprocess.Popen(["firefox-esr", "--headless", "--marionette", "--profile", profile],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(5)
        drive = Marionette()
        drive("WebDriver:Navigate", {"url": f"http://x:page-pw@127.0.0.1:{PORT}/api/status"})
        drive("WebDriver:Navigate", {"url": f"http://127.0.0.1:{PORT}/#live"})
        started, asked, state = None, None, {}
        end = time.time() + 75
        while time.time() < end and (started is None or time.time() - started < 40):
            time.sleep(2)
            state = drive("WebDriver:ExecuteScript", {"script": LOOK, "args": []})["value"]
            if started is None and state["width"] and not state["note"]:
                started, asked = time.time(), state["asked"]
        if started is None:
            print(f"FAIL the preview never played in Firefox: {state}")
            return 1
        steady = state["asked"] == asked and state["width"] > 0 and not state["note"]
        print(f"{'ok  ' if steady else 'FAIL'} the preview plays in Firefox and stays connected for 40 seconds: "
              f"started {state['asked'] - asked} more times, {state}")
        return 0 if steady else 1
    finally:
        for p in (fox, page):
            p.terminate()
            try:
                p.wait(20)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    sys.exit(main())
