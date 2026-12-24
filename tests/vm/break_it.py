#!/usr/bin/env python3
"""Runs inside the test VM, as root: breaks a streaming box on purpose, one way after the other, and
checks that it mends itself in time.

    python3 /run/break_it.py            everything
    python3 /run/break_it.py kill clock only these
"""
import json
import os
import re
import signal
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from ezcam.status import fetch_path_info

SLOW = int(os.environ.get("SLOW", "1"))                     # a VM without KVM is several times slower
RUN_BY = {"stream": "ezcam-pipeline", "server": "mediamtx", "page": "ezcam-web", "watchdog": "ezcam-watchdog",
          "network": "ezcam-netwatch", "helper": "ezcam-actions"}
CTX = ssl._create_unverified_context()
failed = []


def sh(*cmd, timeout=60):
    return subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout).stdout.strip()


def pid(name):
    return int(sh("systemctl", "show", "-p", "MainPID", "--value", RUN_BY[name]) or 0)


def ask(path, data=None, timeout=15):
    """(status, answer) of the box's own page; (0, reason) when it doesn't answer."""
    req = urllib.request.Request(f"https://127.0.0.1{path}", data=None if data is None else json.dumps(data).encode(),
                                 headers={"Content-Type": "application/json"} if data is not None else {})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except OSError as e:
        return 0, str(e)


def flows(seconds=4 * SLOW):
    """Video arrives at the stream server right now."""
    a = (fetch_path_info() or {})
    time.sleep(seconds)
    b = (fetch_path_info() or {})
    return bool(b.get("ready")) and b.get("bytesReceived", 0) > a.get("bytesReceived", 0) > 0


def wait(what, limit):
    """Seconds until `what` is true, or None."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < limit:
        if what():
            return time.monotonic() - t0
        time.sleep(1)
    return None


def now():
    """This moment, as the journal knows it: not by the clock, which one of the tests turns back."""
    return re.search(r"cursor: (.*)", sh("journalctl", "-n", "0", "--show-cursor", "--no-pager")).group(1)


def said(since):
    """The timeline since then."""
    return [x for x in sh("journalctl", "-t", "ezcam-event", "--after-cursor", since, "-o", "cat", "--no-pager").splitlines()
            if not x.startswith("-- ")]


def check(name, ok, detail=""):
    print(f"{'ok  ' if ok else 'FAIL'} {name}{'' if ok else ': ' + str(detail)[:600]}", flush=True)
    if not ok:
        failed.append(name)


def back(name, limit=60 * SLOW):
    t0 = now()
    took = wait(flows, limit)
    check(f"{name}: the stream is back" + (f" after {took:.0f} s" if took else ""), took is not None, said(t0)[-6:])


# ---------- the ways to break it ----------

def kill():
    """Each part of the box ends without warning."""
    for name in RUN_BY:
        old = pid(name)
        os.kill(old, signal.SIGKILL)
        took = wait(lambda: pid(name) not in (0, old), 30 * SLOW)
        check(f"killed the {name}: it is started again", took is not None)
    back("everything was killed")
    check("the page answers", wait(lambda: ask("/api/status")[0] == 200, 30 * SLOW) is not None, ask("/api/status"))


def freeze():
    """Each part of the box stops working but does not end."""
    t0 = now()
    os.kill(pid("server"), signal.SIGSTOP)
    took = wait(lambda: any("stream server no longer answers" in line for line in said(t0)), 60 * SLOW)
    check("a frozen stream server is noticed", took is not None, said(t0))
    back("a frozen stream server")
    os.kill(pid("stream"), signal.SIGSTOP)
    time.sleep(12)
    back("a frozen FFmpeg", 90 * SLOW)
    old = {n: pid(n) for n in ("page", "watchdog", "network")}
    for p in old.values():
        os.kill(p, signal.SIGSTOP)
    for n, p in old.items():
        took = wait(lambda: pid(n) not in (0, p), 150)
        check(f"a frozen {n} service is restarted", took is not None)
    check("the page answers again", wait(lambda: ask("/api/status")[0] == 200, 60 * SLOW) is not None)
    t0 = now()
    manager = int(sh("systemctl", "show", "-p", "MainPID", "--value", "NetworkManager.service"))
    os.kill(manager, signal.SIGSTOP)
    answers = []
    for _ in range(40):
        at = time.monotonic()
        answers.append((ask("/api/status", timeout=30)[0], time.monotonic() - at))
        time.sleep(1)
    os.kill(manager, signal.SIGCONT)
    slow = sum(1 for status, took in answers if status != 200 or took > 3 * SLOW)
    check(f"NetworkManager hangs: the page goes on answering ({slow} of 40 slow)", slow <= 5, answers)
    check("and that is not taken for a lost network", not any("otspot" in line for line in said(t0)), said(t0))


def clock():
    """The box's clock is set, as when the network time arrives after a start with a wrong clock."""
    sh("timedatectl", "set-ntp", "false")
    for step, restarts in ((3600, True), (-7200, True), (1, False), (-1, False), (3600, True)):
        old, up, t0 = pid("stream"), time.monotonic(), now()
        time.clock_settime(time.CLOCK_REALTIME, time.time() + step)
        if restarts:
            took = wait(lambda: pid("stream") not in (0, old), 40)
            check(f"clock set by {step} s: the stream restarts", took is not None, said(t0))
            back(f"clock set by {step} s")
            check("and only once", sum("clock was set" in line for line in said(t0)) == 1, said(t0))
        else:
            time.sleep(8)
            check(f"clock set by {step} s: the stream goes on", flows() and pid("stream") == old, said(t0))
        while time.monotonic() - up < 20:
            time.sleep(1)
    sh("timedatectl", "set-ntp", "true")


