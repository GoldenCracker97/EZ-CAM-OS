"""Installer: writes EZ-CAM-OS onto the Beelink's internal drive.

Runs by itself on the installer's screen (tty1). It asks no questions and
copies no settings. If it can't tell which drive to use, it stops and says so.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .configsource import SystemMounter, emmc_disks, sd_card_disks
from .update import ROOT_LABEL_PREFIX, valid_version

MIN_DISK = 12 * 1024**3
KEPT_SETTINGS = ("ezcam.conf", "ssh", "tls", "hotspot-password")     # what survives a move to the two-slot layout
BACKUP_DIR = Path("/run/ezcam-installer/settings")
MOUNT_DIR = Path("/run/ezcam-installer/mnt")
BACKUP_STEP, RESTORE_STEP = "<backup-settings>", "<restore-settings>"
HOTSPOT_PASSWORD_SHOWN = ""
HOTSPOT_STEP = "<hotspot-password>"            # read the setup-hotspot password, to show it at the end
CHECK_DATA_STEP = "<check-data>"               # repair the data partition, or make it new
WIPE_COUNTDOWN_S = 15
IMAGE_DIRS = [Path("/run/live/medium/ezcam"), Path("/usr/share/ezcam/system")]
SFDISK_SENTINEL = "<sfdisk-script>"
_SKIP_NAMES = re.compile(r"^/dev/(loop|zram|sr|ram|mmcblk\d+boot\d|mmcblk\d+rpmb)")


class InstallError(Exception):
    pass


@dataclass(frozen=True)
class Disk:
    path: str
    size: int
    has_ezcam_data: bool
    model: str = ""
    partitions: int = 0
    layout: str = "blank"      # blank, old (one system slot) or ab (two system slots)


def _flag(value) -> bool:
    return value in (True, 1, "1", "true")


def choose_target_disk(lsblk: dict, sd_disks: set[str] = frozenset(),
                       exclude: set[str] = frozenset(), emmc_disks: set[str] = frozenset()) -> Disk:
    candidates, emmc = [], []
    for d in lsblk.get("blockdevices") or []:
        name = d.get("name", "")
        if d.get("type") != "disk" or _SKIP_NAMES.match(name) or name in sd_disks or name in exclude:
            continue
        # lsblk flags everything on the mmc bus as hotplug, soldered eMMC included.
        is_emmc = name in emmc_disks
        if d.get("tran") == "usb" or (not is_emmc and (_flag(d.get("rm")) or _flag(d.get("hotplug")))):
            continue
        children = d.get("children") or []
        has_data = any(c.get("partlabel") == "ezcam-data" for c in children)
        roots = sum(1 for c in children if (c.get("partlabel") or "").startswith("ezcam-root"))
        layout = "blank" if not has_data else ("ab" if roots == 2 else "old")
        (emmc if is_emmc else candidates).append(Disk(name, int(d.get("size") or 0), has_data,
                                                      (d.get("model") or "").strip(), len(children), layout))
    candidates = candidates or emmc  # built-in eMMC is used only when it is the only drive
    if not candidates:
        raise InstallError("No internal drive found. Check that a drive is installed in the Beelink.")
    if len(candidates) > 1:
        names = ", ".join(c.path for c in candidates)
        raise InstallError(f"More than one internal drive found ({names}). Remove the extra drive and try again.")
    disk = candidates[0]
    if disk.size < MIN_DISK:
        raise InstallError(f"The internal drive {disk.path} is too small; it needs at least 12 GB.")
    return disk


def parent_disk(lsblk: dict, device: str) -> str | None:
    """The whole disk that holds `device` (a partition or a disk)."""
    for d in lsblk.get("blockdevices") or []:
        if d.get("name") == device or any(c.get("name") == device for c in d.get("children") or []):
            return d.get("name")
    return None


def describe_disk(disk: Disk) -> str:
    parts = [disk.model] if disk.model else []
    parts.append(f"{round(disk.size / 1e9)} GB")
    if disk.partitions:
        parts.append(f"{disk.partitions} existing partition{'s' if disk.partitions != 1 else ''}")
    else:
        parts.append("empty")
    return f"{disk.path} ({', '.join(parts)})"


def boot_mode_notice(efi: bool) -> str | None:
    if efi:
        return None
    return ("NOTE: this computer started the installer in legacy BIOS mode. EZ-CAM-OS only starts\n"
            "in UEFI mode: after installing, enable UEFI boot in the BIOS settings (F2 or Del).")


def sfdisk_script(version: str) -> str:
    """Two system slots: updates are written to the one that is not running."""
    root = "type=4F68BCE3-E8CD-4DB1-96E7-FBCAF984B709"
    return (
        "label: gpt\n"
        'size=512MiB, type=C12A7328-F81F-11D2-BA4B-00A0C93EC93B, name="ezcam-esp"\n'
        f'size=4GiB, {root}, name="{ROOT_LABEL_PREFIX}{version}"\n'
        f'size=4GiB, {root}, name="{ROOT_LABEL_PREFIX}empty"\n'
        'type=0FC63DAF-8483-4772-8E79-3D69D8477DE4, name="ezcam-data"\n'
    )


def partition_path(disk: str, n: int) -> str:
    return f"{disk}p{n}" if disk[-1].isdigit() else f"{disk}{n}"


def install_steps(disk: Disk, esp_img: str, root_img: str, version: str) -> list[list[str]]:
    p = lambda n: partition_path(disk.path, n)  # noqa: E731

    def dd(src: str, dst: str) -> list[str]:
        if src.endswith(".zst"):
            return ["bash", "-c", f"set -o pipefail; zstd -dc '{src}' | dd of={dst} bs=4M conv=fsync status=progress"]
        return ["dd", f"if={src}", f"of={dst}", "bs=4M", "conv=fsync", "status=progress"]

    write = [dd(esp_img, p(1)), dd(root_img, p(2))]
    if disk.layout == "ab":
        # Same layout: rewrite the boot partition and the first slot, keep the data partition (repaired,
        # if it needs it: this is also how a box whose data partition won't open is mended).
        return write + [["sfdisk", "--part-label", disk.path, "2", ROOT_LABEL_PREFIX + version],
                        ["sfdisk", "--part-label", disk.path, "3", ROOT_LABEL_PREFIX + "empty"],
                        [CHECK_DATA_STEP, p(4)],
                        [HOTSPOT_STEP, p(4)],
                        ["sync"]]
    steps: list[list[str]] = []
    if disk.layout == "old":
        steps.append([BACKUP_STEP, p(3)])          # the old layout has data as the third partition
    steps += [["wipefs", "-a", disk.path], ["sfdisk", disk.path, SFDISK_SENTINEL], ["udevadm", "settle"]]
    steps += write
    steps.append(["mkfs.ext4", "-F", "-L", "ezcam-data", p(4)])
    if disk.layout == "old":
        steps.append([RESTORE_STEP, p(4)])
    steps.append([HOTSPOT_STEP, p(4)])
    steps.append(["sync"])
    return steps


def check_data(device: str, mounter, run=subprocess.run, mount_dir: Path = MOUNT_DIR) -> bool:
    """Repair the data partition; make it new only when it still can't be opened. True if made new."""
    run(["e2fsck", "-f", "-y", device])
    if mounter.mount(device, mount_dir, True):
        mounter.unmount(mount_dir)
        return False
    if run(["mkfs.ext4", "-F", "-L", "ezcam-data", device]).returncode != 0:
        raise InstallError("The data partition is damaged and could not be made new. The drive may be failing.")
    return True


