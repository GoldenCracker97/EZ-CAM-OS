"""Lip-sync test: a phone flashes and beeps in front of the camera; the box reads its own
stream, finds each flash and each beep, and works out how far the sound is ahead of the picture.

The phone's own screen and speaker are not perfectly in step either, so the result is good to
a few tens of milliseconds: close enough that lips and words look together.
"""
from __future__ import annotations

import logging
import re
import statistics
import subprocess
from pathlib import Path

from .config import Config
from .encoder import SOFTWARE, EncoderChoice
from .paths import PAGE_RUN_DIR, RENDER_NODE
from .state import write_json_atomic
from .twitch import source_url

log = logging.getLogger("ezcam.sync")
SYNC_DIR = PAGE_RUN_DIR / "sync"
SYNC_STATE = PAGE_RUN_DIR / "sync.json"
CAPTURE_S = 30
# A reader lines sound and picture up only once the stream server's timing reports arrive (seen
# after about 10 s through MediaMTX); earlier pairs are skipped.
SETTLE_S = 11
MAX_SPREAD_MS = 60
PAIR_WITHIN_S = 0.5
MIN_PAIRS = 5
STRAY_MS = 40       # a pair further than this from the median is a stray sound or flash, not the phone
_TIME = re.compile(r"pts_time:(-?[\d.]+)")


def capture_command(cfg: Config, clip: Path) -> list[str]:
    """Copy the box's own stream to a file without decoding it: cheap, so it can't fall behind.
    -t before -i limits the reading."""
    return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-rtsp_transport", "tcp",
            "-t", str(CAPTURE_S), "-i", source_url(cfg), "-map", "0:v:0", "-map", "0:a:0", "-c", "copy",
            "-copyinkf:a", "-f", "mpegts", str(clip)]          # or FFmpeg 7.1 drops all the sound: see twitch.py


def measure_command(cfg: Config, enc: EncoderChoice, folder: Path, source: Path) -> list[str]:
    """Measure the recorded clip at its own pace: brightness per frame, sound level per 10 ms."""
    # Only the picture's brightness is needed: on the graphics chip each frame is shrunk to 64x36
    # before it is copied back (copying every full 1080p60 frame made the reader fall behind).
    shrink = ("scale_vaapi=w=64:h=36:format=nv12,hwdownload,format=nv12" if enc.kind == "vaapi"
              else "scale=64:36")
    graph = (f"[0:v]{shrink},format=gray,signalstats,metadata=mode=print:key=lavfi.signalstats.YAVG"
             f":file={folder / 'video.txt'}[v];"
             f"[0:a]asetnsamples=n=480,astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=RMS_level,"
             f"ametadata=mode=print:key=lavfi.astats.Overall.RMS_level:file={folder / 'audio.txt'}[a]")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    if enc.kind == "vaapi":                      # decode and shrink on the graphics chip
        cmd += ["-hwaccel", "vaapi", "-hwaccel_device", RENDER_NODE, "-hwaccel_output_format", "vaapi"]
    return cmd + ["-i", str(source), "-filter_complex", graph,
                  "-map", "[v]", "-f", "null", "-", "-map", "[a]", "-f", "null", "-"]


def parse_metadata(text: str) -> list[tuple[float, float]]:
    out, t = [], None
    for line in text.splitlines():
        m = _TIME.search(line)
        if m:
            t = float(m.group(1))
        elif "=" in line and t is not None:
            value = line.split("=", 1)[1].strip()
            try:
                v = float(value)
            except ValueError:
                continue
            out.append((t, -100.0 if v == float("-inf") else v))
    return out


def edges(samples: list[tuple[float, float]], min_range: float = 20.0, gap_s: float = 0.4) -> list[float]:
    """Times where the level jumps from low to high (each flash or beep once)."""
    if not samples:
        return []
    values = [v for _, v in samples]
    low, high = min(values), max(values)
    if high - low < min_range:
        return []
    mid = (low + high) / 2
    found, before = [], values[0]
    for t, v in samples:
        if before < mid <= v and (not found or t - found[-1] >= gap_s):
            found.append(round(t, 3))
        before = v
    return found


