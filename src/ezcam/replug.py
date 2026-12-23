"""A camera or microphone was plugged in or out: restart the stream only if it matters to it.

`python3 -m ezcam.replug`, started by udev through ezcam-replug.service. Restarting for every
device meant that unplugging a spare webcam interrupted a live stream.
"""
from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

from .config import Config, load_saved
from .devices import Camera, Mic, choose_audio, list_cameras, list_mics, mic_id, select_camera
from .paths import PIPELINE_STATE, SAVED_CONFIG
from .state import read_json

log = logging.getLogger("ezcam.replug")


def _made_at(path: str) -> float | None:
    try:
        return os.stat(path).st_ctime
    except OSError:
        return None


def reason(state: dict, cfg: Config, cameras: list[Camera], mics: list[Mic], made_at=_made_at) -> str | None:
    """Why the running stream has to restart now, or None when the change doesn't concern it."""
    if state.get("status") != "starting":
        return None                                  # not streaming: the stream service looks for devices itself
    used, camera = state.get("camera") or {}, select_camera(cameras, cfg.camera)[0]
    if camera is None or camera.id != used.get("id"):
        return "another camera is to be used" if camera else "the camera is gone"
    if camera.dev != used.get("dev") or (made_at(camera.dev) or 0) > (state.get("updated_at") or 0):
        return "the camera was plugged in again"     # the stream still holds the old connection
    heard, audio = state.get("audio") or {}, choose_audio(mics, camera, cameras, cfg.mic)[0]
    if audio.kind != heard.get("kind") or mic_id(audio.mic) != heard.get("id"):
        return "another microphone is to be used" if audio.mic else "the microphone is gone"
    if audio.mic and any((made_at(str(p)) or 0) > (state.get("updated_at") or 0) for p in pcm_nodes(audio.mic)):
        return "the microphone was plugged in again"
    second = cfg.pip_camera.lower()
    if second and (state.get("extras") or {}).get("pip") != any(c.name.lower() == second and c.id != camera.id for c in cameras):
        return "the second camera changed"
    return None


def pcm_nodes(mic: Mic, proc: Path = Path("/proc/asound"), dev: Path = Path("/dev/snd")) -> list[Path]:
    """The device files of a microphone's sound card."""
    try:
        number = os.readlink(proc / mic.card_id).removeprefix("card")
    except OSError:
        return []
    return sorted(dev.glob(f"pcmC{number}D*c"))


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    why = reason(read_json(PIPELINE_STATE, {}), load_saved(SAVED_CONFIG).config, list_cameras(), list_mics())
    log.info("Devices changed: %s", f"restarting the stream ({why})" if why else "nothing the stream uses")
    if why:
        subprocess.run(["systemctl", "--no-block", "try-restart", "ezcam-pipeline.service"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
