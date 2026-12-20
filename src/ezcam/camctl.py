"""Camera controls set before streaming."""
from __future__ import annotations

import re
import subprocess

# Webcams in auto exposure slow down in dim light to let in more light: a C920 went from
# 30 to 24 and then 15 fps. Streaming wants a steady frame rate, so this is turned off.
# The name changed in newer kernels; the older one is kept for older cameras' drivers.
SLOWDOWN_CONTROLS = ("exposure_dynamic_framerate", "exposure_auto_priority")


def hold_frame_rate(dev: str, run=subprocess.run) -> str | None:
    """Turn off the webcam's slow-down in dim light. Returns the control changed, or None."""
    try:
        listed = run(["v4l2-ctl", "-d", dev, "--list-ctrls"], capture_output=True, text=True, timeout=10).stdout
        for name in SLOWDOWN_CONTROLS:
            m = re.search(rf"^\s*{name}\s.*\bvalue=(\d+)", listed or "", re.M)
            if m is None:
                continue
            if m.group(1) == "0":
                return None
            done = run(["v4l2-ctl", "-d", dev, "-c", f"{name}=0"], capture_output=True, text=True, timeout=10)
            return name if done.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        pass
    return None
