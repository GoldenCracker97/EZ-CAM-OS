#!/usr/bin/env python3
"""Runs in the container: the status page in Safari's engine (WebKitGTK's little browser), as on an iPhone.

Every other browser check uses Chromium, and one uses Firefox. Safari has rules of its own: it lets a page
copy only right after the tap, and it is what every browser on an iPhone uses.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PORT, DRIVER = 8111, 8112
URL = f"http://127.0.0.1:{PORT}/"
IPHONE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
          "Version/26.0 Mobile/15E148 Safari/604.1")
failed = []


def check(name, ok, detail=""):
    print(f"{'ok  ' if ok else 'FAIL'} {name}{'' if ok else ': ' + str(detail)[:700]}", flush=True)
    if not ok:
        failed.append(name)


class Browser:
    def __init__(self, agent, width, height):
        binary = next(Path("/usr/lib").rglob("MiniBrowser"))
        got = self.call("POST", "/session", {"capabilities": {"alwaysMatch": {"webkitgtk:browserOptions": {
            "binary": str(binary), "args": ["--automation", f"--user-agent={agent}"]}}}})
        self.id = got["sessionId"]
        self("POST", "/window/rect", {"width": width, "height": height})
        # The window has a toolbar: make it so big that the page itself gets the wanted size.
        w, h = self.js("return [innerWidth, innerHeight]")
        self("POST", "/window/rect", {"width": width + width - w, "height": height + height - h})

    def call(self, method, path, data=None):
        req = urllib.request.Request(f"http://127.0.0.1:{DRIVER}{path}", method=method,
                                     data=None if data is None else json.dumps(data).encode(), headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)["value"]
        except urllib.error.HTTPError as e:
            raise RuntimeError(e.read().decode()[:600]) from None

    def __call__(self, method, path, data=None):
        return self.call(method, f"/session/{self.id}{path}", data)

    def open(self, url):
        self("POST", "/url", {"url": url})

    def js(self, script, *args):
        return self("POST", "/execute/sync", {"script": script, "args": list(args)})

    def click(self, css):
        """A real click, with what a real one allows (copying, sound)."""
        el = next(iter(self("POST", "/element", {"using": "css selector", "value": css}).values()))
        self("POST", f"/element/{el}/click", {})

    def text(self, css):
        return self.js("return document.querySelector(arguments[0]).textContent", css)

    def close(self):
        self.call("DELETE", f"/session/{self.id}")


def main():
    os.environ.setdefault("DISPLAY", ":77")
    quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    screen = subprocess.Popen(["Xvfb", ":77", "-screen", "0", "1600x1300x24"], **quiet)
    server = subprocess.Popen([sys.executable, ROOT / "tests/ui/sample_server.py", str(PORT)], **quiet)
    env = {**os.environ, "WEBKIT_DISABLE_COMPOSITING_MODE": "1", "WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS": "1", "HOME": tempfile.mkdtemp()}
    driver = subprocess.Popen(["WebKitWebDriver", f"--port={DRIVER}"], env=env, **quiet)
    time.sleep(3)
    try:
        b = Browser(IPHONE, 393, 659)
        b.open(URL)
        time.sleep(4)
        check("an iPhone gets the phone page", b.js("return document.body.dataset.view") == "phone")
        check("it shows the box's status", b.text("#live") == "Streaming", b.text("#live"))
        # This browser's window can't be narrower than its toolbar; Chromium checks the exact size (tests/ui).
        size = b.js("return [innerWidth, innerHeight]")
        check("the page is about as small as on an iPhone", size[0] < 460 and abs(size[1] - 659) < 3, size)
        for tab in ("live", "recordings", "settings", "system"):
            b.click(f"#tab-{tab}")
            time.sleep(0.6)
            over = b.js("const e = document.documentElement; return [e.scrollWidth - innerWidth, e.scrollHeight - innerHeight]")
            check(f"nothing scrolls on {tab}", over[0] <= 0 and over[1] <= 0, over)
        tabs = b.js("return Object.fromEntries([...document.querySelectorAll('.card')].map((c) => [c.id.slice(5), c.dataset.tab]))")
        bad = []
        for card in tabs:
            b.js("location.hash = arguments[0]", f"#{tabs[card]}/{card}")
            time.sleep(0.5)
            over = b.js("const e = document.documentElement, c = document.querySelector('.card.open'); "
                        "return [e.scrollWidth - innerWidth, e.scrollHeight - innerHeight, c ? c.scrollWidth - c.clientWidth : 0, c ? c.id : '']")
            if over[0] > 0 or over[1] > 0 or over[2] > 1:
                bad.append((card, over))
        check(f"nor on any of the {len(tabs)} cards", len(tabs) > 15 and not bad, bad)

        b.js("location.hash = '#live/address'")
        time.sleep(0.8)
        b.click("#copy")
        time.sleep(1.5)
        check("Copy works in Safari's engine", b.text("#copy") in ("Copied", "Copy"), b.text("#copy"))
        # What a paste gives: into a field of the page, with the keyboard.
        b.js("const t = document.createElement('textarea'); t.id = 'paste_here'; t.style.cssText = 'position:fixed;top:0;left:0;width:300px;height:80px;z-index:99999'; document.body.append(t);")
        b.click("#paste_here")
        el = next(iter(b("POST", "/element", {"using": "css selector", "value": "#paste_here"}).values()))
        b("POST", f"/element/{el}/value", {"text": "\ue009v\ue000"})
        time.sleep(0.5)
        pasted = b.js("return document.querySelector('#paste_here').value")
        check("and gives the real address", pasted.startswith("rtsp") and pasted.endswith("/camera") and "PASSWORD" not in pasted, repr(pasted))
        b.js("document.querySelector('#paste_here').remove()")

        b.js("location.hash = '#live'")
        time.sleep(0.5)
        b.click("#ph_mute")
        time.sleep(1)
        check("Mute works", b.text("#ph_mute") == "Unmute", b.text("#ph_mute"))
        errors = b.js("return window.pageErrors || ['not counted']")
        check("no errors on the page", not errors, errors)
        b.close()

        b = Browser("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Safari/605.1.15", 1280, 860)
        b.open(URL + "#settings/stream")
        time.sleep(4)
        check("a Mac gets the computer page", b.js("return document.body.dataset.view") == "desktop")
        b.js("const f = document.querySelector('[name=video_bitrate_mbps]'); f.value = '14'; f.dispatchEvent(new Event('input', {bubbles: true}))")
        time.sleep(0.3)
        check("the save bar comes up", b.js("return !document.querySelector('#savebar').hidden") and "1 change" in b.text("#savebar_text"), b.text("#savebar_text"))
        errors = b.js("return window.pageErrors || ['not counted']")
        check("no errors on the computer page", not errors, errors)
        b.close()
    finally:
        for p in (driver, server, screen):
            p.terminate()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
