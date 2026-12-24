"""The picture's extras: a second camera in a corner, a logo, and a Be Right Back card.

build_video_graph makes the FFmpeg filter graph that puts them on the main camera's picture.
With a graphics chip everything is composed there (overlay_vaapi); without one, on the
processor. Each picture (logo, card) is read once and repeated from memory (the loop filter),
so it costs nearly nothing per frame. The card is switched in and out live through a control
socket (zmq + streamselect), without restarting the stream.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

from .modes import Mode

VIDEO_CONTROL_PORT = 5556
CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")
DEFAULT_BRB = Path(__file__).resolve().parent / "assets" / "brb-default.png"
PIP_FRAMES_PORT = 9994   # one short line per second-camera frame, counted by the watchdog
# Metadata only, so it works on graphics-chip frames: marks each frame, then prints the mark.
PIP_COUNTER = ("metadata=mode=add:key=ezcam.pip:value=1,metadata=mode=print:key=ezcam.pip:"
               f"file=udp\\\\://127.0.0.1\\\\:{PIP_FRAMES_PORT}?pkt_size=64")


@dataclass(frozen=True)
class Extras:
    pip_dev: str | None = None
    pip_name: str | None = None
    pip_mode: Mode | None = None
    pip_hw_decode: bool = False
    pip_corner: str = "bottom-right"
    pip_size_pct: int = 25
    logo_path: str | None = None
    logo_size: tuple[int, int] | None = None      # the image's own width and height
    logo_corner: str = "top-right"
    logo_size_pct: int = 12
    brb_path: str | None = None
    brb_on: bool = False

    def any(self) -> bool:
        return bool(self.pip_dev or self.logo_path or self.brb_path)


def png_size(path: Path) -> tuple[int, int] | None:
    """Width and height from a PNG's header; None if it isn't a PNG."""
    try:
        with open(path, "rb") as f:
            head = f.read(24)
    except OSError:
        return None
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    w, h = struct.unpack(">II", head[16:24])
    return (w, h) if w and h else None


def image_size(data: bytes) -> tuple[int, int] | None:
    """Width and height from the beginning of a PNG or JPEG file; None if it is neither."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        w, h = struct.unpack(">II", data[16:24])
        return (w, h) if w and h else None
    at = 2 if data[:3] == b"\xff\xd8\xff" else len(data)
    while at + 9 <= len(data) and data[at] == 0xFF:
        kind = data[at + 1]
        if kind == 0xFF:                                             # filling
            at += 1
        elif kind in range(0xC0, 0xD0) and kind not in (0xC4, 0xC8, 0xCC):      # the frame header
            h, w = struct.unpack(">HH", data[at + 5:at + 9])
            return (w, h) if w and h else None
        else:
            at += 2 + struct.unpack(">H", data[at + 2:at + 4])[0]
    return None


