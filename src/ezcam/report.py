"""The stability report: what happened to the stream over the last day and week.

Built from the kept logs: timeline lines (ezcam.events) and the watchdog's minute-by-minute
Health lines. Shown on the System tab and at the top of the log download.
"""
from __future__ import annotations

import json
import re

WINDOWS = {"day": 86400, "week": 7 * 86400}
_LASTED = re.compile(r"the stutter lasted about (\d+)s")
_VIEWER = re.compile(r"fell behind: (\d+) frames")
_SRT_LATE = re.compile(r"An SRT viewer lost (\d+) packets")


def _entries(journal_json: str):
    for line in journal_json.splitlines():
        try:
            e = json.loads(line)
            yield int(e["__REALTIME_TIMESTAMP"]) / 1e6, str(e["MESSAGE"])
        except (ValueError, KeyError, TypeError):
            continue


def _empty() -> dict:
    return {"streamed_min": 0, "stutters": 0, "stutter_s": 0, "restarts": 0, "network_drops": 0,
            "viewer_frames_lost": 0, "srt_packets_lost": 0, "unclean_shutdowns": 0, "automatic_changes": 0}


def build_report(timeline_json: str, health_json: str, now: float) -> dict:
    report = {name: _empty() for name in WINDOWS}
    timeline, health = list(_entries(timeline_json)), list(_entries(health_json))
    for name, span in WINDOWS.items():
        r = report[name]
        for at, msg in health:
            if now - at <= span and msg.startswith("Health: camera"):
                r["streamed_min"] += 1                    # one Health line a minute while streaming
        for at, msg in timeline:
            if now - at > span:
                continue
            if msg.startswith("Stutter:"):
                r["stutters"] += 1
            elif m := _LASTED.search(msg):
                r["stutter_s"] += int(m.group(1))
            elif msg.startswith("Stream stopped with a problem") or msg.startswith("No video for over"):
                r["restarts"] += 1
            elif msg.startswith("Network connection lost"):
                r["network_drops"] += 1
            elif m := _VIEWER.search(msg):
                r["viewer_frames_lost"] += int(m.group(1))
            elif m := _SRT_LATE.search(msg):
                r["srt_packets_lost"] += int(m.group(1))
            elif "last shutdown was not clean" in msg:
                r["unclean_shutdowns"] += 1
            elif "lowering the frame rate" in msg or "Hardware JPEG decoding kept failing" in msg:
                r["automatic_changes"] += 1
    return report


def _duration(minutes: int) -> str:
    return f"{minutes // 60} h {minutes % 60} min"


def _stutter(r: dict) -> str:
    if not r["stutters"]:
        return "none"
    share = r["stutter_s"] * 100 / (r["streamed_min"] * 60) if r["streamed_min"] else 0
    return f"{r['stutters']} ({r['stutter_s']} s, {share:.1f}%)"


ROWS = [
    ("Streaming time", lambda r: _duration(r["streamed_min"])),
    ("Stutter", _stutter),
    ("Stream restarts", lambda r: str(r["restarts"])),
    ("Network drops", lambda r: str(r["network_drops"])),
    ("Frames lost by viewers", lambda r: str(r["viewer_frames_lost"])),
    ("SRT packets lost", lambda r: str(r["srt_packets_lost"])),
    ("Unclean shutdowns", lambda r: str(r["unclean_shutdowns"])),
    ("Automatic changes", lambda r: str(r["automatic_changes"])),
]


def format_report(report: dict) -> str:
    rows = [("", "Last 24 hours", "Last 7 days")] + [(label, show(report["day"]), show(report["week"])) for label, show in ROWS]
    wide = max(16, max(len(cell) for row in rows for cell in row[1:]) + 2)
    return "".join(f"{label:<25}{day:>{wide}}{week:>{wide}}\n" for label, day, week in rows)
