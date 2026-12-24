"""Pipeline service: pick devices, then hand over to FFmpeg.

Run as `python3 -m ezcam.runner` under systemd (Restart=always). When no
camera is usable it waits and re-checks instead of exiting, so the service
never piles up restarts.
"""
from __future__ import annotations

import logging
import os
import subprocess
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

from .config import Config, load_saved
from .devices import Camera, Mic, choose_audio, list_cameras, list_mics, mic_id, plug_number, select_camera
from .audio import audio_filter
from .camctl import apply_saved, camera_key, hold_frame_rate, saved_audio_delay, saved_framerate
from .graph import DEFAULT_BRB, Extras, png_size
from .encoder import EncoderChoice, from_dict, mjpeg_decode_report, probe, to_dict
from .events import event
from .mediamtx import answers as server_answers, publish_url
from .killswitch import is_off as stream_is_off
from .workspace import busy as workspace_busy
from .modes import Mode, choose_mode, parse_formats, parse_interlaced
from .paths import (BRB_STATE, DEVICES_IN_USE, ENCODER_CACHE, ENCODER_KEPT, EXTRAS_STATE, RESTART_ASKED, FPS_LIMIT, HEVC_SLOW, HWDECODE_STATE,
                    MEDIAMTX_CONFIG, NO_VIDEO, OVERLAYS_DIR, PIPELINE_STATE, RENDER_NODE, SAVED_CONFIG)
from .pipeline import build_ffmpeg_command
from .state import read_json, write_json_atomic

log = logging.getLogger("ezcam.runner")
WAIT_S = 3
GPU_BOOT_WINDOW_S = 30  # how long after power-on to wait for the graphics driver


@dataclass
class PipelinePlan:
    command: list[str] | None
    state: dict


