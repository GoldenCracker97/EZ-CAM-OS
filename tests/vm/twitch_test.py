#!/usr/bin/env python3
"""Runs inside the test VM, as root: straight to Twitch with the page's own button, to a second stream server
that plays Twitch: first a good one, then one that refuses the key."""
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from break_it import ask, check, failed, now, said, wait

SLOW, KEY, WORK = int(os.environ.get("SLOW", "1")), "live_test_0123456789", Path("/run/twitch-test")
# readTimeout: this VM needs a while until the first picture is encoded.
BASE = "logLevel: warn\nreadTimeout: 120s\nrtsp: false\nhls: false\nwebrtc: false\nsrt: false\nmoq: false\nrtmp: true\nrtmpAddress: 127.0.0.1:1935\n" \
       "api: true\napiAddress: 127.0.0.1:19997\npaths:\n  all_others:\n"
REFUSES = "authMethod: internal\nauthInternalUsers:\n- user: someone\n  pass: else\n  permissions:\n  - action: publish\n" \
          "- user: any\n  ips: ['127.0.0.1']\n  permissions:\n  - action: api\n"


def twitch(config):
    WORK.mkdir(exist_ok=True)
    (WORK / "server.yml").write_text(config)
    server = subprocess.Popen(["/usr/local/bin/mediamtx", str(WORK / "server.yml")], cwd=WORK, stdout=open(WORK / "log", "a"), stderr=subprocess.STDOUT)
    time.sleep(2 * SLOW)
    return server


def arrives():
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:19997/v3/paths/get/app/{KEY}", timeout=5) as r:
            d = json.load(r)
        return d if d.get("ready") and d.get("bytesReceived") else None
    except OSError:
        return None


def status():
    return json.loads(ask("/api/status", timeout=60)[1] or b"{}")


def main() -> int:
    server = twitch(BASE)
    before = status()["settings"]
    try:
        answer = ask("/api/settings", {"twitch_mode": "manual", "twitch_server": "rtmp://127.0.0.1/app", "twitch_stream_key": KEY, "twitch_bitrate_mbps": 1})
        check("the Twitch settings are saved", answer[0] == 200 and json.loads(answer[1])["ok"], answer)
        check("the page is ready to go live", wait(lambda: status()["twitch_label"].startswith("Ready"), 60 * SLOW) is not None, status()["twitch_label"])
        t0 = now()
        ask("/api/twitch", {"action": "start"})
        took = wait(arrives, 60 * SLOW)
        got = arrives() or {}
        check("Go live: picture and sound arrive at Twitch" + (f" after {took:.0f} s" if took else ""),
              took is not None and len(got.get("tracks", [])) == 2, (got, said(t0), (WORK / "log").read_text()[-400:]))
        first = got.get("bytesReceived", 0)
        time.sleep(10 * SLOW)
        check("and keep coming", (arrives() or {}).get("bytesReceived", 0) > first)
        s = status()
        check("the page says that the box is live", s["twitch_live"] and s["twitch_label"] == "Live from the box", s["twitch_label"])

        server.terminate()
        server.wait()
        server = twitch(REFUSES + BASE)                       # as with a wrong stream key
        took = wait(lambda: any("not live on Twitch" in w for w in status()["warnings"]), 60 * SLOW + 60)
        check("a refused key: the page says that it is not live" + (f" after {took:.0f} s" if took else ""), took is not None, (status()["twitch_label"], said(t0)))
        server.terminate()
        server.wait()
        server = twitch(BASE)
        took = wait(lambda: status()["twitch_label"] == "Live from the box" and arrives(), 60 * SLOW + 90)
        check("taken again: live again" + (f" after {took:.0f} s" if took else ""), took is not None, (status()["twitch_label"], said(t0)))

        ask("/api/twitch", {"action": "stop"})
        took = wait(lambda: not arrives() and not status()["twitch_live"], 30 * SLOW)
        check("Stop ends it", took is not None, status()["twitch_label"])
        journal = subprocess.run("journalctl -b --no-pager -o cat | grep -c -- " + KEY[:-3], shell=True, capture_output=True, text=True).stdout.strip()
        check("the stream key is nowhere in the logs", journal == "0", journal)
    finally:
        server.kill()
        ask("/api/settings", {"twitch_mode": "off", "twitch_server": before["twitch_server"], "remove_twitch_key": True})
    print("FAILED: " + "; ".join(failed) if failed else "Straight to Twitch works from the button to the end.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
