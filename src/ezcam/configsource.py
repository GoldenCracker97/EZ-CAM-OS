"""Find ezcam.conf on a USB stick or SD card, save it, and write changes back."""
from __future__ import annotations

import logging
import os
import subprocess
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Protocol

from .config import Config, blank_text, changed_keys, load_saved, parse, read_text_file, save_atomic, to_text

log = logging.getLogger("ezcam.configsource")

CONFIG_FS = {"vfat", "exfat", "ntfs", "ntfs3"}
CONFIG_NAMES = ("ezcam.conf", "ezcam.conf.txt")


@dataclass(frozen=True)
class UsbVolume:
    device: str
    label: str
    fstype: str


@dataclass(frozen=True)
class StickConfig:
    device: str
    label: str
    text: str


@dataclass
class ApplyResult:
    config: Config
    changed: set[str]
    warnings: list[str] = field(default_factory=list)


class Mounter(Protocol):
    def mount(self, device: str, target: Path, readonly: bool) -> bool: ...
    def unmount(self, target: Path) -> None: ...


class SystemMounter:
    def __init__(self, run=subprocess.run):
        self.run = run
        self.error = ""          # why the last mount failed, for the logs

    def mount(self, device: str, target: Path, readonly: bool) -> bool:
        Path(target).mkdir(parents=True, exist_ok=True)
        opts = ("ro" if readonly else "rw") + ",noexec,nosuid,nodev"
        self.error = ""
        try:
            r = self.run(["mount", "-o", opts, device, str(target)], capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as e:
            self.error = str(e)
            return False
        if r.returncode != 0:
            err = r.stderr or b""
            self.error = (err.decode(errors="replace") if isinstance(err, bytes) else str(err)).strip()
        return r.returncode == 0

    def unmount(self, target: Path) -> None:
        try:
            self.run(["umount", str(target)], capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:
            Path(target).rmdir()
        except OSError:
            pass


def _mmc_disks(sys_root: Path, wanted: str) -> set[str]:
    result = set()
    base = Path(sys_root) / "block"
    if not base.is_dir():
        return result
    for disk in base.glob("mmcblk*"):
        try:
            kind = (disk / "device" / "type").read_text().strip()
        except OSError:
            continue
        if kind == wanted:
            result.add(f"/dev/{disk.name}")
    return result


def sd_card_disks(sys_root: Path = Path("/sys")) -> set[str]:
    """Disks in a built-in SD card slot (not internal eMMC storage)."""
    return _mmc_disks(sys_root, "SD")


def emmc_disks(sys_root: Path = Path("/sys")) -> set[str]:
    """Built-in (soldered) eMMC storage."""
    return _mmc_disks(sys_root, "MMC")


def list_config_volumes(lsblk: dict, sd_disks: set[str] = frozenset()) -> list[UsbVolume]:
    """Volumes that may hold ezcam.conf: on USB drives or SD cards."""
    found = []

    def walk(node: dict, removable: bool) -> None:
        if removable and (node.get("fstype") or "") in CONFIG_FS:
            found.append(UsbVolume(node["name"], node.get("label") or "", node["fstype"]))
        for child in node.get("children") or []:
            walk(child, removable)

    for disk in lsblk.get("blockdevices") or []:
        walk(disk, disk.get("tran") == "usb" or disk.get("name") in sd_disks)
    return sorted(found, key=lambda v: v.device)


def find_config_file(mount_dir: Path) -> Path | None:
    try:
        entries = {p.name.lower(): p for p in Path(mount_dir).iterdir()}
    except OSError:
        return None
    for name in CONFIG_NAMES:
        if name in entries:
            return entries[name]
    return None


def _mount_dir(mount_root: Path, device: str) -> Path:
    return Path(mount_root) / Path(device).name


def scan_sticks(volumes: list[UsbVolume], mounter: Mounter, mount_root: Path) -> tuple[StickConfig | None, list[str]]:
    found: list[StickConfig] = []
    for vol in volumes:
        target = _mount_dir(mount_root, vol.device)
        if not mounter.mount(vol.device, target, True):
            log.warning("Could not read %s", vol.device)
            continue
        try:
            path = find_config_file(target)
            if path is not None:
                found.append(StickConfig(vol.device, vol.label, read_text_file(path)))
        except OSError as e:
            log.warning("Could not read config on %s: %s", vol.device, e)
        finally:
            mounter.unmount(target)
    # Files the box has blanked (an SD card that stays in its slot) never hide one that is filled in.
    found = [f for f in found if not is_blank(f.text)] or found[:1]
    if not found:
        return None, []
    warnings = []
    if len(found) > 1:
        names = ", ".join(f.label or f.device for f in found)
        warnings.append(f"Settings files found on several drives ({names}); using {found[0].label or found[0].device}")
    return found[0], warnings


def is_blank(text: str) -> bool:
    """A settings file that fills in nothing, like the one the box leaves on a stick. One that holds
    only mistakes is not blank: they have to be reported."""
    r = parse(text, box=Config(wifi_ssid="any"))
    return not r.present and not r.warnings


NO_SETTINGS = "No settings yet: plug in a USB stick or SD card with ezcam.conf on it"


def still_true(warnings: list[str], cfg: Config, changed: set[str]) -> list[str]:
    """What is left of the warnings about a settings file (or none) after settings were saved on the
    page: one about a setting that was changed there has been dealt with."""
    def over(w: str) -> bool:
        if w == NO_SETTINGS:
            return True
        if w.startswith("wifi_ssid is not set"):
            return bool(cfg.wifi_ssid)
        if "stream password" in w:
            return "stream_password" in changed
        return w.split(" ")[0].rstrip(":") in changed
    return [w for w in warnings if not over(w)]


def apply_text(text: str, saved_path: Path) -> ApplyResult:
    new = parse(text)
    old = load_saved(saved_path).config
    changed = changed_keys(old, new.config)
    warnings = list(new.warnings)
    if changed or not Path(saved_path).exists():
        try:
            save_atomic(saved_path, to_text(new.config))
        except OSError as e:
            log.warning("Could not save settings to %s: %s", saved_path, e)
            warnings.append("Settings could not be saved on the box; they apply until the next restart")
    return ApplyResult(new.config, changed, warnings)


def apply_stick_text(text: str, saved_path: Path) -> ApplyResult:
    """A settings stick changes only the settings it fills in; everything else stays as the box
    has it (set on the status page, or by an earlier stick)."""
    old = load_saved(saved_path).config
    new = parse(text, box=old)
    merged = replace(old, **{k: getattr(new.config, k) for k in new.present})
    changed = changed_keys(old, merged)
    warnings = list(new.warnings)
    if changed or not Path(saved_path).exists():
        try:
            save_atomic(saved_path, to_text(merged))
        except OSError as e:
            log.warning("Could not save settings to %s: %s", saved_path, e)
            warnings.append("Settings could not be saved on the box; they apply until the next restart")
    return ApplyResult(merged, changed, warnings)


def blank_stick(device: str, mounter: Mounter, mount_root: Path, hotspot_password: str = "") -> bool:
    """Replace the stick's settings file with the blank template, so its WiFi password and other
    secrets don't stay on it. Only an existing settings file is replaced; nothing is created."""
    target = _mount_dir(mount_root, device)
    if not mounter.mount(device, target, False):
        return False
    try:
        dest = find_config_file(target)
        if dest is None:
            return False
        tmp = dest.with_name(dest.name + ".tmp")
        with open(tmp, "w", encoding="utf-8", newline="\r\n") as f:      # Windows Notepad friendly
            text = blank_text()
            if hotspot_password:
                # The box has no screen: this is where its setup WiFi password can be found later.
                text = (f"# This box's setup WiFi password (EZCam-Setup): {hotspot_password}\n"
                        "# You only need it if the box can't join your WiFi and starts its setup hotspot.\n"
                        "#\n") + text
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, dest)
        os.sync()
        return True
    except OSError as e:
        log.warning("Could not blank the settings file on %s: %s", device, e)
        return False
    finally:
        mounter.unmount(target)
