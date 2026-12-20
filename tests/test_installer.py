import json

import pytest
from helpers import FIXTURES

from ezcam.installer import (
    Disk,
    InstallError,
    choose_target_disk,
    describe_disk,
    install_steps,
    parent_disk,
    partition_path,
    sfdisk_script,
)


def load(name):
    return json.loads((FIXTURES / name).read_text())


def test_picks_single_internal_disk():
    d = choose_target_disk(load("lsblk_installer_sata_plus_usb.json"))
    assert d == Disk("/dev/sda", 128035676160, False, "", 1)


def test_string_flags_from_older_lsblk():
    assert choose_target_disk(load("lsblk_installer_nvme_plus_usb.json")).path == "/dev/nvme0n1"


def test_refuses_multiple_internal():
    with pytest.raises(InstallError, match="/dev/sda"):
        choose_target_disk(load("lsblk_installer_two_disks.json"))


def test_refuses_none():
    with pytest.raises(InstallError):
        choose_target_disk(load("lsblk_installer_usb_only.json"))


def test_ignores_emmc_boot_partitions():
    assert choose_target_disk(load("lsblk_installer_emmc.json")).path == "/dev/mmcblk0"


def test_ignores_sd_card():
    d = choose_target_disk(load("lsblk_installer_sd_card.json"), sd_disks={"/dev/mmcblk0"})
    assert d.path == "/dev/sda"


def test_refuses_small_disk():
    with pytest.raises(InstallError, match="8 GB"):
        choose_target_disk(load("lsblk_installer_small.json"))


def test_detects_existing_install():
    assert choose_target_disk(load("lsblk_installer_existing.json")).has_ezcam_data


def test_partition_paths():
    assert partition_path("/dev/sda", 1) == "/dev/sda1"
    assert partition_path("/dev/nvme0n1", 3) == "/dev/nvme0n1p3"
    assert partition_path("/dev/mmcblk0", 2) == "/dev/mmcblk0p2"


def test_fresh_steps():
    steps = install_steps(Disk("/dev/sda", 64 << 30, False), "e.raw", "r.raw")
    assert steps[0] == ["wipefs", "-a", "/dev/sda"]
    assert ["sfdisk", "/dev/sda", "<sfdisk-script>"] in steps
    assert ["dd", "if=e.raw", "of=/dev/sda1", "bs=4M", "conv=fsync", "status=progress"] in steps
    assert ["dd", "if=r.raw", "of=/dev/sda2", "bs=4M", "conv=fsync", "status=progress"] in steps
    assert ["mkfs.ext4", "-F", "-L", "ezcam-data", "/dev/sda3"] in steps
    assert steps[-1] == ["sync"]


def test_update_keeps_data():
    steps = install_steps(Disk("/dev/sda", 64 << 30, True), "e.raw", "r.raw")
    assert not any(s[0] in ("wipefs", "sfdisk", "mkfs.ext4") for s in steps)
    assert ["dd", "if=r.raw", "of=/dev/sda2", "bs=4M", "conv=fsync", "status=progress"] in steps


def test_sfdisk_script():
    s = sfdisk_script()
    assert "label: gpt" in s and 'name="ezcam-data"' in s and "size=4GiB" in s and "size=512MiB" in s
    assert "C12A7328-F81F-11D2-BA4B-00A0C93EC93B" in s and "4F68BCE3-E8CD-4DB1-96E7-FBCAF984B709" in s


def test_compressed_images_are_streamed():
    steps = install_steps(Disk("/dev/sda", 64 << 30, False), "/m/esp.raw.zst", "/m/root.raw.zst")
    assert ["bash", "-c", "set -o pipefail; zstd -dc '/m/esp.raw.zst' | dd of=/dev/sda1 bs=4M conv=fsync status=progress"] in steps
    assert ["bash", "-c", "set -o pipefail; zstd -dc '/m/root.raw.zst' | dd of=/dev/sda2 bs=4M conv=fsync status=progress"] in steps


def test_disk_model_reported():
    data = load("lsblk_installer_sata_plus_usb.json")
    data["blockdevices"][0]["model"] = "Patriot Burst"
    d = choose_target_disk(data)
    assert d.model == "Patriot Burst" and d.partitions == 1
    assert describe_disk(d) == "/dev/sda (Patriot Burst, 128 GB, 1 existing partition)"


def test_boot_medium_disk_is_never_chosen():
    data = load("lsblk_installer_two_disks.json")
    assert choose_target_disk(data, exclude={"/dev/nvme0n1"}).path == "/dev/sda"


def test_parent_disk():
    data = load("lsblk_installer_existing.json")
    assert parent_disk(data, "/dev/sda2") == "/dev/sda"
    assert parent_disk(data, "/dev/sda") == "/dev/sda"
    assert parent_disk(data, "/dev/nope1") is None


def _emmc_hotplug():
    data = load("lsblk_installer_emmc.json")
    data["blockdevices"][0]["hotplug"] = True   # what lsblk really reports for anything on the mmc bus
    return data


def test_internal_emmc_is_accepted_despite_hotplug_flag():
    assert choose_target_disk(_emmc_hotplug(), emmc_disks={"/dev/mmcblk0"}).path == "/dev/mmcblk0"


def test_unidentified_hotplug_mmc_is_not_a_target():
    with pytest.raises(InstallError):
        choose_target_disk(_emmc_hotplug())


def test_other_internal_drive_preferred_over_emmc():
    data = load("lsblk_installer_sd_card.json")   # sda (sata) + mmcblk0
    data["blockdevices"][1]["hotplug"] = True
    assert choose_target_disk(data, emmc_disks={"/dev/mmcblk0"}).path == "/dev/sda"


def test_emmc_disks_from_sysfs(tmp_path):
    from ezcam.configsource import emmc_disks

    for name, kind in (("mmcblk0", "MMC"), ("mmcblk1", "SD")):
        d = tmp_path / "block" / name / "device"
        d.mkdir(parents=True)
        (d / "type").write_text(kind + "\n")
    assert emmc_disks(tmp_path) == {"/dev/mmcblk0"}


def test_legacy_boot_notice():
    from ezcam.installer import boot_mode_notice

    assert boot_mode_notice(True) is None
    assert "UEFI" in boot_mode_notice(False)