def plan_pipeline(
    cfg: Config,
    cameras: list[Camera],
    mics: list[Mic],
    query_modes: Callable[[str], tuple[list[Mode], bool]],
    enc: EncoderChoice,
    fps_limit: dict | None = None,
    want_extras: bool = False,
    brb_on: bool = False,
    hevc_slow: bool = False,
    camera_framerate: Callable[[str], int | None] = lambda key: None,
    camera_audio_delay: Callable[[str], int | None] = lambda key: None,
    in_use: dict | None = None,
) -> PipelinePlan:
    """fps_limit: the watchdog's lowered frame rate (see watchdog.FpsGuard); only used on automatic."""
    in_use = in_use or {}                        # the camera and microphone of the last stream since the box started
    camera, fallback = select_camera(cameras, cfg.camera, in_use.get("camera"), cfg.pip_camera)
    audio, audio_fallback = choose_audio(mics, camera, cameras, cfg.mic, in_use.get("mic"))
    state = {
        "camera": None,
        "camera_fallback": fallback,
        "camera_setting": cfg.camera,
        "audio": {"kind": audio.kind, "name": audio.mic.name if audio.mic else None,
                  "id": mic_id(audio.mic), "plug": plug_number(audio.mic.usb_path) if audio.mic else None},
        "audio_fallback": audio_fallback,
        "audio_setting": cfg.mic,
        "encoder": enc.kind,
        "encoder_driver": enc.driver,
        "fps_limit": fps_limit if cfg.framerate is None and fps_limit else None,
        # Hardware encoding is required; without it the processor encodes, capped at 30 fps.
        "emergency": enc.kind != "vaapi",
        "decode_cap": None,
        "codec": ("hevc" if cfg.video_codec == "hevc" and enc.kind == "vaapi" and enc.hevc and not hevc_slow
                  else "h264"),
        "codec_fallback": cfg.video_codec == "hevc" and enc.kind == "vaapi" and not enc.hevc,
        # HEVC was tried and the graphics chip could not keep up (the watchdog's CodecGuard)
        "codec_slow": bool(hevc_slow and cfg.video_codec == "hevc" and enc.kind == "vaapi" and enc.hevc),
        "decoder": None,
        # Wanted, but switched off until the box restarts (see guard_extras)
        "extras_off": wants_extras(cfg) and not want_extras,
        "status": "no_camera",
        "updated_at": time.time(),
    }
    if camera is None:
        return PipelinePlan(None, state)
    modes, interlaced = query_modes(camera.dev)
    own = camera_framerate(camera.id.split("@")[0])      # this camera's own frame rate, if it has one
    own_delay = camera_audio_delay(camera.id.split("@")[0])  # and its own sound delay
    delay = own_delay if own_delay is not None else cfg.audio_delay_ms
    state["audio_delay_ms"] = delay
    framerate = own if own is not None else cfg.framerate
    state["framerate_auto"] = framerate is None
    if own is not None:
        state["fps_limit"] = None
    if framerate is None and state["fps_limit"]:
        framerate = state["fps_limit"]["limit"]
    if state["emergency"] and (framerate is None or framerate > EMERGENCY_FPS):
        framerate = EMERGENCY_FPS                # the processor can't be trusted with more, chosen or not
    mode = choose_mode(modes, framerate)
    hw_jpeg = enc.kind == "vaapi" and enc.mjpeg_hw_decode
    if (mode is not None and framerate is None and mode.pixfmt == "MJPG" and mode.fps > CPU_DECODE_MAX_FPS
            and not hw_jpeg):
        # The processor alone cannot decode full-HD JPEG at 60 fps smoothly: without the
        # graphics chip's decoder, an automatic frame rate stops at 30.
        state["decode_cap"] = {"limit": CPU_DECODE_MAX_FPS, "from": mode.fps}
        mode = choose_mode(modes, CPU_DECODE_MAX_FPS)
    state["camera"] = {"id": camera.id, "name": camera.name, "kind": camera.kind, "dev": camera.dev,
                       "plug": plug_number(camera.usb_path)}
    if mode is None:
        state["status"] = "no_mode"
        return PipelinePlan(None, state)
    state["camera"].update(
        width=mode.width, height=mode.height, fps=mode.fps, pixfmt=mode.pixfmt, interlaced=interlaced
    )
    state["status"] = "starting"
    if mode.pixfmt == "MJPG":
        state["decoder"] = "hardware" if enc.kind == "vaapi" and enc.mjpeg_hw_decode else "processor"
    extras = extras_for(cfg, camera, cameras, query_modes, enc, brb_on=brb_on) if want_extras else Extras()
    state["extras"] = {"pip": bool(extras.pip_dev), "logo": bool(extras.logo_path), "brb": bool(extras.brb_path)}
    second = second_camera(cfg, camera, cameras)
    # Noted even when it isn't in the stream (see replug.reason): no use restarting for it again.
    state["pip_seen"] = [second.id, plug_number(second.usb_path)] if second else None
    if second and extras.pip_dev and extras.pip_mode:
        m = extras.pip_mode
        state["pip"] = {"id": second.id, "name": second.name, "kind": second.kind, "dev": second.dev,
                        "width": m.width, "height": m.height, "fps": m.fps}
    cmd = build_ffmpeg_command(camera.dev, mode, interlaced, audio, enc, cfg.video_bitrate_mbps,
                               url=publish_url(cfg), audio_delay_ms=delay, codec=state["codec"],
                               audio_filter=audio_filter(cfg), extras=extras)
    return PipelinePlan(cmd, state)


def query_modes(dev: str) -> tuple[list[Mode], bool]:
    try:
        formats = subprocess.run(["v4l2-ctl", "-d", dev, "--list-formats-ext"],
                                 capture_output=True, text=True, errors="replace", timeout=5)
        current = subprocess.run(["v4l2-ctl", "-d", dev, "--get-fmt-video"],
                                 capture_output=True, text=True, errors="replace", timeout=5)
    except (subprocess.TimeoutExpired, OSError):
        return [], False
    if formats.returncode != 0:
        return [], False
    return parse_formats(formats.stdout), parse_interlaced(current.stdout)


