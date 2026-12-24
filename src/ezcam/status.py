"""Build the status shown on the web page."""
from __future__ import annotations

import json
import urllib.request

from .config import OLD_HOTSPOT_DEFAULT, Config
from .health import uneven
from .mediamtx import srt_address, srt_off_reason, stream_address
from .paths import MEDIAMTX_API

STREAMLABS_READER_TYPES = {"rtspSession", "rtspsSession", "srtConn"}
READER_LISTS = {"rtspsessions": "rtsp", "rtspssessions": "rtsps", "srtconns": "srt"}


def _fetch_list(name: str, api: str = MEDIAMTX_API, timeout: float = 2) -> dict | None:
    try:
        with urllib.request.urlopen(f"{api}/v3/{name}/list", timeout=timeout) as r:
            return json.load(r)
    except (OSError, ValueError):
        return None                                   # off (404) or not answering


def outside_readers(fetch=_fetch_list) -> list[dict] | None:
    """Who watches the stream from another computer: Streamlabs, OBS. The box's own readers
    (the Twitch output, the lip-sync test, its own FFmpeg) connect from the box itself and are
    left out. None when the stream server isn't answering at all."""
    found, answered = [], False
    for name, kind in READER_LISTS.items():
        data = fetch(name)
        if data is None:
            continue
        answered = True
        for item in data.get("items") or []:
            if item.get("state") != "read" or item.get("path") != "camera":
                continue
            host = str(item.get("remoteAddr", "")).rsplit(":", 1)[0].strip("[]")
            if host in ("127.0.0.1", "::1", "localhost") or host.startswith("::ffff:127."):
                continue
            found.append({"kind": kind, "address": host})
    return found if answered else None


CHIPS = {"iHD": "Intel", "i965": "Intel", "radeonsi": "AMD"}
CAMERA_LABELS = {"streaming": "Streaming", "no_camera": "No camera connected", "no_signal": "No camera signal",
                 "workspace": "Stream off: the workspace is shrinking videos", "off": "Stream stopped"}


def fetch_path_info(api: str = MEDIAMTX_API, timeout: float = 2) -> dict | None:
    try:
        with urllib.request.urlopen(f"{api}/v3/paths/get/camera", timeout=timeout) as r:
            data = json.load(r)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def bitrate_mbps(prev: tuple[float, int] | None, cur: tuple[float, int]) -> float | None:
    if prev is None or cur[0] - prev[0] <= 0 or cur[1] < prev[1]:      # (the counter began again)
        return None
    return (cur[1] - prev[1]) * 8 / (cur[0] - prev[0]) / 1_000_000


def health_summary(health: dict, now: float, max_age_s: float = 15) -> dict | None:
    """The watchdog's newest numbers, rounded for the page; None when it has stopped reporting."""
    at = health.get("at")
    if not isinstance(at, (int, float)) or now - at > max_age_s:
        return None
    stream = health.get("stream") or {}

    def whole(key):
        return round(health[key]) if isinstance(health.get(key), (int, float)) else None

    def tenth(key):
        return round(stream[key], 1) if isinstance(stream.get(key), (int, float)) else None

    return {"cpu_percent": whole("cpu_percent"), "temp_c": whole("temp_c"),
            "mem_used_mb": whole("mem_used_mb"), "mem_total_mb": whole("mem_total_mb"),
            "camera_fps": tenth("camera_fps"), "encode_fps": tenth("encode_fps"),
            "expected_fps": stream.get("expected_fps"), "repeated": stream.get("repeated"),
            "dropped": stream.get("dropped"), "seconds": stream.get("seconds"),
            "stutter": bool(stream.get("stutter")), "restarts_last_hour": health.get("restarts_last_hour") or 0,
            "srt": health.get("srt") if isinstance(health.get("srt"), dict) else None,
            "mic_silent_s": health.get("mic_silent_s") or 0,
            "behind_s": whole("behind_s") or 0,
            "twitch": health.get("twitch") if isinstance(health.get("twitch"), dict) else None,
            "pip_fps": round(health["pip_fps"], 1) if isinstance(health.get("pip_fps"), (int, float)) else None}


def twitch_label(cfg: Config, state: dict | None) -> str:
    if cfg.twitch_mode == "off":
        return "Off"
    if not cfg.twitch_stream_key:
        return "Needs a stream key"
    if state and state.get("live"):
        if state.get("refused"):
            return "Twitch doesn't take the stream. Is the stream key right? Trying again"
        return {"backup": "Live from the box (backup)", "manual": "Live from the box",
                "always": "Live from the box"}.get(state.get("reason"), "Live from the box")
    return {"backup": "Ready as backup (if Streamlabs or OBS drops out)", "manual": "Ready: press Go live",
            "always": "Waiting for the camera"}[cfg.twitch_mode]


