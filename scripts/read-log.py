#!/usr/bin/env python3
"""The short story of a log file saved on the status page (System, Logs, Download logs).

    scripts/read-log.py LOG [--since "2026-12-24 00:00"]

Shows the version and state, every interruption with what came just before it, how steady the camera
was, the viewers' connections, errors that aren't known to be harmless, and whether a password can be
read anywhere. Passwords and the WiFi name are never printed.
"""
import argparse
import collections
import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ezcam.config import Config  # noqa: E402
from ezcam.redact import redactor  # noqa: E402

LINE = re.compile(r"^(\d{4}-\d\d-\d\d)T(\d\d:\d\d:\d\d)\S* \S+ ([^\s:\[]+)(?:\[\d+\])?: (.*)")
EVENT = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)  ([ !])\s+(.*)")
HEALTH = re.compile(r"Health: camera ([\d.]+) of ([\d.]+) fps, (\d+) repeated and (\d+) dropped.*?CPU ([\d.]+)%(?:, (\d+)°C)?(?:, memory (\d+))?")
LEAK = re.compile(r"[a-z]+://[^:/@\s]*:(?!\*\*\*@|PASSWORD@)[^@\s]+@|passphrase=(?!\*\*\*|PASSWORD)[^&\s\"]+")
WARM_MIN = 15           # a webcam that was off for hours runs a little slow for about this long
TROUBLE = re.compile(r"[Ee]rror|ERROR|[Ff]ail|[Rr]efused|[Tt]imed out|Traceback|Exception|[Dd]enied|WAR |ERR |[Oo]ut of memory|I/O error")
ASKED = ("Settings changed", "Stream turned", "A new stream password", "Update", "Box s", "Version", "Camera connected", "Lighting preset", "Frame rate for this", "Restart requested",
         "Hang protection", "Network connected", "Workspace", "Settings loaded")
HARMLESS = re.compile(
    r"GET /|POST /|audit|regulatory|yoyo|alsactl|avahi|udev-worker|ifstate|nm-dispatcher|RAS:|mmc0: Failed to initialize"
    r"|EOI missing|SMART error|error -?0\b|errors=remount|Correctable Errors|without errors|fsck|0 errors"
    r"|Broken pipe|exited with error: returned code|Failed reading RTSP data|in the pull function|IO error: End of file|Error during demuxing|D-Bus is shutting down|404 ?Not Found|closed: failed to authenticate"      # a stream stopped
    r"|systemd-timesyncd|Failed with result 'signal'|to keep its frame rate"
    r"|fill_dict_with_properties|wpa_dbus_get|Failed to construct signal|recordPath without")


def sections(text: str) -> dict[str, list[str]]:
    out, name = collections.defaultdict(list), "head"
    for line in text.splitlines():
        m = re.match(r"^== (.+?)(?:: .*)? ==$", line)
        if m:
            name = m.group(1)
        else:
            out[name].append(line)
    return out