def encoder_key() -> str:
    """What the graphics-chip check depends on: this version (its drivers), the kernel and the
    chip itself. A kept result is reused only while all three are the same."""
    build = read_json(Path("/usr/lib/ezcam/build.json"), {})
    dev = Path("/sys/class/drm") / Path(RENDER_NODE).name / "device"
    try:
        chip = f"{(dev / 'vendor').read_text().strip()}:{(dev / 'device').read_text().strip()}"
    except OSError:
        chip = "none"
    return f"{build.get('version', 'dev')}|{os.uname().release}|{chip}"


def _encoder(exists=os.path.exists, now=time.monotonic, sleep=time.sleep) -> EncoderChoice:
    cached = read_json(ENCODER_CACHE, {})
    if cached.get("kind") in ("vaapi", "software"):
        return from_dict(cached)
    # A hardware result from an earlier start of this same version, kernel and chip: no need to
    # probe again (saves about 1.5 s before the stream starts). Never a software one, below.
    kept = read_json(ENCODER_KEPT, {})
    if (isinstance(kept, dict) and kept.get("key") == encoder_key() and exists(RENDER_NODE)
            and (kept.get("choice") or {}).get("kind") == "vaapi"):
        choice = from_dict(kept["choice"])
        write_json_atomic(ENCODER_CACHE, to_dict(choice))
        return choice
    # Right after power-on the graphics driver may still be loading; probing too
    # early would lock in software encoding until the next reboot.
    while not exists(RENDER_NODE) and now() < GPU_BOOT_WINDOW_S:
        sleep(1)
    choice = probe()
    write_json_atomic(ENCODER_CACHE, to_dict(choice))
    if choice.kind == "vaapi":                   # a software result may only mean the driver was late
        try:
            write_json_atomic(ENCODER_KEPT, {"key": encoder_key(), "choice": to_dict(choice)})
        except OSError:
            pass
    if choice.kind == "vaapi":
        log.info("Encoder: vaapi (driver %s), JPEG decoding: %s, HEVC: %s", choice.driver,
                 "yes" if choice.mjpeg_hw_decode else "no", "yes" if choice.hevc else "no")
    else:
        log.info("Encoder: %s (driver %s)", choice.kind, choice.driver)
    if choice.kind != "vaapi":
        event("No hardware video encoder found: EZ-CAM-OS needs an Intel or AMD graphics chip. Streaming in "
              "emergency mode on the processor, at 30 fps at most", "warning")
    if choice.kind == "vaapi" and not choice.mjpeg_hw_decode:
        # Webcam video is then decoded by the processor, which is heavy. Say why, once per start.
        for line in mjpeg_decode_report(choice.driver):
            log.info(line)
    return choice


CPU_DECODE_MAX_FPS = 30  # JPEG video decoded by the processor
EMERGENCY_FPS = 30      # without a hardware encoder: the most a processor can be trusted with
QUICK_FAIL_S = 30        # a stream that stops sooner than this counts as a failed start
QUICK_FAILS_ALLOWED = 3


def wants_extras(cfg: Config) -> bool:
    return bool(cfg.pip_camera or cfg.logo_enabled or cfg.brb_enabled)


def second_camera(cfg: Config, camera: Camera, cameras: list[Camera]) -> Camera | None:
    """The camera for the corner picture, if one is chosen and connected."""
    wanted = cfg.pip_camera.lower()
    return next((c for c in cameras if c.name.lower() == wanted and c.dev != camera.dev), None) if wanted else None