def dark():
    """The camera stops sending pictures, as when it is switched off behind a capture stick."""
    dev = json.loads(Path("/run/ezcam/pipeline.json").read_text())["camera"]["dev"]
    drop = lambda percent: sh("v4l2-ctl", "-d", dev, "-c", f"percentage_of_dropped_buffers={percent}")      # noqa: E731
    # Without KVM the encoder is far too slow and the stream minutes behind (a real box would lower its frame
    # rate, see watchdog.LagGuard): only a fresh one shows the dark camera soon.
    sh("systemctl", "restart", "ezcam-pipeline.service")
    back("a fresh stream", 60 * SLOW)
    t0 = now()
    drop(100)
    wait(lambda: not flows(8), 120 * SLOW)                       # without KVM a minute of pictures is still queued up
    dark_at = time.monotonic()
    took = wait(lambda: any("No video for over 10s" in line for line in said(t0)), 45)
    check("a camera without pictures: the stream is restarted" + (f" after {took:.0f} s" if took else ""), took is not None, said(t0))
    took = wait(lambda: any("Still no video" in line for line in said(t0)), 100 + 40 * SLOW)
    check(f"after some tries the box says that it keeps quiet ({time.monotonic() - dark_at:.0f} s)", took is not None, said(t0))
    n = len(said(t0))
    time.sleep(130)
    check("no more lines while it stays dark", len(said(t0)) == n, said(t0)[n:])
    drop(0)
    back("the camera sends pictures again", 120 * SLOW)
    check("and says that it is back", wait(lambda: any("sends video again" in line for line in said(t0)), 20) is not None, said(t0)[-3:])
    off = json.loads(Path("/run/ezcam/extras.json").read_text()).get("off")
    check("the picture's extras are not switched off for it", not off and "-filter_complex" in Path(f"/proc/{pid('stream')}/cmdline").read_text(), off)


def full():
    """The drive is full to the last byte."""
    filler, conf = Path("/data/filler"), Path("/data/ezcam.conf")
    before = conf.read_text()
    subprocess.run("dd if=/dev/zero of=/data/filler bs=1M 2>/dev/null; dd if=/dev/zero of=/data/filler2 bs=4k 2>/dev/null", shell=True)
    status, answer = ask("/api/settings", {"video_bitrate_mbps": 9})
    check("a full drive: a save says what is wrong", status in (200, 400) and b"aved" in answer, (status, answer))
    name = next(line for line in before.splitlines() if line.startswith("wifi_ssid = "))
    check("the settings are whole", name in conf.read_text() and len(conf.read_text()) >= len(before) - 5, conf.read_text()[:300])
    check("the page answers", ask("/api/status")[0] == 200 and ask("/api/recordings")[0] == 200)
    back("a full drive", 60 * SLOW)
    filler.unlink()
    Path("/data/filler2").unlink(missing_ok=True)
    status, answer = ask("/api/settings", {"video_bitrate_mbps": 11})
    check("with space again it saves", status == 200 and "video_bitrate_mbps = 11" in conf.read_text(), (status, answer))
    back("after the save")


