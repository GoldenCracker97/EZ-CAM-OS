"""Find cameras and microphones from sysfs, and pick which to use."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

# HDMI capture devices: the camera's picture comes in over HDMI. Chosen before webcams, and
# their sound is the camera's own (never picked automatically). "camlink" is the kind's name.
CAMLINK_IDS = {
    ("0fd9", "0066"),   # Elgato Cam Link 4K
    ("534d", "2109"),   # MacroSilicon MS2109: most cheap USB 2 HDMI capture sticks
    ("345f", "2130"),   # MacroSilicon MS2130: cheap USB 3 HDMI capture sticks
}
CAPTURE_WORDS = ("capture", "hdmi")      # in the name of capture devices with other chips


@dataclass(frozen=True)
class Camera:
    id: str
    name: str
    dev: str
    kind: Literal["camlink", "webcam"]
    usb_path: str
    vid: str
    pid: str


@dataclass(frozen=True)
class Mic:
    card_id: str
    name: str
    alsa_device: str
    usb_path: str
    vid: str
    pid: str


@dataclass(frozen=True)
class AudioSource:
    kind: Literal["usb-mic", "webcam-mic", "camera-audio", "silent"]
    mic: Mic | None


def _read(path: Path) -> str:
    """A name or number the kernel gives for a device. It cuts long camera names at 31 bytes, which can
    split a letter, and passes on whatever else the maker put in: only what can be shown is kept."""
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    return "".join(c for c in text if c.isprintable()).strip()


def _usb_device(node: Path) -> Path | None:
    """Walk up from a class node's device link to the USB device directory."""
    try:
        cur = (node / "device").resolve()
    except OSError:
        return None
    for _ in range(8):
        if (cur / "idVendor").exists():
            return cur
        if cur.parent == cur:
            break
        cur = cur.parent
    return None


def plug_number(usb_path: str, sys_root: Path = Path("/sys")) -> str | None:
    """The number the kernel gave this USB device when it was plugged in: a new one every time."""
    return _read(Path(sys_root) / "bus" / "usb" / "devices" / usb_path / "devnum") or None


def list_cameras(sys_root: Path = Path("/sys"), dev_root: Path = Path("/dev")) -> list[Camera]:
    base = Path(sys_root) / "class" / "video4linux"
    if not base.is_dir():
        return []
    result = []
    for node in base.iterdir():
        if _read(node / "index") != "0":
            continue
        usb = _usb_device(node)
        if usb is None:
            if _read(node / "name").startswith("vivid-"):      # the kernel's virtual test camera
                result.append(Camera(f"vivid@{node.name}", _read(node / "name"), str(Path(dev_root) / node.name),
                                     "webcam", f"virtual-{node.name}", "0000", "0000"))
            continue
        vid, pid = _read(usb / "idVendor"), _read(usb / "idProduct")
        name = (_read(node / "name") + " " + _read(usb / "product")).lower()
        capture = (vid, pid) in CAMLINK_IDS or any(w in name for w in CAPTURE_WORDS)
        kind = "camlink" if capture else "webcam"
        result.append(
            Camera(
                id=f"{vid}:{pid}@{usb.name}",
                name=_read(node / "name") or usb.name,
                dev=str(Path(dev_root) / node.name),
                kind=kind,
                usb_path=usb.name,
                vid=vid,
                pid=pid,
            )
        )
    return sorted(result, key=lambda c: c.usb_path)


def list_mics(sys_root: Path = Path("/sys"), proc_root: Path = Path("/proc")) -> list[Mic]:
    base = Path(sys_root) / "class" / "sound"
    if not base.is_dir():
        return []
    result = []
    for node in base.iterdir():
        if not node.name.startswith("card") or not node.name[4:].isdigit():
            continue
        proc = Path(proc_root) / "asound" / node.name
        if not any(proc.glob("pcm*c")):
            continue
        usb = _usb_device(node)
        if usb is None:
            continue
        vid, pid = _read(usb / "idVendor"), _read(usb / "idProduct")
        card_id = _read(node / "id") or _read(proc / "id")
        result.append(
            Mic(
                card_id=card_id,
                name=_read(usb / "product") or card_id,
                alsa_device=f"plughw:CARD={card_id},DEV=0",
                usb_path=usb.name,
                vid=vid,
                pid=pid,
            )
        )
    return sorted(result, key=lambda m: m.usb_path)


def select_camera(cameras: list[Camera], setting: str, in_use: str | None = None,
                  corner: str = "") -> tuple[Camera | None, bool]:
    """in_use: the id of the camera streaming now. On automatic it stays, so plugging in another
    webcam never takes over a live stream; only a capture device goes before a webcam.
    corner: the name of the camera chosen for the corner picture. On automatic it is the main one
    only while there is no other: it stands in, and gives way when the main camera is back."""
    def auto() -> Camera | None:
        main = [c for c in cameras if c.name.lower() != corner.lower()] or cameras
        first = [c for c in main if c.kind == "camlink"] or main
        return next((c for c in first if c.id == in_use), first[0] if first else None)

    if setting.lower() == "auto":
        return auto(), False
    for c in cameras:
        if c.name.lower() == setting.lower():
            return c, False
    return auto(), True


def mic_id(mic: Mic | None) -> str | None:
    """Which microphone, on which USB port and sound card: a replugged one may get another card."""
    return f"{mic.vid}:{mic.pid}@{mic.usb_path}#{mic.card_id}" if mic else None


def mic_kind(mic: Mic, cameras: list[Camera]) -> Literal["usb-mic", "webcam-mic", "camera-audio"]:
    if (mic.vid, mic.pid) in CAMLINK_IDS or mic.usb_path in {c.usb_path for c in cameras if c.kind == "camlink"}:
        return "camera-audio"  # the camera's own sound, carried over HDMI
    if mic.usb_path in {c.usb_path for c in cameras}:
        return "webcam-mic"
    return "usb-mic"


def select_audio(mics: list[Mic], camera: Camera | None, cameras: list[Camera], in_use: str | None = None) -> AudioSource:
    """The automatic choice: a dedicated USB mic (the one in use, if there are several), else the
    selected webcam's mic, else silence."""
    dedicated = [m for m in mics if mic_kind(m, cameras) == "usb-mic"]
    if dedicated:
        return AudioSource("usb-mic", next((m for m in dedicated if mic_id(m) == in_use), dedicated[0]))
    if camera is not None:
        for m in mics:
            if mic_kind(m, cameras) == "webcam-mic" and m.usb_path == camera.usb_path:
                return AudioSource("webcam-mic", m)
    return AudioSource("silent", None)


def choose_audio(mics: list[Mic], camera: Camera | None, cameras: list[Camera],
                 setting: str, in_use: str | None = None) -> tuple[AudioSource, bool]:
    """Apply the `mic` setting. The bool is True when a named mic wasn't found and auto was used."""
    if setting.lower() == "auto":
        return select_audio(mics, camera, cameras, in_use), False
    if setting.lower() == "none":
        return AudioSource("silent", None), False
    for m in mics:
        if m.name.lower() == setting.lower():
            return AudioSource(mic_kind(m, cameras), m), False
    return select_audio(mics, camera, cameras, in_use), True