def ensure_box_hotspot_password(device: str, mounter, mount_dir: Path = MOUNT_DIR) -> str:
    """The setup-hotspot password the installed box starts with, for the installer's last screen.
    Only information: "" when it can't be read, and nothing is written."""
    from .config import load_saved
    from .network import hotspot_password
    if not mounter.mount(device, mount_dir, True):
        return ""
    try:
        conf = Path(mount_dir) / "ezcam.conf"
        cfg = load_saved(conf).config if conf.exists() else Config()
        return hotspot_password(cfg, Path(mount_dir) / "hotspot-password")
    finally:
        mounter.unmount(mount_dir)


def backup_settings(device: str, backup_dir: Path, mounter, mount_dir: Path = MOUNT_DIR) -> list[str]:
    """Copy the saved settings off the old data partition (into memory). Returns what was kept."""
    kept = []
    if not mounter.mount(device, mount_dir, True):
        return kept
    try:
        Path(backup_dir).mkdir(parents=True, exist_ok=True)
        for name in KEPT_SETTINGS:
            src = Path(mount_dir) / name
            try:
                if src.is_dir():
                    shutil.copytree(src, Path(backup_dir) / name, dirs_exist_ok=True)
                elif src.is_file():
                    shutil.copy2(src, Path(backup_dir) / name)
                else:
                    continue
                kept.append(name)
            except OSError:
                continue
    finally:
        mounter.unmount(mount_dir)
    return kept


def restore_settings(device: str, backup_dir: Path, mounter, mount_dir: Path = MOUNT_DIR) -> None:
    if not Path(backup_dir).is_dir():
        return
    if not mounter.mount(device, mount_dir, False):
        raise InstallError("The saved settings could not be put back on the new data partition.")
    try:
        for src in Path(backup_dir).iterdir():
            if src.is_dir():
                shutil.copytree(src, Path(mount_dir) / src.name, dirs_exist_ok=True)
            else:
                shutil.copy2(src, Path(mount_dir) / src.name)
    finally:
        mounter.unmount(mount_dir)