def network():
    """The network cable is pulled for two minutes."""
    nic = re.search(r"dev (\S+)", sh("ip", "route", "show", "default")).group(1)       # not a radio of the pretend WiFi
    t0, old = now(), pid("stream")
    sh("ip", "link", "set", nic, "down")
    time.sleep(120)
    lines = said(t0)
    sh("ip", "link", "set", nic, "up")
    radio = any((p / "phy80211").exists() for p in Path("/sys/class/net").iterdir())            # left by the pretend WiFi
    then = "starting the EZCam-Setup hotspot" if radio else "no WiFi"
    check("no network: said once", sum("connection lost" in x for x in lines) == 1 and sum(then in x for x in lines) == 1, lines)
    check("the stream itself went on", pid("stream") == old and flows())
    took = wait(lambda: any("Network connected" in x for x in said(t0)), 60)
    check("the network is back", took is not None, said(t0))


def services():
    """The system's own services restart under the box."""
    t0 = now()
    sh("systemctl", "restart", "systemd-journald")
    sh("systemctl", "restart", "NetworkManager")
    time.sleep(20)
    check("journal and NetworkManager restarted: no false alarm", not any("lost" in x or "hotspot" in x for x in said(t0)), said(t0))
    check("the stream server's log is followed again",
          wait(lambda: "journalctl -u mediamtx -f" in sh("pgrep", "-af", "journalctl"), 30) is not None)
    for _ in range(6):
        sh("systemctl", "restart", "mediamtx")
        time.sleep(1)
    back("the stream server restarted six times in a row")


def crowd():
    """Many clients at once: silent ones, polling ones, and saves from several devices."""
    import socket
    silent = []
    for _ in range(60):
        s = socket.create_connection(("127.0.0.1", 443))
        silent.append(s)
    results = []

    def poll():
        for _ in range(5):
            results.append(ask("/api/status")[0])
    threads = [threading.Thread(target=poll) for _ in range(8)]
    t0 = time.monotonic()
    [t.start() for t in threads]
    [t.join() for t in threads]
    took = time.monotonic() - t0
    check(f"60 silent and 8 busy clients: 40 answers in {took:.0f} s", results == [200] * 40 and took < 40 * SLOW, results)
    [s.close() for s in silent]
    changes = [{"audio_delay_ms": 110}, {"recording_keep_hours": 12}, {"mic_gain_db": 4}, {"recording_max_gb": 33},
               {"live_keep_days": 9}, {"theme": "christmas"}]
    threads = [threading.Thread(target=ask, args=("/api/settings", c, 60)) for c in changes]
    [t.start() for t in threads]
    [t.join() for t in threads]
    text = Path("/data/ezcam.conf").read_text()
    lost = [c for c in changes for k, v in c.items() if f"{k} = {v}" not in text]
    check("six saves at the same moment: none is lost", not lost, lost)
    back("after the crowd")


WAYS = {f.__name__: f for f in (kill, services, crowd, clock, full, freeze, dark, network)}


def main():
    names = [n for n in sys.argv[1:] if n in WAYS] or list(WAYS)
    sh("sh", "-c", "for v in /dev/video*; do v4l2-ctl -d $v -c percentage_of_dropped_buffers=0; done")     # left dark by a run that was stopped
    check("streaming before anything is broken", wait(flows, 240) is not None)
    for n in names:
        print(f"== {n}: {re.sub(chr(10) + ' *', ' ', WAYS[n].__doc__)}", flush=True)
        t0 = time.monotonic()
        try:
            WAYS[n]()
        except Exception as e:                              # noqa: BLE001 - the next one still runs
            check(n, False, f"{type(e).__name__}: {e}")
        print(f"   ({time.monotonic() - t0:.0f} s)", flush=True)
    print("FAILED: " + "; ".join(failed) if failed else "The box mended itself every time.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
