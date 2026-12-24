"""Camera controls set before streaming."""
from __future__ import annotations

import json
import re
import subprocess
import threading
from pathlib import Path

from .state import write_bytes_atomic

# Webcams in auto exposure slow down in dim light to let in more light: a C920 went from
# 30 to 24 and then 15 fps. Streaming wants a steady frame rate, so this is turned off.
# The name changed in newer kernels; the older one is kept for older cameras' drivers.
SLOWDOWN_CONTROLS = ("exposure_dynamic_framerate", "exposure_auto_priority")


def hold_frame_rate(dev: str, run=subprocess.run) -> str | None:
    """Turn off the webcam's slow-down in dim light. Returns the control changed, or None."""
    try:
        listed = run(["v4l2-ctl", "-d", dev, "--list-ctrls"], capture_output=True, text=True, errors="replace", timeout=10).stdout
        for name in SLOWDOWN_CONTROLS:
            m = re.search(rf"^\s*{name}\s.*\bvalue=(\d+)", listed or "", re.M)
            if m is None:
                continue
            if m.group(1) == "0":
                return None
            done = run(["v4l2-ctl", "-d", dev, "-c", f"{name}=0"], capture_output=True, text=True, errors="replace", timeout=10)
            return name if done.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        pass
    return None


# ---------- picture controls from the status page ----------

# The controls a streamer would touch, in the order the page shows them. Others (the frame-rate
# hold above, LED modes, privacy switches) stay hidden.
CONTROLS = [
    ("brightness", "Brightness"), ("contrast", "Contrast"), ("saturation", "Saturation"), ("hue", "Hue"),
    ("gamma", "Gamma"), ("sharpness", "Sharpness"), ("gain", "Gain"),
    ("backlight_compensation", "Backlight compensation"),
    ("white_balance_automatic", "Automatic white balance"), ("white_balance_temperature", "White balance (K)"),
    ("auto_exposure", "Exposure mode"), ("exposure_time_absolute", "Exposure time"),
    ("focus_automatic_continuous", "Autofocus"), ("focus_absolute", "Focus"),
    ("zoom_absolute", "Zoom"), ("pan_absolute", "Pan"), ("tilt_absolute", "Tilt"),
    ("power_line_frequency", "Mains frequency (flicker)"),
]
LABELS = dict(CONTROLS)
# Switching an automatic mode decides whether its manual value is used, so autos go first.
AUTOS = ("white_balance_automatic", "auto_exposure", "focus_automatic_continuous")
STORE = Path("/data/camera-controls.json")
_saving = threading.Lock()
_LINE = re.compile(r"^\s*(\w+) 0x[0-9a-f]+ \((\w+)\)\s*:(.*)$")
_MENU = re.compile(r"^\s+(\d+): (.+)$")


