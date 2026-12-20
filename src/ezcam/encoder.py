"""Find out whether Intel hardware video encoding (VA-API) works."""
from __future__ import annotations

import os
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from typing import Literal

from .paths import RENDER_NODE

DRIVERS = ("iHD", "i965", "radeonsi")   # Intel (new, old), then AMD
TIMEOUT_S = 20


@dataclass(frozen=True)
class EncoderChoice:
    kind: Literal["vaapi", "software"]
    driver: str | None
    mjpeg_hw_decode: bool
    hevc: bool = False   # the graphics chip can also encode HEVC (H.265)


SOFTWARE = EncoderChoice("software", None, False)


def vaapi_encoder_args(bitrate: str, gop: str, codec: str = "h264") -> list[str]:
    """The VA-API encoder options used by the stream (and by the probe, so it tests the same thing)."""
    encoder, profile = ("hevc_vaapi", "main") if codec == "hevc" else ("h264_vaapi", "high")
    return ["-c:v", encoder, "-rc_mode", "CBR", "-b:v", bitrate, "-maxrate", bitrate,
            "-bufsize", bitrate, "-g", gop, "-bf", "0", "-profile:v", profile]


def _ok(run, args, env=None) -> bool:
    try:
        result = run(args, env=env, capture_output=True, timeout=TIMEOUT_S)
    except (subprocess.TimeoutExpired, OSError):
        return False
    return result.returncode == 0


def probe(run=subprocess.run, render_node: str = RENDER_NODE, exists=os.path.exists) -> EncoderChoice:
    if not exists(render_node):
        return SOFTWARE
    for driver in DRIVERS:
        env = dict(os.environ, LIBVA_DRIVER_NAME=driver)
        encode = [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-init_hw_device", f"vaapi=va:{render_node}", "-filter_hw_device", "va",
            "-f", "lavfi", "-i", "testsrc=size=320x240:rate=5", "-t", "1",
            "-vf", "format=nv12,hwupload", *vaapi_encoder_args("4M", "5"), "-f", "null", "-",
        ]
        if not _ok(run, encode, env):
            continue
        # A 4:2:2 picture (what webcams send) through the stream's own steps: decode, convert,
        # encode. Some chips (UHD 600) cannot decode a 4:4:4 JPEG but handle 4:2:2 fine.
        with tempfile.TemporaryDirectory() as tmp:
            jpg = os.path.join(tmp, "probe.jpg")
            make = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc=size=1280x720", "-frames:v", "1", "-pix_fmt", "yuvj422p", jpg]
            decode = ["ffmpeg", "-hide_banner", "-loglevel", "error",
                      "-init_hw_device", f"vaapi=va:{render_node}", "-filter_hw_device", "va",
                      "-hwaccel", "vaapi", "-hwaccel_device", "va", "-hwaccel_output_format", "vaapi",
                      "-loop", "1", "-framerate", "5", "-i", jpg, "-t", "1",
                      "-vf", "scale_vaapi=format=nv12", *vaapi_encoder_args("4M", "5"), "-f", "null", "-"]
            mjpeg = _ok(run, make) and _ok(run, decode, env)
        hevc_encode = encode[:-3 - len(vaapi_encoder_args("4M", "5"))] + [
            *vaapi_encoder_args("4M", "5", codec="hevc"), "-f", "null", "-"]
        return EncoderChoice("vaapi", driver, mjpeg, _ok(run, hevc_encode, env))
    return SOFTWARE


def _why(run, args, env) -> str | None:
    """None when the command works, otherwise a short reason."""
    try:
        result = run(args, env=env, capture_output=True, timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return f"no answer in {TIMEOUT_S} s"
    except OSError as e:
        return str(e)
    if result.returncode == 0:
        return None
    lines = (result.stderr or b"").decode(errors="replace").strip().splitlines()
    return lines[-1].strip() if lines else f"exit code {result.returncode}"


def mjpeg_decode_report(driver: str, run=subprocess.run, render_node: str = RENDER_NODE) -> list[str]:
    """Log lines saying whether the graphics chip can decode a webcam's JPEG video, and if not, why.

    Only a report: it changes nothing. Two checks, because they can differ: the 4:4:4 picture
    the start-up check uses, and a 4:2:2 picture (what webcams send) through the same steps
    the stream would run: decode, convert, encode.
    """
    env = dict(os.environ, LIBVA_DRIVER_NAME=driver)
    quiet = ["ffmpeg", "-hide_banner", "-loglevel", "error"]
    hw = ["-hwaccel", "vaapi", "-hwaccel_device", "va", "-hwaccel_output_format", "vaapi"]
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        p444, p422 = os.path.join(tmp, "444.jpg"), os.path.join(tmp, "422.jpg")
        made = (_why(run, [*quiet, "-y", "-f", "lavfi", "-i", "testsrc=size=320x240", "-frames:v", "1", p444], None)
                or _why(run, [*quiet, "-y", "-f", "lavfi", "-i", "testsrc=size=1280x720", "-frames:v", "1",
                              "-pix_fmt", "yuvj422p", p422], None))
        checks = [
            ("4:4:4 test picture",
             [*quiet, "-init_hw_device", f"vaapi=va:{render_node}", *hw, "-i", p444, "-f", "null", "-"]),
            ("4:2:2 picture as webcams send, then convert and encode",
             [*quiet, "-init_hw_device", f"vaapi=va:{render_node}", "-filter_hw_device", "va", *hw,
              "-loop", "1", "-framerate", "5", "-i", p422, "-t", "1",
              "-vf", "scale_vaapi=format=nv12", *vaapi_encoder_args("4M", "5"), "-f", "null", "-"]),
        ]
        for name, args in checks:
            why = made or _why(run, args, env)
            out.append(f"Hardware JPEG decode, {name}: " + ("works" if why is None else f"failed ({why})"))
    return out


def to_dict(c: EncoderChoice) -> dict:
    return asdict(c)


def from_dict(d: dict) -> EncoderChoice:
    return EncoderChoice(d["kind"], d.get("driver"), bool(d.get("mjpeg_hw_decode")), bool(d.get("hevc")))