def analyse(video: list[tuple[float, float]], audio: list[tuple[float, float]], settle_s: float = 0) -> dict:
    flashes, beeps = edges(video, min_range=30), edges(audio, min_range=20)
    offsets = []
    for f in flashes:
        if f < settle_s:
            continue
        near = min(beeps, key=lambda b: abs(b - f), default=None)
        if near is not None and abs(near - f) <= PAIR_WITHIN_S:
            offsets.append(near - f)
    paired = len(offsets)
    if offsets:                                  # drop stray sounds or flashes, not the phone's
        mid = statistics.median(offsets)
        offsets = [o for o in offsets if abs(o - mid) * 1000 <= STRAY_MS]
    if paired >= MIN_PAIRS > len(offsets):
        return {"offset_ms": None, "pairs": len(offsets),
                "error": "The timing kept changing during the test. Keep the phone still and try again."}
    if len(offsets) < MIN_PAIRS:
        return {"offset_ms": None, "pairs": len(offsets),
                "error": f"Saw {len(flashes)} flashes and heard {len(beeps)} beeps. Hold the phone close to the "
                         "camera, facing it, with its sound up, and try again."}
    if (max(offsets) - min(offsets)) * 1000 > MAX_SPREAD_MS:
        return {"offset_ms": None, "pairs": len(offsets),
                "error": "The timing kept changing during the test. Keep the phone still and try again."}
    return {"offset_ms": round(statistics.median(offsets) * 1000), "pairs": len(offsets), "error": None}


def suggested_delay(offset_ms: int, current: int) -> int:
    """offset_ms < 0: the sound comes first, so hold it back by that much more."""
    return max(0, min(2000, int(round((current - offset_ms) / 10) * 10)))


def write_state(state: dict, path: Path = SYNC_STATE) -> None:
    write_json_atomic(path, state)


def _measured(folder: Path) -> tuple[list, list]:
    """What the measuring wrote: brightness and loudness over time; empty when it wrote nothing."""
    def read(name):
        try:
            return parse_metadata((folder / name).read_text(errors="replace"))
        except FileNotFoundError:
            return []
    return read("video.txt"), read("audio.txt")


def run_measurement(cfg: Config, enc: EncoderChoice, folder: Path = SYNC_DIR, state: Path = SYNC_STATE,
                    run=subprocess.run, current_ms: int | None = None) -> dict:
    """Record the stream for CAPTURE_S, then measure the recording. current_ms: the sound delay in
    use (the camera's own, else the general one), which the suggestion adds to."""
    current = cfg.audio_delay_ms if current_ms is None else current_ms
    folder.mkdir(parents=True, exist_ok=True)
    clip = folder / "clip.ts"
    write_state({"state": "measuring"}, state)
    for name in ("video.txt", "audio.txt", "clip.ts"):   # never measure the last run's files
        (folder / name).unlink(missing_ok=True)
    try:
        run(capture_command(cfg, clip), capture_output=True, timeout=CAPTURE_S + 30)
        if not clip.exists():
            raise OSError("nothing was recorded")
        run(measure_command(cfg, enc, folder, clip), capture_output=True, timeout=180)
        video, audio = _measured(folder)
        if enc.kind == "vaapi" and not (video and audio):       # slower, but the chip may refuse this
            log.info("The graphics chip did not measure the recording; the processor does")
            run(measure_command(cfg, SOFTWARE, folder, clip), capture_output=True, timeout=180)
            video, audio = _measured(folder)
        if not (video and audio):
            raise OSError("nothing was measured")
        result = analyse(video, audio, settle_s=SETTLE_S)
    except subprocess.TimeoutExpired:                # its text holds the command, password included
        result = {"offset_ms": None, "pairs": 0, "error": "The stream could not be read (it took too long)."}
    except Exception as e:                           # noqa: BLE001 - whatever failed, the phone must hear of it
        if not isinstance(e, (OSError, subprocess.SubprocessError)):
            log.exception("The lip-sync test failed")
        result = {"offset_ms": None, "pairs": 0,
                  "error": "The stream could not be read. Check the camera and mic are streaming, then try again."}
    finally:
        clip.unlink(missing_ok=True)
    if result["offset_ms"] is None:
        out = {"state": "failed", **result}
    else:
        out = {"state": "done", **result, "current_ms": current,
               "suggested_ms": suggested_delay(result["offset_ms"], current)}
    write_state(out, state)
    return out
