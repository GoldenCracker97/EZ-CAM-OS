#!/usr/bin/env python3
"""Runs inside the test VM, as root: settings sticks in every format people have (FAT, exFAT, NTFS) are
read, and blanked afterwards, by the box's own programs."""
import subprocess
import sys
from pathlib import Path

from ezcam.configsource import SystemMounter, UsbVolume, blank_stick, is_blank, scan_sticks

WORK = Path("/run/stick-test")
FORMATS = {"vfat": ["mkfs.vfat", "-n", "STICK"], "exfat": ["mkfs.exfat", "-L", "STICK"], "ntfs": ["mkntfs", "-q", "-F", "-Q", "-L", "STICK"]}
failed = False


def sh(*cmd):
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    return r.returncode, (r.stdout + r.stderr).strip()


for kind, make in FORMATS.items():
    WORK.mkdir(exist_ok=True)
    image = WORK / kind
    with open(image, "wb") as f:
        f.truncate(64 << 20)
    device = sh("losetup", "--find", "--show", str(image))[1]
    try:
        made = sh(*make, device)
        mounter = SystemMounter()
        ok = mounter.mount(device, WORK / "mnt", False)
        if ok:
            (WORK / "mnt" / "EZCAM.CONF.txt").write_bytes("wifi_ssid = Grüße 漢字\r\nwifi_password = 12345678\r\n".encode("utf-8-sig"))
            mounter.unmount(WORK / "mnt")
        found, _ = scan_sticks([UsbVolume(device, "STICK", kind)], mounter, WORK / "usb")
        read = found is not None and "Grüße 漢字" in found.text
        blanked = blank_stick(device, SystemMounter(), WORK / "usb", hotspot_password="Kd7xQm2Pvn")
        after, _ = scan_sticks([UsbVolume(device, "STICK", kind)], mounter, WORK / "usb")
        good = ok and read and blanked and after is not None and is_blank(after.text) and "Kd7xQm2Pvn" in after.text
        print(f"{'ok  ' if good else 'FAIL'} a {kind} stick: read {read}, blanked {blanked}" + ("" if good else f"; made {made}, mounted {ok} {mounter.error}, left: {after}"))
        failed |= not good
    finally:
        sh("losetup", "-d", device)
        image.unlink()
sys.exit(failed)