def _even(v: float) -> int:
    return max(2, int(round(v)) // 2 * 2)


def _logo_size(iw: int, ih: int, out_w: int, out_h: int, pct: int) -> tuple[int, int]:
    """The logo at pct of the picture's width, smaller if it would then be higher than the picture."""
    margins = 2 * _even(out_w * 0.02)
    scale = min(out_w * pct / 100 / iw, (out_h - margins) / ih)
    return _even(iw * scale), _even(ih * scale)


def corner_xy(corner: str, out_w: int, out_h: int, w: int, h: int) -> tuple[int, int]:
    m = _even(out_w * 0.02)
    x = m if corner.endswith("left") else out_w - w - m
    y = m if corner.startswith("top") else out_h - h - m
    return x, y


def extra_inputs(extras: Extras, fps: float, input_formats: dict) -> list[str]:
    """FFmpeg input arguments for the extras, in the order the graph expects (after the mic).

    Pictures keep their own clock: FFmpeg starts every input at 0 by itself (a picture shifted
    to the wall clock made the card wait forever)."""
    args = []
    if extras.pip_dev and extras.pip_mode:
        m = extras.pip_mode
        if extras.pip_hw_decode:
            args += ["-hwaccel", "vaapi", "-hwaccel_device", "va", "-hwaccel_output_format", "vaapi"]
        args += ["-f", "v4l2", "-thread_queue_size", "512", "-ts", "mono2abs", "-input_format",
                 input_formats[m.pixfmt], "-video_size", f"{m.width}x{m.height}", "-framerate", format(m.fps, "g"),
                 "-i", extras.pip_dev]
    rate = format(fps, "g")
    if extras.logo_path:
        args += ["-framerate", rate, "-i", extras.logo_path]          # read once: see the loop filter
    if extras.brb_path:
        args += ["-framerate", rate, "-i", extras.brb_path]
    return args


def build_video_graph(main_chain: list[str], vaapi: bool, out_w: int, out_h: int, extras: Extras,
                      first_input: int = 2) -> str:
    """The -filter_complex graph: main camera, then each extra; its output is [vout].

    main_chain: the filters that turn input 0 into the main picture (ending on the graphics chip
    with vaapi, in plain memory without).
    """
    parts = [f"[0:v]{','.join(main_chain)}[m0]" if main_chain else "[0:v]null[m0]"]
    cur, n, idx = "m0", 0, first_input
    overlay = "overlay_vaapi" if vaapi else "overlay"

    def step(new_part: str) -> str:
        nonlocal cur, n
        n += 1
        parts.append(new_part.replace("{IN}", f"[{cur}]").replace("{OUT}", f"[m{n}]"))
        cur = f"m{n}"
        return cur

    if extras.pip_dev and extras.pip_mode:
        m = extras.pip_mode
        pw = _even(out_w * extras.pip_size_pct / 100)
        ph = _even(pw * m.height / m.width)
        x, y = corner_xy(extras.pip_corner, out_w, out_h, pw, ph)
        if vaapi:
            chain = (f"scale_vaapi=w={pw}:h={ph}:format=nv12" if extras.pip_hw_decode
                     else f"format=nv12,hwupload,scale_vaapi=w={pw}:h={ph}")
        else:
            chain = f"scale={pw}:{ph}"
        parts.append(f"[{idx}:v]{chain},{PIP_COUNTER}[pip]")
        step(f"{{IN}}[pip]{overlay}=x={x}:y={y}{{OUT}}")
        idx += 1
    if extras.logo_path and extras.logo_size:
        iw, ih = extras.logo_size
        lw, lh = _logo_size(iw, ih, out_w, out_h, extras.logo_size_pct)
        x, y = corner_xy(extras.logo_corner, out_w, out_h, lw, lh)
        # Repeated in plain memory, then uploaded each frame: a picture repeated after its upload
        # to the graphics chip never produced video on a real box (Celeron J4005, iHD driver).
        up = ",hwupload" if vaapi else ""
        parts.append(f"[{idx}:v]scale={lw}:{lh},format=rgba,loop=loop=-1:size=1{up}[logo]")
        # shortest: the overlay ends with the camera; an endlessly repeated logo otherwise kept
        # FFmpeg 7 from stopping when asked (it was killed 8 s later at every restart).
        step(f"{{IN}}[logo]{overlay}=x={x}:y={y}:shortest=1{{OUT}}")
        idx += 1
    tail = "" if vaapi else ",format=yuv420p"
    if extras.brb_path:
        fmt = "nv12" if vaapi else "yuv420p"
        up = ",hwupload" if vaapi else ""
        parts.append(f"[{idx}:v]scale={out_w}:{out_h},format={fmt},loop=loop=-1:size=1{up}[card]")
        if not vaapi:
            step("{IN}format=yuv420p{OUT}")
        ctl = f"tcp\\\\://127.0.0.1\\\\:{VIDEO_CONTROL_PORT}"
        parts.append(f"[{cur}][card]streamselect=inputs=2:map={1 if extras.brb_on else 0}[sel]")
        parts.append(f"[sel]zmq=bind_address={ctl}{tail}[vout]")
    else:
        parts.append(f"[{cur}]null{tail}[vout]")
    return ";".join(parts)
