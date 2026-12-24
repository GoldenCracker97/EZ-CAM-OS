#!/usr/bin/env python3
"""Runs in the container: the whole page in a real Firefox, then the live preview for 40 seconds, with only the page's login.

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


def walk_through(drive):
    """The whole computer page: every tab and topic, copying the address, a saved setting. No errors."""
    failed = 0
    js = lambda script, *args: drive("WebDriver:ExecuteScript", {"script": script, "args": list(args)})["value"]      # noqa: E731
    find = lambda css: next(iter(drive("WebDriver:FindElement", {"using": "css selector", "value": css})["value"].values()))      # noqa: E731

    def check(name, ok, detail=""):
        nonlocal failed
        failed += not ok
        print(f"{'ok  ' if ok else 'FAIL'} Firefox: {name}{'' if ok else ': ' + str(detail)[:500]}", flush=True)

    def click(css):
        drive("WebDriver:ElementClick", {"id": find(css)})
        time.sleep(0.4)
    server = subprocess.Popen([sys.executable, ROOT / "tests/ui/sample_server.py", "8096"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(3)
        drive("WebDriver:SetWindowRect", {"width": 1300, "height": 950})
        drive("WebDriver:Navigate", {"url": "http://127.0.0.1:8096/#live"})
        time.sleep(3)
        check("the status is shown", js("return document.querySelector('#live').textContent") == "Streaming", js("return document.querySelector('#live').textContent"))
        for tab in ("settings", "recordings", "system", "live"):
            click(f"#tab-{tab}")
            wide = js("return document.documentElement.scrollWidth - innerWidth")
            shown = js("return [...document.querySelectorAll('.panel')].filter((e) => !e.hidden).map((e) => e.id)")
            check(f"the {tab} tab opens and fits", shown == [f"panel-{tab}"] and wide <= 0, (shown, wide))
        js("location.hash = '#live/address'")
        time.sleep(0.5)
        click("#copy")
        time.sleep(1)
        js("const t = document.createElement('textarea'); t.id = 'paste_here'; t.style.cssText = 'position:fixed;top:0;left:0;width:300px;height:80px;z-index:99999'; document.body.append(t); t.focus()")
        drive("WebDriver:ElementSendKeys", {"id": find("#paste_here"), "text": "\ue009v\ue000"})
        time.sleep(0.5)
        pasted = js("const t = document.querySelector('#paste_here'), v = t.value; t.remove(); return v")
        check("Copy gives the real address", pasted.startswith("rtsp") and pasted.endswith("/camera") and "PASSWORD" not in pasted, repr(pasted))
        js("location.hash = '#settings/stream'")
        time.sleep(0.5)
        field = find("[name=video_bitrate_mbps]")
        drive("WebDriver:ElementClear", {"id": field})
        drive("WebDriver:ElementSendKeys", {"id": field, "text": "14"})
        time.sleep(0.5)
        check("a change brings up the save bar", js("return !document.querySelector('#savebar').hidden"), js("return document.querySelector('#savebar_text').textContent"))
        click("#savebar_save")
        drive("WebDriver:AcceptAlert")                       # the sample box is live, so it asks first
        time.sleep(5)                                        # it says "Saved." for three seconds first
        sent = js("return performance.getEntriesByType('resource').some((r) => r.name.endsWith('/api/settings'))")
        kept = js("return document.querySelector('[name=video_bitrate_mbps]').value")
        check("and is saved", sent and kept == "14" and js("return document.querySelector('#savebar').hidden"), (sent, kept))
        errors = js("return window.pageErrors || ['not counted']")
        check("no errors on the page", not errors, errors)
    finally:
        server.terminate()
        server.wait(20)
    return failed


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
        failed = walk_through(drive)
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
            return 1 + failed
        steady = state["asked"] == asked and state["width"] > 0 and not state["note"]
        print(f"{'ok  ' if steady else 'FAIL'} the preview plays in Firefox and stays connected for 40 seconds: "
              f"started {state['asked'] - asked} more times, {state}")
        return failed + (not steady)
    finally:
        for p in (fox, page):
            p.terminate()
            try:
                p.wait(20)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    sys.exit(main())