def read_version(image_dir: Path) -> str:
    try:
        version = (Path(image_dir) / "VERSION").read_text().strip()
    except OSError:
        raise InstallError("The installer files are incomplete. Re-flash the stick and try again.") from None
    if not valid_version(version):
        raise InstallError("The installer files have a version name this box can't use.")
    return version


def _find_images() -> tuple[str, str, Path]:
    for d in IMAGE_DIRS:
        for suffix in (".raw.zst", ".raw"):
            esp, root = d / f"esp{suffix}", d / f"root{suffix}"
            if esp.exists() and root.exists():
                return str(esp), str(root), d
    raise InstallError("The installer files are missing from this USB stick. Re-flash the stick and try again.")


def _run_step(step: list[str], version: str) -> None:
    print("  $ " + " ".join(step), flush=True)
    if step[0] == BACKUP_STEP:
        kept = backup_settings(step[1], BACKUP_DIR, SystemMounter())
        print("    kept: " + (", ".join(kept) or "nothing found"), flush=True)
        return
    if step[0] == RESTORE_STEP:
        restore_settings(step[1], BACKUP_DIR, SystemMounter())
        return
    if step[0] == CHECK_DATA_STEP:
        if check_data(step[1], SystemMounter()):
            print("    The data partition was damaged beyond repair, so it was made new: the saved settings and\n"
                  "    recordings are gone. Set the box up again with a settings stick or the setup hotspot.", flush=True)
        return
    if step[0] == HOTSPOT_STEP:
        global HOTSPOT_PASSWORD_SHOWN
        HOTSPOT_PASSWORD_SHOWN = ensure_box_hotspot_password(step[1], SystemMounter())
        return
    if step[0] == "sfdisk" and step[-1] == SFDISK_SENTINEL:
        result = subprocess.run(step[:2], input=sfdisk_script(version), text=True)
    else:
        result = subprocess.run(step)
    if result.returncode != 0:
        raise InstallError(f"Step failed: {' '.join(step)}")


def main() -> int:
    print("\n=== EZ-CAM-OS installer ===\n", flush=True)
    try:
        lsblk = json.loads(subprocess.run(
            ["lsblk", "-J", "-b", "-p", "-o", "NAME,TYPE,TRAN,RM,HOTPLUG,SIZE,PARTLABEL,MODEL"],
            capture_output=True, text=True, errors="replace", check=True).stdout)
        medium = subprocess.run(["findmnt", "-no", "SOURCE", "/run/live/medium"],
                                capture_output=True, text=True, errors="replace").stdout.strip()
        boot_disk = parent_disk(lsblk, medium) if medium else None
        disk = choose_target_disk(lsblk, sd_card_disks(), {boot_disk} if boot_disk else set(), emmc_disks())
        esp, root, image_dir = _find_images()
        version = read_version(image_dir)
        notice = boot_mode_notice(Path("/sys/firmware/efi").exists())
        if notice:
            print(notice + "\n", flush=True)
        if disk.layout == "ab":
            print(f"Updating EZ-CAM-OS on {describe_disk(disk)} to {version}. Saved settings are kept.\n", flush=True)
        elif disk.layout == "old":
            print(f"Updating EZ-CAM-OS on {describe_disk(disk)} to {version}.", flush=True)
            print("The drive is rearranged so the box can update itself later. Saved settings are kept.\n", flush=True)
        else:
            print(f"Installing onto {describe_disk(disk)}.", flush=True)
            print("EVERYTHING ON THIS DRIVE WILL BE ERASED.", flush=True)
            print("If this is the wrong computer, switch it off now.\n", flush=True)
            for left in range(WIPE_COUNTDOWN_S, 0, -1):
                print(f"\r  Starting in {left:2d} s ", end="", flush=True)
                time.sleep(1)
            print("\n", flush=True)
        for step in install_steps(disk, esp, root, version):
            _run_step(step, version)
    except (InstallError, subprocess.CalledProcessError, ValueError, OSError) as e:
        print(f"\nInstall stopped: {e}", flush=True)
        print("Nothing more will happen; you can switch the box off.", flush=True)
        while True:
            time.sleep(3600)
    print("\nDone. Remove the USB stick, then power the box back on.", flush=True)
    if HOTSPOT_PASSWORD_SHOWN:
        print(f"\nSetup WiFi password: {HOTSPOT_PASSWORD_SHOWN}", flush=True)
        print("For the box's EZCam-Setup hotspot, if it can't join your WiFi. Once the box is set up it makes "
              "its own: see the settings stick, or Settings, Passwords on the status page.", flush=True)
    if notice:
        print("\n" + notice, flush=True)
    print("Switching off in 10 seconds...", flush=True)
    time.sleep(10)
    subprocess.run(["systemctl", "poweroff"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
