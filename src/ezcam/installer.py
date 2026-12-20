"""Installer: writes EZ-RTSP-OS onto the Beelink's internal drive.

Runs by itself on the installer's screen (tty1). It asks no questions and
copies no settings. If it can't tell which drive to use, it stops and says so.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from .configsource import emmc_disks, sd_card_disks

MIN_DISK = 8 * 1024**3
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
        (emmc if is_emmc else candidates).append(Disk(name, int(d.get("size") or 0), has_data,
                                                      (d.get("model") or "").strip(), len(children)))
    candidates = candidates or emmc  # built-in eMMC is used only when it is the only drive
    if not candidates:
        raise InstallError("No internal drive found. Check that a drive is installed in the Beelink.")
    if len(candidates) > 1:
        names = ", ".join(c.path for c in candidates)
        raise InstallError(f"More than one internal drive found ({names}). Remove the extra drive and try again.")
    disk = candidates[0]
    if disk.size < MIN_DISK:
        raise InstallError(f"The internal drive {disk.path} is too small; it needs at least 8 GB.")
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
    return ("NOTE: this computer started the installer in legacy BIOS mode. EZ-RTSP-OS only starts\n"
            "in UEFI mode: after installing, enable UEFI boot in the BIOS settings (F2 or Del).")


def sfdisk_script() -> str:
    return (
        "label: gpt\n"
        'size=512MiB, type=C12A7328-F81F-11D2-BA4B-00A0C93EC93B, name="ezcam-esp"\n'
        'size=4GiB, type=4F68BCE3-E8CD-4DB1-96E7-FBCAF984B709, name="ezcam-root"\n'
        'type=0FC63DAF-8483-4772-8E79-3D69D8477DE4, name="ezcam-data"\n'
    )


def partition_path(disk: str, n: int) -> str:
    return f"{disk}p{n}" if disk[-1].isdigit() else f"{disk}{n}"


def install_steps(disk: Disk, esp_img: str, root_img: str) -> list[list[str]]:
    p = lambda n: partition_path(disk.path, n)  # noqa: E731

    def dd(src: str, dst: str) -> list[str]:
        if src.endswith(".zst"):
            return ["bash", "-c", f"set -o pipefail; zstd -dc '{src}' | dd of={dst} bs=4M conv=fsync status=progress"]
        return ["dd", f"if={src}", f"of={dst}", "bs=4M", "conv=fsync", "status=progress"]

    steps: list[list[str]] = []
    if not disk.has_ezcam_data:
        steps += [["wipefs", "-a", disk.path], ["sfdisk", disk.path, SFDISK_SENTINEL], ["udevadm", "settle"]]
    steps += [dd(esp_img, p(1)), dd(root_img, p(2))]
    if not disk.has_ezcam_data:
        steps.append(["mkfs.ext4", "-F", "-L", "ezcam-data", p(3)])
    steps.append(["sync"])
    return steps


def _find_images() -> tuple[str, str]:
    for d in IMAGE_DIRS:
        for suffix in (".raw.zst", ".raw"):
            esp, root = d / f"esp{suffix}", d / f"root{suffix}"
            if esp.exists() and root.exists():
                return str(esp), str(root)
    raise InstallError("The installer files are missing from this USB stick. Re-flash the stick and try again.")


def _run_step(step: list[str]) -> None:
    print("  $ " + " ".join(step), flush=True)
    if step[0] == "sfdisk":
        result = subprocess.run(step[:2], input=sfdisk_script(), text=True)
    else:
        result = subprocess.run(step)
    if result.returncode != 0:
        raise InstallError(f"Step failed: {' '.join(step)}")


def main() -> int:
    print("\n=== EZ-RTSP-OS installer ===\n", flush=True)
    try:
        lsblk = json.loads(subprocess.run(
            ["lsblk", "-J", "-b", "-p", "-o", "NAME,TYPE,TRAN,RM,HOTPLUG,SIZE,PARTLABEL,MODEL"],
            capture_output=True, text=True, check=True).stdout)
        medium = subprocess.run(["findmnt", "-no", "SOURCE", "/run/live/medium"],
                                capture_output=True, text=True).stdout.strip()
        boot_disk = parent_disk(lsblk, medium) if medium else None
        disk = choose_target_disk(lsblk, sd_card_disks(), {boot_disk} if boot_disk else set(), emmc_disks())
        esp, root = _find_images()
        notice = boot_mode_notice(Path("/sys/firmware/efi").exists())
        if notice:
            print(notice + "\n", flush=True)
        if disk.has_ezcam_data:
            print(f"Updating EZ-RTSP-OS on {describe_disk(disk)}. Saved settings are kept.\n", flush=True)
        else:
            print(f"Installing onto {describe_disk(disk)}.", flush=True)
            print("EVERYTHING ON THIS DRIVE WILL BE ERASED.", flush=True)
            print("If this is the wrong computer, switch it off now.\n", flush=True)
            for left in range(WIPE_COUNTDOWN_S, 0, -1):
                print(f"\r  Starting in {left:2d} s ", end="", flush=True)
                time.sleep(1)
            print("\n", flush=True)
        for step in install_steps(disk, esp, root):
            _run_step(step)
    except (InstallError, subprocess.CalledProcessError, ValueError) as e:
        print(f"\nInstall stopped: {e}", flush=True)
        print("Nothing more will happen; you can switch the box off.", flush=True)
        while True:
            time.sleep(3600)
    print("\nDone. Remove the USB stick, then power the box back on.", flush=True)
    if notice:
        print("\n" + notice, flush=True)
    print("Switching off in 10 seconds...", flush=True)
    time.sleep(10)
    subprocess.run(["systemctl", "poweroff"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