def extras_for(cfg: Config, camera: Camera, cameras: list[Camera], query_modes, enc: EncoderChoice,
               overlays: Path | None = None, brb_on: bool = False) -> Extras:
    """The picture's extras from the settings: a second camera, the logo and the BRB card."""
    overlays = OVERLAYS_DIR if overlays is None else overlays
    pip = {}
    other = second_camera(cfg, camera, cameras)
    if other is not None:
        modes, _ = query_modes(other.dev)
        # A corner picture needs no more than 720p at 30 fps: less USB and less decoding.
        mode = choose_mode([m for m in modes if m.width <= 1280 and m.height <= 720], 30)
        if mode is not None:
            pip = {"pip_dev": other.dev, "pip_name": other.name, "pip_mode": mode, "pip_corner": cfg.pip_corner,
                   "pip_size_pct": cfg.pip_size_pct,
                   "pip_hw_decode": enc.kind == "vaapi" and enc.mjpeg_hw_decode and mode.pixfmt == "MJPG"}
    logo = {}
    logo_path = overlays / "logo.png"
    if cfg.logo_enabled and png_size(logo_path):
        logo = {"logo_path": str(logo_path), "logo_size": png_size(logo_path), "logo_corner": cfg.logo_corner,
                "logo_size_pct": cfg.logo_size_pct}
    brb = {}
    if cfg.brb_enabled:
        card = next((p for p in (overlays / "brb.png", overlays / "brb.jpg") if p.is_file()), DEFAULT_BRB)
        brb = {"brb_path": str(card), "brb_on": brb_on}
    return Extras(**pip, **logo, **brb)


def note_extras_start(used: bool, now: float | None = None, path=None) -> None:
    path = EXTRAS_STATE if path is None else path
    now, state = time.monotonic() if now is None else now, read_json(path, {})
    state.update(start=now, last_start=now if used else None)
    write_json_atomic(path, state)


def restart_was_asked() -> bool:
    """True once if the stream was restarted on purpose (a settings change); the note is removed."""
    try:
        RESTART_ASKED.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return False


def _quick_fails(state: dict, now: float, deliberate: bool) -> int:
    """A stream that stopped within QUICK_FAIL_S of starting counts as a failed start, unless it
    was restarted on purpose; then the count stays as it was. Times are seconds since power-on, not
    the clock's: that may be set right while the stream already runs."""
    last, fails = state.get("last_start"), state.get("quick_fails", 0)
    if last is not None and now - last >= QUICK_FAIL_S:
        return 0                                 # it ran well, however it ended
    if deliberate:
        return fails
    return fails + 1 if last is not None else 0


def outside_cause(last: dict, cameras: list[Camera], mics: list[Mic], plugged=plug_number) -> bool:
    """Did the last stream end because a device it used was pulled out (it may be back by now, under
    a new number), or with the stream server? That says nothing about the graphics chip: a loose
    plug switched hardware decoding off until the box restarted."""
    there = {c.id: plugged(c.usb_path) for c in cameras} | {mic_id(m): plugged(m.usb_path) for m in mics}
    camera, audio = last.get("camera") or {}, last.get("audio") or {}
    used = [(camera.get("id"), camera.get("plug")), (audio.get("id"), audio.get("plug"))]
    if last.get("pip") and last.get("pip_seen"):
        used.append(tuple(last["pip_seen"]))
    if camera and any(device and there.get(device) != plug for device, plug in used):
        return True
    try:                                         # written at each start of the stream server
        return MEDIAMTX_CONFIG.stat().st_mtime > last["updated_at"]
    except (OSError, KeyError, TypeError):
        return False


def wait_for_server(limit_s: float = 10, answers=None, sleep=time.sleep, now=time.monotonic) -> bool:
    """Until the stream server is up, a stream would only fail, and wait longer and longer for its
    next try. After limit_s it is tried anyway."""
    answers, end = answers or server_answers, now() + limit_s
    while not answers():
        if now() >= end:
            return False
        sleep(0.5)
    return True


def _judge(state: dict, now: float, deliberate: bool) -> tuple[bool, dict]:
    """(use it this time?, what to remember). Three quick failures in a row switch it off. The cause may
    have been another one, so it gets one more try at the next ordinary start: after a stream that ran
    well, or that was restarted on purpose. When that fails too, it is off until the box restarts."""
    if state.get("off"):
        if state.get("final") or not (deliberate or now - state.get("start", now) >= QUICK_FAIL_S):
            return False, dict(state, last_start=None)
        return True, {"quick_fails": QUICK_FAILS_ALLOWED - 1, "last_start": None, "second": True}
    fails = _quick_fails(state, now, deliberate)
    off, second = fails >= QUICK_FAILS_ALLOWED, bool(state.get("second")) and fails > 0
    return not off, {"quick_fails": fails, "last_start": None, "off": off, "second": second, "final": off and second}