def stutter_warning(health: dict | None) -> str | None:
    if not health or not health["stutter"]:
        return None
    expected, camera, encode = health["expected_fps"], health["camera_fps"], health["encode_fps"]
    if expected and encode is not None and encode < 0.9 * expected:
        why = f"the box is encoding {encode:.0f} of {expected:g} frames per second."
    elif expected and camera is not None and not uneven(health["repeated"] or 0, health["dropped"] or 0):
        why = f"the camera is delivering {camera:.0f} of {expected:g} frames per second."
    else:
        why = (f"frames are arriving unevenly ({health['repeated']} repeated, {health['dropped']} dropped "
               f"in the last {health['seconds']} seconds).")
    return "The picture is stuttering: " + why


def security_notes(cfg: Config) -> list[str]:
    """What is still open, in plain words. Empty when every protection is on."""
    notes = []
    if not cfg.stream_password:
        notes.append("Anyone on your network can watch the stream. Set a stream password under Settings, Stream.")
    if not cfg.stream_encryption:
        notes.append("The stream is not encrypted on your network. Turn on encryption under Settings, Stream.")
    if not cfg.web_password:
        notes.append("Anyone on your network can change settings on this page. Set a page password below.")
    if cfg.setup_hotspot_password == OLD_HOTSPOT_DEFAULT:          # set before v0.2.6, still the shared one
        notes.append("The setup hotspot uses the default password. Change it below.")
    return notes


# What the stream service's note says about the box; the rest is about the stream it started.
BOX_FACTS = ("encoder", "encoder_driver", "emergency", "codec", "codec_fallback", "audio_setting", "updated_at")


def pipeline_now(pipeline: dict, off: bool, busy: bool, ready: bool) -> dict:
    """The stream service's last note, or that the stream was stopped on purpose. The Workspace stops
    the service itself, and the kill switch is faster than it: what it noted about its last stream
    (a lowered frame rate, a second camera) is old news then."""
    stopped = "off" if off else "workspace" if busy else None
    if not stopped or ready:
        return pipeline
    return {**{k: v for k, v in pipeline.items() if k in BOX_FACTS}, "status": stopped, "camera": None}