def story(text: str, since: str = "") -> tuple[list[str], bool]:
    """The report's lines, and whether something needs a look."""
    parts, out, look = sections(text), [], False
    hide = redactor(Config())
    head = dict(l.split(": ", 1) for l in parts["head"] if ": " in l)
    try:
        status = json.loads("\n".join(parts["Status"]) or "{}")
    except ValueError:
        status = {}
    health = status.get("health") or {}
    out += [f"{head.get('Version', '?')}, saved {head.get('Saved at', '?')}, up for {round((status.get('uptime_s') or 0) / 3600, 1)} h",
            f"Now: {status.get('camera_label')}, {status.get('camera_name')}, {status.get('resolution')}; encoder "
            f"{status.get('encoder_label')}, decoding {status.get('decode_label')}; {status.get('audio_label')}; "
            f"Streamlabs or OBS {'connected' if status.get('streamlabs_connected') else 'not connected'}; "
            f"CPU {health.get('cpu_percent')}%, {health.get('temp_c')}°C"]
    out += [f"  ! {w}" for w in status.get("warnings") or []]

    leaks = sum(bool(LEAK.search(l)) for l in text.splitlines())
    out.append(f"Passwords readable in this file: {leaks or 'none'}")
    look |= bool(leaks)

    events = [m.groups() for m in map(EVENT.match, parts["Timeline"]) if m and m[1] >= since]
    out.append("\nInterruptions" + (f" since {since}" if since else ""))
    n = 0
    for i, (at, _mark, what) in enumerate(events):
        if not what.startswith(("Stream starting", "No video for over", "Network connection lost", "Box started")):
            continue
        n += 1
        why = [w for t, _m, w in events[max(0, i - 6):i] if not w.startswith(("Stream stopped", "Stream starting", "Firewall", "Stutter",
                                                                             "Stream is smooth", "Recording", "Stream server"))]
        # An interruption is fine when somebody asked for it; everything else is what to look into.
        alone = not what.startswith("Box started") and not any(w.startswith(ASKED) or "keep its frame rate" in w for w in why[-2:])
        look |= alone
        out.append(f"  {at}  {hide(what)[:62]}" + (f"\n{'':23}just before: {hide(why[-1])[:100]}" if why else "")
                   + ("   <-- nobody asked for this" if alone else ""))
    if not n:
        out.append("  none")

    logs = [m.groups() for m in map(LINE.match, next((v for k, v in parts.items() if k.startswith("Logs")), [])) if m]
    logs = [(f"{d} {t}", who, msg) for d, t, who, msg in logs if f"{d} {t}" >= since]
    hours = collections.OrderedDict()
    for at, _who, msg in logs:
        if m := HEALTH.search(msg):
            hours.setdefault(at[:13], []).append([float(x) if x else None for x in m.groups()])
    if hours:
        out.append("\nCamera, hour by hour (UTC)")
    for hour, looks in hours.items():
        fps, of, repeated, dropped, cpu, temp, _mem = zip(*looks)
        temps = [t for t in temp if t is not None]
        average = sum(fps) / len(fps)
        slow = average < 0.95 * of[0] and len(looks) > WARM_MIN
        look |= slow or sum(dropped) > 0
        out.append(f"  {hour}h  {average:5.1f} of {of[0]:g} fps, lowest {min(fps):.1f}; {sum(repeated) / len(repeated):.1f} repeated per "
                   f"look, {sum(dropped):.0f} dropped; CPU {sum(cpu) / len(cpu):.0f}%, up to {max(temps, default=0):.0f}°C ({len(looks)} looks)"
                   + ("   <-- slow" if slow else ""))
    memory = [l[6] for looks in hours.values() for l in looks if l[6]]
    if len(memory) > 120:
        early, late = sum(memory[30:60]) / 30, sum(memory[-30:]) / 30
        out.append(f"  memory: {early:.0f} MB early on, {late:.0f} MB at the end" + ("   <-- growing" if late > 1.5 * early else ""))
        look |= late > 1.5 * early

    # The last packets to a viewer who leaves (computer shut down or asleep) are never answered: that is no bad WiFi.
    left = [datetime.fromisoformat(t) for t, _m, w in events if w.startswith("Streaming software disconnected")]
    leaving = lambda at: any(0 <= (t - datetime.fromisoformat(at)).total_seconds() <= 20 for t in left)
    late = sum(int(m.group(1)) for at, _w, msg in logs if (m := re.search(r"SRT:.* (\d+) too late", msg)) and not leaving(at))
    count = lambda start: sum(w.startswith(start) for _t, _m, w in events)
    refused = sum("failed to authenticate" in msg and "closed" not in msg for _a, who, msg in logs if who == "mediamtx")
    out.append(f"\nStreamlabs or OBS: connected {count('Streaming software connected')}x, disconnected "
               f"{count('Streaming software disconnected')}x, refused for a wrong password {refused}x; SRT packets too late: {late}")
    look |= late > 0

    trouble, example = collections.Counter(), {}
    for at, who, msg in logs:
        if TROUBLE.search(msg) and not HARMLESS.search(f"{who}: {msg}"):
            key = re.sub(r"0x[0-9a-f]+|\d+", "N", re.sub(r"\[(?:session|conn) [^\]]+\]", "", f"{who}: {msg}"))[:120]
            trouble[key] += 1
            example.setdefault(key, (at, f"{who}: {msg}"))
    out.append("\nErrors and warnings not known to be harmless" + ("" if trouble else ": none"))
    out += [f"  {c:4}x first {example[k][0]}  {hide(example[k][1])[:150]}" for k, c in trouble.most_common(15)]
    return out, look


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("log")
    ap.add_argument("--since", default="", help='only from this UTC time on, like "2026-12-24 00:00"')
    a = ap.parse_args()
    lines, look = story(Path(a.log).read_text(errors="replace"), a.since)
    print("\n".join(lines))
    print("\n" + ("Something above needs a look." if look else "Nothing stands out."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