def clear_guards() -> bool:
    """It was the camera, not the graphics chip: from the next start on everything is used again.
    True when something was switched off."""
    hw_off, extras_off = (bool(read_json(p, {}).get("off")) for p in (HWDECODE_STATE, EXTRAS_STATE))
    if hw_off:
        write_json_atomic(ENCODER_CACHE, dict(read_json(ENCODER_CACHE, {}), mjpeg_hw_decode=True))
        write_json_atomic(HWDECODE_STATE, {})
    if extras_off:
        write_json_atomic(EXTRAS_STATE, {})
    return hw_off or extras_off


def guard_extras(wanted: bool, now: float | None = None, path=None, deliberate: bool = False) -> bool:
    """Extras allowed this start? Off after three quick failures (see _judge), so a graphics chip that
    can't compose them never takes the stream down."""
    if not wanted:
        return False
    path = EXTRAS_STATE if path is None else path
    if NO_VIDEO.exists():                        # tried without them too: the camera itself sends nothing
        if read_json(path, {}).get("off"):
            event("It was the camera: the second camera, logo and Be Right Back card are back on")
        write_json_atomic(path, {})
        return True
    now, was = time.monotonic() if now is None else now, read_json(path, {})
    use, state = _judge(was, now, deliberate)
    write_json_atomic(path, state)
    if not use and not was.get("off"):
        event("The second camera, logo or Be Right Back card kept stopping the stream, so they are off "
              + ("until the box restarts" if state["final"] else "for now"), "warning")
    return use


def note_stream_start(hw_decode: bool, now: float | None = None, path=None) -> None:
    """Remember when a stream with hardware JPEG decoding started (see guard_hw_decode)."""
    path = HWDECODE_STATE if path is None else path
    now, state = time.monotonic() if now is None else now, read_json(path, {})
    state.update(start=now, last_start=now if hw_decode else None)
    write_json_atomic(path, state)


def guard_hw_decode(enc: EncoderChoice, now: float | None = None, path=None, cache=None,
                    deliberate: bool = False) -> EncoderChoice:
    """Fall back to the processor when hardware JPEG decoding keeps failing.

    It passes its start-up check, but a camera's real video could still upset it. When
    streams with it stop within seconds of starting, three times in a row, it is turned
    off (see _judge), until it is clear that it was the camera (no picture without it either).
    """
    path = HWDECODE_STATE if path is None else path
    cache = ENCODER_CACHE if cache is None else cache
    was = read_json(path, {})
    if NO_VIDEO.exists():
        if was.get("off"):
            enc = replace(enc, mjpeg_hw_decode=True)
            write_json_atomic(cache, to_dict(enc))
            event("It was the camera: hardware JPEG decoding is back on")
        write_json_atomic(path, {})
        return enc
    if not enc.mjpeg_hw_decode and not was.get("off"):
        return enc                                   # a chip that can't
    use, state = _judge(was, time.monotonic() if now is None else now, deliberate)
    write_json_atomic(path, state)
    if use == enc.mjpeg_hw_decode:
        return enc
    enc = replace(enc, mjpeg_hw_decode=use)
    write_json_atomic(cache, to_dict(enc))
    if not use:
        event("Hardware JPEG decoding kept failing, so the processor decodes the camera's video "
              + ("until the box restarts" if state["final"] else "for now"), "warning")
    return enc


_SOUND = {"usb-mic": "USB mic", "webcam-mic": "webcam mic", "camera-audio": "camera audio"}


