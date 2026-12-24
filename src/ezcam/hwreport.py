"""Text for the log download: what is plugged in, the timeline, and which logs to include.

Everything here only reads; a missing file or tool gives a short note, never an error.
"""
from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path

SPANS = {  # span -> (journalctl arguments, title)
    "boot": ([], "since the box started"),            # a --since time, worked out when asked
    "day": (["--since", "-24h"], "the last 24 hours"),
    "week": (["--since", "-7d"], "the last 7 days"),
    "all": ([], "everything kept"),
}
DEFAULT_SPAN = "day"
_CLASSES = {"01": "audio", "02": "communications", "03": "human interface", "06": "still image", "07": "printer",
            "08": "storage", "09": "hub", "0a": "data", "0e": "video", "e0": "wireless", "ef": "miscellaneous"}
_DEVICE = re.compile(r"^\d+-[\d.]+$")


def span_of(value: str | None) -> str:
    return value if value in SPANS else DEFAULT_SPAN


def journal_args(span: str, boot_at: float | None = None) -> list[str]:
    """journalctl arguments for a span. Not -b for "boot": journalctl refuses it with --merge."""
    if span_of(span) == "boot":
        return ["--since", f"@{int(boot_at if boot_at is not None else time.time() - _uptime())}"]
    return list(SPANS[span_of(span)][0])


def _uptime() -> float:
    try:
        return float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return 0.0


def span_title(span: str) -> str:
    return SPANS[span_of(span)][1]


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace").strip()
    except OSError:
        return ""


def _sort_key(name: str):
    return [int(n) for n in re.split(r"[-.]", name)]


def usb_report(sys_root: Path = Path("/sys")) -> list[str]:
    """Every USB device with its parts (interfaces) and the driver each part got.

    A part without a driver, or a device that announces more parts than the box found,
    is how a camera's microphone goes missing.
    """
    base = Path(sys_root) / "bus" / "usb" / "devices"
    try:
        names = sorted((n.name for n in base.iterdir() if _DEVICE.match(n.name)), key=_sort_key)
    except OSError:
        names = []
    lines = []
    for name in names:
        dev = base / name
        lines.append(f"{name}  {_read(dev / 'idVendor')}:{_read(dev / 'idProduct')}  "
                     f"{_read(dev / 'product') or '(no name)'}  ({_read(dev / 'speed') or '?'} Mbit/s)")
        parts = sorted((p for p in base.glob(f"{name}:*") if p.name.rsplit(".", 1)[-1].isdigit()),
                       key=lambda p: int(p.name.rsplit(".", 1)[-1]))
        for part in parts:
            cls = _read(part / "bInterfaceClass").lower()
            driver = (part / "driver").resolve().name if (part / "driver").exists() else None
            lines.append(f"    part {part.name.rsplit('.', 1)[-1]}: {_CLASSES.get(cls, 'class ' + (cls or '?'))}, "
                         + (f"driver {driver}" if driver else "NO DRIVER"))
        says = _read(dev / "bNumInterfaces")
        if says.isdigit() and int(says) != len(parts):
            lines.append(f"    The device says it has {int(says)} parts but the box found {len(parts)}.")
    return lines or ["(none found)"]


def _indent(text: str) -> str:
    return "".join(f"  {line}\n" for line in text.splitlines())


def processor_report(proc_root: Path = Path("/proc")) -> list[str]:
    """The processor's model, cores and the encryption features the stream's encryption uses."""
    try:
        text = (Path(proc_root) / "cpuinfo").read_text(errors="replace")
    except OSError:
        return ["(could not be read)"]
    model = next((line.split(":", 1)[1].strip() for line in text.splitlines() if line.startswith("model name")),
                 "unknown processor")
    cores = sum(1 for line in text.splitlines() if line.startswith("processor"))
    flags = set(next((line.split(":", 1)[1].split() for line in text.splitlines() if line.startswith("flags")), []))

    def yes(flag: str) -> str:
        return "yes" if flag in flags else "no"

    aes = ("yes (used for RTSPS, SRT and the preview)" if "aes" in flags
           else "no (encryption runs in software, slower)")
    return [f"{model}, {cores} core{'s' if cores != 1 else ''}",
            f"Encryption in hardware: AES-NI {aes}, SHA {yes('sha_ni')}, random numbers {yes('rdrand')}"]


def devices_report(sys_root: Path = Path("/sys"), proc_root: Path = Path("/proc"), cameras=(),
                   run=subprocess.run) -> str:
    """cameras: (name, device path) pairs to list picture formats for."""
    out = "Processor:\n" + _indent("\n".join(processor_report(proc_root)))
    out += "\nUSB devices:\n" + _indent("\n".join(usb_report(sys_root)))
    try:
        cards = (Path(proc_root) / "asound" / "cards").read_text(errors="replace").rstrip("\n")
    except OSError:
        cards = ""
    out += "\nSound cards:\n" + (_indent(cards) if cards.strip() else "  (none found)\n")
    for name, dev in cameras:
        try:
            formats = run(["v4l2-ctl", "-d", dev, "--list-formats-ext"], capture_output=True, text=True, errors="replace",
                          timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            formats = ""
        out += f"\nPicture formats of {name} ({dev}):\n" + (_indent(formats) if formats.strip()
                                                             else "  (could not be read)\n")
    return out


def format_timeline(journal_json: str) -> str:
    """journalctl -o json lines -> one line per event: time, a "!" for problems, the text.

    A blank line goes before every box start, so each run of the box reads as a block.
    """
    lines = []
    for raw in journal_json.splitlines():
        try:
            entry = json.loads(raw)
            when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(entry["__REALTIME_TIMESTAMP"]) / 1e6))
            message = entry["MESSAGE"]
            if isinstance(message, list):        # bytes: the journal does this for unprintable characters
                message = "".join(c for c in bytes(message).decode(errors="replace") if c.isprintable())
            message = str(message)
            problem = int(entry.get("PRIORITY", 6)) <= 4
        except (ValueError, KeyError, TypeError):
            continue
        if message.startswith("Box started"):
            lines.append("")
        lines.append(f"{when}  {'!' if problem else ' '} {message}")
    return "".join(line + "\n" for line in lines) if lines else "Nothing on the timeline yet.\n"
