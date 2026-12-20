"""Build a fake /sys, /proc and /dev tree shaped like the real kernel's."""
import os
from pathlib import Path

BUS = "sys/devices/pci0000:00/0000:00:14.0/usb1"


def add_usb_device(root: Path, usb_path: str, vid: str, pid: str) -> Path:
    dev = Path(root) / BUS / usb_path
    (dev / f"{usb_path}:1.0").mkdir(parents=True, exist_ok=True)
    (dev / "idVendor").write_text(vid + "\n")
    (dev / "idProduct").write_text(pid + "\n")
    return dev


def _link(root: Path, cls: str, name: str, usb_path: str, iface: str = "1.0") -> Path:
    root = Path(root)
    target = root / BUS / usb_path / f"{usb_path}:{iface}" / cls / name
    target.mkdir(parents=True, exist_ok=True)
    (target / "device").symlink_to(Path("../.."), target_is_directory=True)
    class_dir = root / "sys" / "class" / cls
    class_dir.mkdir(parents=True, exist_ok=True)
    os.symlink(os.path.relpath(target, class_dir), class_dir / name)
    return target


def add_video(root: Path, n: int, usb_path: str, name: str, index: int = 0) -> None:
    node = _link(root, "video4linux", f"video{n}", usb_path)
    (node / "name").write_text(name + "\n")
    (node / "index").write_text(f"{index}\n")
    dev = Path(root) / "dev"
    dev.mkdir(exist_ok=True)
    (dev / f"video{n}").write_text("")


def add_sound(root: Path, n: int, usb_path: str, card_id: str, capture: bool = True,
              name: str | None = None) -> None:
    node = _link(root, "sound", f"card{n}", usb_path, iface="1.1")
    (node / "id").write_text(card_id + "\n")
    proc = Path(root) / "proc" / "asound" / f"card{n}"
    proc.mkdir(parents=True, exist_ok=True)
    (proc / "id").write_text(card_id + "\n")
    (proc / ("pcm0c" if capture else "pcm0p")).mkdir(exist_ok=True)
    if name is not None:
        (Path(root) / BUS / usb_path / "product").write_text(name + "\n")


def add_onboard_sound(root: Path, n: int, card_id: str) -> None:
    """A non-USB (PCI) sound card with capture, e.g. onboard audio."""
    root = Path(root)
    target = root / "sys/devices/pci0000:00/0000:00:1f.3/sound" / f"card{n}"
    target.mkdir(parents=True, exist_ok=True)
    (target / "device").symlink_to(Path(".."), target_is_directory=True)
    (target / "id").write_text(card_id + "\n")
    class_dir = root / "sys" / "class" / "sound"
    class_dir.mkdir(parents=True, exist_ok=True)
    os.symlink(os.path.relpath(target, class_dir), class_dir / f"card{n}")
    proc = root / "proc" / "asound" / f"card{n}"
    proc.mkdir(parents=True, exist_ok=True)
    (proc / "pcm0c").mkdir()


def add_platform_video(root: Path, n: int, name: str) -> None:
    """A video device that is not on USB, like the kernel's virtual test camera (vivid)."""
    root = Path(root)
    target = root / "sys/devices/platform/vivid.0/video4linux" / f"video{n}"
    target.mkdir(parents=True, exist_ok=True)
    (target / "device").symlink_to(Path("../.."), target_is_directory=True)
    (target / "name").write_text(name + "\n")
    (target / "index").write_text("0\n")
    class_dir = root / "sys" / "class" / "video4linux"
    class_dir.mkdir(parents=True, exist_ok=True)
    os.symlink(os.path.relpath(target, class_dir), class_dir / f"video{n}")
    (root / "dev").mkdir(exist_ok=True)
    (root / "dev" / f"video{n}").write_text("")