def start_line(state: dict, enc: EncoderChoice) -> str:
    """The timeline line for a stream start: which camera, picture, sound and encoder."""
    cam, audio = state["camera"], state.get("audio") or {}
    sound = f"{_SOUND[audio['kind']]} {audio.get('name')}" if audio.get("kind") in _SOUND else "none"
    return (f"Stream starting: {cam['name']}, {cam['width']}x{cam['height']} at {cam['fps']:g} fps "
            f"({cam['pixfmt']}); sound: {sound}; encoder: {'hardware' if enc.kind == 'vaapi' else 'software'}"
            + (f"; JPEG decoding: {'hardware' if enc.kind == 'vaapi' and enc.mjpeg_hw_decode else 'processor'}"
               if cam["pixfmt"] == "MJPG" else ""))


def _say(line: str) -> None:
    """On the timeline; only in the details while the stream is tried again and again without a
    picture (watchdog.NoVideo): a camera switched off for the night filled it with thousands of lines."""
    if NO_VIDEO.exists():
        log.info(line)
    else:
        event(line)


def waiting_line(state: dict) -> str:
    if state.get("camera"):
        return f"{state['camera']['name']} is connected but sends no picture the box can use; waiting"
    return "No camera connected; waiting for one"


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    last_status = None
    asked, last = restart_was_asked(), read_json(PIPELINE_STATE, {})
    while True:
        if stream_is_off():
            # The kill switch: nothing touches the camera or the microphone until it is pressed
            # again. Looked at every second, so turning it back on needs nothing else to work.
            if last_status != "off":
                write_json_atomic(PIPELINE_STATE, {"status": "off", "camera": None, "updated_at": time.time()})
                event("Stream off: waiting until it is turned on again")
                last_status = "off"
            time.sleep(1)
            continue
        if workspace_busy() is not None:
            # The Workspace is shrinking videos on the graphics chip: wait without touching the
            # camera or the chip. The job service brings the stream back when it is done.
            write_json_atomic(PIPELINE_STATE, {"status": "workspace", "camera": None, "updated_at": time.time()})
            if last_status != "workspace":
                event("Stream waiting: the workspace is shrinking videos")
                last_status = "workspace"
            time.sleep(WAIT_S)
            continue
        wait_for_server()
        cfg, cameras, mics = load_saved(SAVED_CONFIG).config, list_cameras(), list_mics()
        # This start follows a restart on purpose, a pulled plug or a restarted stream server: no failure of the stream.
        deliberate = asked or outside_cause(last, cameras, mics)
        enc = guard_hw_decode(_encoder(), deliberate=deliberate)
        plan = plan_pipeline(cfg, cameras, mics, query_modes, enc, read_json(FPS_LIMIT, None),
                             want_extras=guard_extras(wants_extras(cfg), deliberate=deliberate),
                             brb_on=bool(read_json(BRB_STATE, {}).get("on")),
                             hevc_slow=HEVC_SLOW.exists(), camera_framerate=saved_framerate,
                             camera_audio_delay=saved_audio_delay, in_use=read_json(DEVICES_IN_USE, {}))
        write_json_atomic(PIPELINE_STATE, plan.state)
        if plan.command is not None:
            if enc.driver:
                os.environ["LIBVA_DRIVER_NAME"] = enc.driver
            camera = plan.state["camera"]
            write_json_atomic(DEVICES_IN_USE, {"camera": camera["id"], "mic": plan.state["audio"]["id"]})
            for cam in filter(None, (camera, plan.state.get("pip"))):          # and the one in the corner
                if cam.get("kind") == "webcam" and hold_frame_rate(cam["dev"]):
                    _say(f"{cam['name']} set to keep its frame rate in dim light")
                if apply_saved(cam["dev"], camera_key(cam)):
                    log.info("%s: saved picture settings applied", cam["name"])
            _say(start_line(plan.state, enc))
            note_stream_start("-hwaccel" in plan.command)
            note_extras_start("-filter_complex" in plan.command)
            log.info("Starting stream: %s", " ".join(plan.command))
            os.execvp(plan.command[0], plan.command)
        if plan.state["status"] != last_status:
            event(waiting_line(plan.state))
            last_status = plan.state["status"]
        time.sleep(WAIT_S)


if __name__ == "__main__":
    raise SystemExit(main())
