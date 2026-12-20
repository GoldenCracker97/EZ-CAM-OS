"""Build the status shown on the web page."""
from __future__ import annotations

import json
import urllib.request

from .config import Config
from .mediamtx import stream_address
from .paths import MEDIAMTX_API

STREAMLABS_READER_TYPES = {"rtspSession", "rtspsSession"}
CAMERA_LABELS = {"streaming": "Streaming", "no_camera": "No camera connected", "no_signal": "No camera signal"}


def fetch_path_info(api: str = MEDIAMTX_API, timeout: float = 2) -> dict | None:
    try:
        with urllib.request.urlopen(f"{api}/v3/paths/get/camera", timeout=timeout) as r:
            data = json.load(r)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def bitrate_mbps(prev: tuple[float, int] | None, cur: tuple[float, int]) -> float | None:
    if prev is None or cur[0] - prev[0] <= 0:
        return None
    return (cur[1] - prev[1]) * 8 / (cur[0] - prev[0]) / 1_000_000


def security_notes(cfg: Config) -> list[str]:
    """What is still open, in plain words. Empty when every protection is on."""
    notes = []
    if not cfg.stream_password:
        notes.append("Anyone on your network can watch the stream. Set stream_password to require a password.")
    if not cfg.stream_encryption:
        notes.append("The stream is not encrypted on your network. Set stream_encryption = true to encrypt it.")
    if not cfg.web_password:
        notes.append("Anyone on your network can change settings on this page. Set web_password to protect it.")
    if cfg.setup_hotspot_password == Config().setup_hotspot_password:
        notes.append("The setup hotspot uses the default password. Set setup_hotspot_password to your own.")
    return notes


def summarize(cfg: Config, pipeline: dict, config_state: dict, path_info: dict | None,
              wifi: dict | None, uptime_s: float, bitrate: float | None) -> dict:
    camera = pipeline.get("camera")
    if path_info and path_info.get("ready"):
        camera_status = "streaming"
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

    readers = (path_info or {}).get("readers") or []
    return {
        "stream_url": stream_address(cfg),
        "stream_protected": bool(cfg.stream_password),
        "stream_encrypted": cfg.stream_encryption,
        "preview_embedded": not (cfg.stream_password or cfg.stream_encryption),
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
        "encoder_label": "Hardware (Intel)" if pipeline.get("encoder") == "vaapi" else "Software",
        "bitrate_mbps": round(bitrate, 1) if bitrate is not None else None,
        "streamlabs_connected": any(r.get("type") in STREAMLABS_READER_TYPES for r in readers),
        "wifi": wifi,
        "uptime_s": uptime_s,
        "config_source": {"source": config_state.get("source", "default"),
                          "stick_label": config_state.get("stick_label")},
        "warnings": list(config_state.get("warnings") or []),
    }