def list_controls(dev: str, run=subprocess.run) -> list[dict]:
    try:
        text = run(["v4l2-ctl", "-d", dev, "--list-ctrls-menus"], capture_output=True, text=True, errors="replace", timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found, current = {}, None
    for line in (text or "").splitlines():
        m = _LINE.match(line)
        if m:
            name, kind, rest = m.groups()
            fields = dict(re.findall(r"(\w+)=(-?\d+)", rest))
            current = None
            if name in LABELS:
                current = found[name] = {
                    "name": name, "label": LABELS[name], "type": kind,
                    "min": int(fields.get("min", 0)), "max": int(fields.get("max", 1)),
                    "step": int(fields.get("step", 1)), "default": int(fields.get("default", 0)),
                    "value": int(fields.get("value", 0)), "inactive": "inactive" in rest, "menu": {}}
            continue
        m = _MENU.match(line)
        if m and current is not None:
            current["menu"][m.group(1)] = m.group(2).strip()
    return [found[name] for name, _ in CONTROLS if name in found]


def set_control(dev: str, name: str, value, run=subprocess.run) -> bool:
    if name not in LABELS or not re.fullmatch(r"-?\d+", str(value)):
        return False
    try:
        done = run(["v4l2-ctl", "-d", dev, "-c", f"{name}={int(value)}"], capture_output=True, text=True, errors="replace", timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _store(data: dict, path: Path) -> None:
    write_bytes_atomic(path, json.dumps(data, indent=1, sort_keys=True).encode())


def camera_key(camera: dict) -> str:
    """Saved settings follow the camera model (vendor:product), whichever USB port it is in."""
    return str(camera.get("id", "")).split("@")[0]


def update_saved(camera_key: str, changes: dict, path: Path = STORE) -> None:
    """Change what is kept for one camera: each value is stored, None removes one, and no changes
    at all forgets the camera. `framerate` and `audio_delay_ms` are kept beside its picture
    settings (never sent to the camera as controls)."""
    with _saving:                                    # the helper serves several requests at once
        data = _load(path)
        if not changes:
            data.pop(camera_key, None)
        else:
            entry = data.get(camera_key)
            entry = dict(entry) if isinstance(entry, dict) else {}
            for name, value in changes.items():
                if value is None:
                    entry.pop(name, None)
                else:
                    entry[name] = max(0, min(2000, int(value))) if name == "audio_delay_ms" else int(value)
            data[camera_key] = entry
        _store(data, path)


def save_control(camera_key: str, name: str, value: int, path: Path = STORE) -> None:
    update_saved(camera_key, {name: value}, path)


def save_framerate(camera_key: str, value: int | None, path: Path = STORE) -> None:
    """This camera's own frame rate (None: follow the general setting)."""
    update_saved(camera_key, {"framerate": value}, path)


def _between(value, low: int, high: int) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high else None


def saved_framerate(camera_key: str, path: Path = STORE) -> int | None:
    entry = _load(path).get(camera_key)
    return _between(entry.get("framerate") if isinstance(entry, dict) else None, 1, 60)


def save_audio_delay(camera_key: str, value: int | None, path: Path = STORE) -> None:
    """This camera's own sound delay in ms (None: follow the general setting)."""
    update_saved(camera_key, {"audio_delay_ms": value}, path)


def saved_audio_delay(camera_key: str, path: Path = STORE) -> int | None:
    entry = _load(path).get(camera_key)
    return _between(entry.get("audio_delay_ms") if isinstance(entry, dict) else None, 0, 2000)


def _ordered(values: dict) -> list[tuple[str, int]]:
    order = list(AUTOS) + [n for n, _ in CONTROLS if n not in AUTOS]
    return [(n, values[n]) for n in order if n in values]


def apply_saved(dev: str, camera_key: str, run=subprocess.run, path: Path = STORE) -> int:
    """Put back this camera's saved settings (at each stream start). Returns how many were set."""
    saved = _load(path).get(camera_key)
    if not isinstance(saved, dict):              # nothing saved, or a damaged file: never stop the stream
        return 0
    return sum(set_control(dev, n, v, run=run) for n, v in _ordered(saved))


def reset_to_defaults(dev: str, run=subprocess.run) -> None:
    for name, value in _ordered({c["name"]: c["default"] for c in list_controls(dev, run=run)}):
        set_control(dev, name, value, run=run)


def reset_controls(dev: str, camera_key: str, run=subprocess.run, path: Path = STORE) -> None:
    reset_to_defaults(dev, run=run)
    if camera_key in _load(path):
        update_saved(camera_key, {}, path)


PRESETS = {  # gain: share of its range; brightness: added share of its range over the default
    "bright": {"gain": 0.0, "brightness": 0.0},
    "dim": {"gain": 0.5, "brightness": 0.1},
    "night": {"gain": 1.0, "brightness": 0.2},
}


def preset_values(preset: str, controls: list[dict]) -> dict:
    """Control values for a lighting preset, worked out from this camera's own ranges."""
    if preset not in PRESETS:
        return {}
    by = {c["name"]: c for c in controls}
    out = {}
    ae = by.get("auto_exposure")
    if ae:
        auto = next((k for k, v in ae["menu"].items() if "aperture" in v.lower() or "auto" in v.lower()), None)
        out["auto_exposure"] = int(auto) if auto is not None else ae["default"]
    if "white_balance_automatic" in by:
        out["white_balance_automatic"] = 1
    p = PRESETS[preset]
    if "gain" in by:
        g = by["gain"]
        out["gain"] = g["min"] + round(p["gain"] * (g["max"] - g["min"]))
    if "brightness" in by:
        b = by["brightness"]
        out["brightness"] = min(b["max"], b["default"] + round(p["brightness"] * (b["max"] - b["min"])))
    if "contrast" in by and preset == "bright":
        out["contrast"] = by["contrast"]["default"]
    return out