def summarize(cfg: Config, pipeline: dict, config_state: dict, path_info: dict | None,
              wifi: dict | None, uptime_s: float, bitrate: float | None, health: dict | None = None,
              wired: dict | None = None, outside: list | None = None) -> dict:
    camera = pipeline.get("camera")
    if path_info and path_info.get("ready"):
        camera_status = "streaming"
    elif pipeline.get("status") in ("off", "workspace"):         # stopped on purpose
        camera_status = pipeline["status"]
    elif camera is None:
        camera_status = "no_camera"
    else:
        camera_status = "no_signal"

    resolution = None
    if camera and camera.get("width"):
        resolution = f"{camera['width']}x{camera['height']} @ {format(camera['fps'], 'g')} fps"

    audio = pipeline.get("audio") or {}
    kind = audio.get("kind")
    if kind == "usb-mic":
        audio_label = f"USB mic: {audio.get('name')}"
    elif kind == "webcam-mic":
        audio_label = f"Webcam mic: {audio.get('name')}"
    elif kind == "camera-audio":
        audio_label = f"Camera audio: {audio.get('name')}"
    elif pipeline.get("audio_setting") == "none":
        audio_label = "Microphone off (silent audio)"
    else:
        audio_label = "No mic (silent audio)"

    stopped = camera_status in ("off", "workspace")          # nothing is encoding or listening right now
    if stopped:
        audio_label = "Stopped with the stream"
    if cfg.mic_muted and kind in ("usb-mic", "webcam-mic", "camera-audio"):
        audio_label += " (muted)"
    readers = (path_info or {}).get("readers") or []
    warnings = list(config_state.get("warnings") or [])
    stutter = None if stopped else stutter_warning(health)
    if stutter:
        warnings.append(stutter)
    if ((health or {}).get("twitch") or {}).get("refused"):
        warnings.append("You're not live on Twitch: it doesn't take the box's stream. Check the stream key under Settings, "
                        "Twitch, and the internet connection. The box goes on trying.")
    if pipeline.get("emergency"):
        warnings.append("No hardware video encoder was found. EZ-CAM-OS needs an Intel or AMD graphics chip; "
                        "until then the processor encodes the stream at 30 fps at most, and it may stutter.")
    if pipeline.get("codec_fallback"):
        warnings.append("HEVC is not supported by this graphics chip, so the stream uses H.264.")
    if pipeline.get("codec_slow"):
        warnings.append("HEVC could not keep up at this frame rate on this graphics chip, so the stream switched to "
                        "H.264. Choose H.264 under Settings, Stream, or HEVC at 30 fps.")
    if ((health or {}).get("mic_silent_s") or 0) >= 60 and not cfg.mic_muted and kind in ("usb-mic", "webcam-mic",
                                                                                              "camera-audio"):
        warnings.append("The microphone has been silent for over a minute. Is it muted on the mic itself, turned "
                        "down, or unplugged?")
    cap = pipeline.get("decode_cap")
    if cap:
        warnings.append(f"Using {cap['limit']} fps: {cap['from']:g} fps from this camera needs the graphics chip to "
                        "decode its video, and that is not available.")
    limit = pipeline.get("fps_limit")
    if limit:
        warnings.append(f"Frame rate lowered to {limit['limit']} fps because the box could not keep up at "
                        f"{limit['from']:g} fps. Choose a frame rate under Settings, Camera and picture to change this.")
    behind = (health or {}).get("behind_s") or 0
    if behind >= 5 and not stopped:
        warnings.append(f"The stream is {behind} seconds behind, because the box can't keep up with it. Choose a lower "
                        "frame rate under Settings, Camera and picture, or switch off the second camera, logo or card.")
    restarts = (health or {}).get("restarts_last_hour") or 0
    if restarts >= 4:
        warnings.append(f"The stream restarted {restarts} times in the last hour. The timeline on the System tab "
                        "shows why.")
    if pipeline.get("extras_off"):
        warnings.append("The second camera, logo and Be right back card are off, because the stream kept stopping with "
                        "them. Restart the box to try them again.")
    elif cfg.pip_camera and pipeline.get("status") == "starting" and camera and not pipeline.get("pip"):
        warnings.append(f"The second camera ({cfg.pip_camera}) " + (
            "sends no picture the box can use, so the corner is empty." if pipeline.get("pip_seen") else
            "is the main picture right now, so the corner is empty. Connect another camera, or choose a different "
            "one for the corner under Settings, Extras." if camera.get("name", "").lower() == cfg.pip_camera.lower() else
            "isn't connected, so the corner is empty."))
    chip = CHIPS.get(pipeline.get("encoder_driver"), "Intel")
    pip = pipeline.get("pip") if isinstance(pipeline.get("pip"), dict) else None
    pip_label = f"{pip['name']}, {pip['width']}x{pip['height']} @ {pip['fps']:g} fps" if pip else None
    if health is not None:
        health = dict(health, pip_expected_fps=pip["fps"] if pip else None)
        if not pip:
            health["pip_fps"] = None
        got = health.get("pip_fps")
        if pip and isinstance(got, (int, float)) and got < 0.85 * pip["fps"]:
            warnings.append(f"The second camera ({pip['name']}) is delivering {got:.0f} of {pip['fps']:g} frames "
                            "per second, so the corner picture stutters.")
    return {
        "stream_url": stream_address(cfg),
        "srt_url": srt_address(cfg),
        "srt_note": srt_off_reason(cfg),
        "stream_protected": bool(cfg.stream_password),
        "stream_encrypted": cfg.stream_encryption,
        "security_notes": security_notes(cfg),
        "camera_status": camera_status,
        "camera_label": CAMERA_LABELS[camera_status],
        "camera_name": camera.get("name") if camera else None,
        "resolution": resolution,
        "camera_fallback_note": "Chosen camera not found, using automatic choice"
        if pipeline.get("camera_fallback") else None,
        "audio_label": audio_label,
        "audio_fallback_note": "Chosen microphone not found, using automatic choice"
        if pipeline.get("audio_fallback") else None,
        "encoder_label": "Stopped with the stream" if stopped else f"Hardware ({chip})" + (", HEVC" if pipeline.get("codec") == "hevc" else "")
        if pipeline.get("encoder") == "vaapi" else (
            "Software (emergency mode)" if pipeline.get("emergency") else "Software"),
        "decode_label": {"hardware": f"Hardware ({chip})", "processor": "Processor"}.get(
            pipeline.get("decoder")) if pipeline.get("camera") else None,
        "twitch_label": twitch_label(cfg, (health or {}).get("twitch")),
        "twitch_live": bool(((health or {}).get("twitch") or {}).get("live")),
        "network_label": "Wired (Ethernet)" if wired else (f"WiFi: {wifi['ssid']} ({wifi['signal']}%)" if wifi
                                                          else "Not connected"),
        "bitrate_mbps": round(bitrate, 1) if bitrate is not None else None,
        # From the readers' addresses when known, so the box's own readers don't count.
        "streamlabs_connected": bool(outside) if outside is not None
        else any(r.get("type") in STREAMLABS_READER_TYPES for r in readers),
        "wifi": wifi,
        "uptime_s": uptime_s,
        "config_source": {"source": config_state.get("source", "default"),
                          "stick_label": config_state.get("stick_label")},
        "warnings": warnings,
        "pip_label": pip_label,
        "health": health,
    }
