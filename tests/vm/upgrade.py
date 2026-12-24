#!/usr/bin/env python3
"""The step every box in use takes: from a published release to the version built here, with the
page's own buttons, and back again. Settings, recordings and logs must come along.

    tests/vm/upgrade.py FOLDER             FOLDER holds a release's ezcam-root-*.raw.zst, ezcam-uki-*.efi and SHA256SUMS
    tests/vm/upgrade.py FOLDER --resume    go on with a VM that is running that release already

The new version is taken from out/ (scripts/build.sh). Uses tests/vm/dev.py's VM, so set EZCAM_VM and
EZCAM_VM_PORTS to run it beside another one.
"""
import functools
import http.server
import json
import re
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import dev

NEW = dev.ROOT / "out"
TLS = ssl._create_unverified_context()
failed = []


def check(name, ok, detail=""):
    print(f"{'ok  ' if ok else 'FAIL'} {name}{'' if ok else ': ' + str(detail)[:900]}", flush=True)
    if not ok:
        failed.append(name)


def release_in(folder: Path) -> tuple[str, Path, Path]:
    subprocess.run(["sha256sum", "--quiet", "--ignore-missing", "-c", "SHA256SUMS"], cwd=folder, check=True)
    root = next(folder.glob("ezcam-root-*.raw.zst")).resolve()
    version = root.name.removeprefix("ezcam-root-").removesuffix(".raw.zst")
    return version, root, (folder / f"ezcam-uki-{version}.efi").resolve()


def ask(path, data=None, timeout=60):
    req = urllib.request.Request(f"https://127.0.0.1:{dev.PORTS + 443}{path}", data=None if data is None else json.dumps(data).encode(),
                                 method="GET" if data is None else "POST", headers={"Content-Type": "application/json"} if data is not None else {})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=TLS) as r:
            body = r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
    except OSError:
        return None
    try:
        return json.loads(body)
    except ValueError:
        return body


def wait(what, minutes, every=5):
    end = time.monotonic() + minutes * 60 * dev.SLOW
    while time.monotonic() < end:
        got = what()
        if got:
            return got
        time.sleep(every)
    return None


def runs(version):
    def look():
        u = ask("/api/update") or {}
        return isinstance(u, dict) and u.get("booted") == version and u.get("accepted") == version
    return look


def back_on(version):
    """Releases up to v0.2.9 can miss the moment to accept themselves (fixed in v0.3.0): "healthy but
    could not be marked as accepted". They try again at the next start, so restart them, as a person would."""
    def missed():
        this_start = str(ask("/api/logs?view=timeline&lines=1000")).rpartition("Box started")[2]
        return version in this_start and "could not be marked as accepted" in this_start
    for _ in range(3):
        wait(lambda: runs(version)() or missed(), 15)
        if runs(version)():
            return True
        if not missed():
            return False
        print(f"     {version} missed accepting itself (its own bug); restarting it", flush=True)
        ask("/api/reboot", {"confirm": True})
        time.sleep(30)
    return False


def serve(version: str, files: list[Path]) -> None:
    """A pretend GitHub: the VM asks for the newest release at 10.0.2.2:18999 (tests/vm/ezcam-test.conf)."""
    folder = dev.WORK / "serve" / "current"
    (folder / "releases").mkdir(parents=True, exist_ok=True)
    for f in files:
        (folder / f.name).unlink(missing_ok=True)
        (folder / f.name).symlink_to(f)
    (folder / "releases" / "latest").write_text(json.dumps({"tag_name": version, "assets": [
        {"name": f.name, "browser_download_url": f"http://10.0.2.2:18999/current/{f.name}"} for f in files]}))

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 18999), functools.partial(Quiet, directory=str(folder.parent)))
    threading.Thread(target=server.serve_forever, daemon=True).start()


def install(version):
    ask("/api/update/check", {})
    offered = wait(lambda: (u := ask("/api/update") or {}).get("can_install") and u.get("latest") == version, 3)
    check(f"{version} is offered", offered, ask("/api/update"))
    answer = ask("/api/update/install", {"version": version, "confirm": True})
    check("the install starts", isinstance(answer, dict) and answer.get("ok"), answer)
    check(f"the box runs {version} and accepted it", wait(runs(version), 20), (ask("/api/update"), ask("/api/logs?view=timeline")))


def main() -> int:
    old = release_in(Path(sys.argv[1]).resolve())
    new = release_in(NEW)
    if old[0] == new[0]:
        sys.exit("Both are the same version")
    if "--resume" not in sys.argv:
        dev.stop()
        dev.start(old)
    try:
        serve(new[0], [*new[1:], (NEW / "SHA256SUMS").resolve()])
        there = "--resume" in sys.argv and runs(new[0])()            # a test that was stopped after the first update
        check(f"{old[0]} starts", there or wait(runs(old[0]), 8), ask("/api/update"))
        changes = {"video_bitrate_mbps": 7, "recording_mode": "always", "theme": "orange-black", "audio_delay_ms": 120, "logo_corner": "top-left"}
        now = (ask("/api/status") or {}).get("settings", {})
        answer = ask("/api/settings", {k: v for k, v in changes.items() if k in now})
        check("settings are changed on its page", isinstance(answer, dict) and answer.get("ok"), answer)
        time.sleep(100 * min(dev.SLOW, 2))
        before = ask("/api/status")["settings"], json.dumps(ask("/api/recordings"))
        names = sorted(set(re.findall(r"\d{4}-\d\d-\d\d_[\d-]+\.mp4", before[1])))
        check("it has recordings", names, before[1])

        def same(where):
            s = (ask("/api/status") or {}).get("settings", {})
            check(f"{where}: every setting is as before", all(s.get(k) == v for k, v in before[0].items() if k in s) and s, 
                  {k: (v, s.get(k)) for k, v in before[0].items() if s.get(k) != v})
            now_there = json.dumps(ask("/api/recordings"))
            check(f"{where}: the recordings are there", all(n in now_there for n in names), (names, now_there))
            check(f"{where}: the timeline goes back to the first start", old[0] in str(ask("/api/logs?view=timeline&lines=1000")))
            # not by its bitrate: on a VM without KVM the easy test picture needs next to none
            streams = lambda: ((s := ask("/api/status") or {}).get("health") or {}).get("encode_fps") and s["camera_status"] == "streaming"      # noqa: E731
            check(f"{where}: it streams", wait(streams, 4), ask("/api/status"))
            bad = [line for line in str(ask("/api/logs?view=timeline&lines=1000")).splitlines() if "damaged" in line.lower() or "ignored" in line.lower()]
            check(f"{where}: nothing was found damaged or ignored", not bad, bad)
        if not there:
            install(new[0])
        same(new[0])
        answer = ask("/api/update/go-back", {"version": old[0], "confirm": True})
        check(f"going back to {old[0]} starts", isinstance(answer, dict) and answer.get("ok"), answer)
        check(f"the box is back on {old[0]}", back_on(old[0]), ask("/api/update"))
        same(f"back on {old[0]}")
        install(new[0])
        same(f"{new[0]} again")
    finally:
        dev.stop()
    print("FAILED: " + "; ".join(failed) if failed else f"From {old[0]} to {new[0]} and back: everything came along.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
