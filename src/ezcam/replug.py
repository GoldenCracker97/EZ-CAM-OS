"""A camera or microphone was plugged in or out: restart the stream only if it matters to it.

`python3 -m ezcam.replug`, started by udev through ezcam-replug.service. Restarting for every
device meant that unplugging a spare webcam interrupted a live stream.
"""
from __future__ import annotations

import logging
import subprocess

from .apply import mark_restart_asked
from .config import Config, load_saved
from .devices import Camera, Mic, choose_audio, list_cameras, list_mics, mic_id, plug_number, select_camera
from .paths import PIPELINE_STATE, SAVED_CONFIG
from .runner import second_camera
from .state import read_json

log = logging.getLogger("ezcam.replug")


def reason(state: dict, cfg: Config, cameras: list[Camera], mics: list[Mic], plugged=plug_number) -> str | None:
    """Why the running stream has to restart now, or None when the change doesn't concern it.

    A device that was unplugged and plugged in again is known by its new USB number. (The time of its
    device file is no sign of it: on a real box that had changed for a microphone nobody touched.)"""
    if state.get("status") != "starting":
        return None                                  # not streaming: the stream service looks for devices itself
    used = state.get("camera") or {}
    camera = select_camera(cameras, cfg.camera, used.get("id"), cfg.pip_camera)[0]
    if camera is None or camera.id != used.get("id"):
        return "another camera is to be used" if camera else "the camera is gone"
    if camera.dev != used.get("dev") or plugged(camera.usb_path) != used.get("plug"):
        return "the camera was plugged in again"     # the stream still holds the old connection
    heard = state.get("audio") or {}
    audio = choose_audio(mics, camera, cameras, cfg.mic, heard.get("id"))[0]
    if audio.kind != heard.get("kind") or mic_id(audio.mic) != heard.get("id"):
        return "another microphone is to be used" if audio.mic else "the microphone is gone"
    if audio.mic and plugged(audio.mic.usb_path) != heard.get("plug"):
        return "the microphone was plugged in again"
    second = second_camera(cfg, camera, cameras)
    now, seen = [second.id, plugged(second.usb_path)] if second else None, state.get("pip_seen")
    if now != seen and (now or state.get("pip")):     # one that was left out of the stream may go unnoticed
        return "the second camera changed"
    return None


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    why = reason(read_json(PIPELINE_STATE, {}), load_saved(SAVED_CONFIG).config, list_cameras(), list_mics())
    log.info("Devices changed: %s", f"restarting the stream ({why})" if why else "nothing the stream uses")
    if why:
        mark_restart_asked()                         # not a stream that failed to start
        subprocess.run(["systemctl", "--no-block", "try-restart", "ezcam-pipeline.service"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
