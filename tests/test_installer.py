import json
from pathlib import Path

import pytest
from helpers import FIXTURES

from ezcam.installer import (
    Disk,
    InstallError,
    backup_settings,
    choose_target_disk,
    describe_disk,
    install_steps,
    parent_disk,
    partition_path,
    read_version,
    restore_settings,
    sfdisk_script,
)


def load(name):
    return json.loads((FIXTURES / name).read_text())


def test_picks_single_internal_disk():
    d = choose_target_disk(load("lsblk_installer_sata_plus_usb.json"))
    assert d == Disk("/dev/sda", 128035676160, False, "", 1, "blank")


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
    with pytest.raises(InstallError, match="12 GB"):
        choose_target_disk(load("lsblk_installer_small.json"))


def test_detects_old_single_slot_install():
    d = choose_target_disk(load("lsblk_installer_existing.json"))
    assert d.has_ezcam_data and d.layout == "old"


def test_detects_two_slot_install():
    d = choose_target_disk(load("lsblk_installer_ab.json"))
    assert d.has_ezcam_data and d.layout == "ab"


def test_blank_or_foreign_drive_layout():
    assert choose_target_disk(load("lsblk_installer_sata_plus_usb.json")).layout == "blank"


def test_partition_paths():
    assert partition_path("/dev/sda", 1) == "/dev/sda1"
    assert partition_path("/dev/nvme0n1", 3) == "/dev/nvme0n1p3"
    assert partition_path("/dev/mmcblk0", 2) == "/dev/mmcblk0p2"


BLANK = Disk("/dev/sda", 64 << 30, False, "", 0, "blank")
OLD = Disk("/dev/sda", 64 << 30, True, "", 3, "old")
AB = Disk("/dev/sda", 64 << 30, True, "", 4, "ab")
DD_ESP = ["dd", "if=e.raw", "of=/dev/sda1", "bs=4M", "conv=fsync", "status=progress"]
DD_ROOT = ["dd", "if=r.raw", "of=/dev/sda2", "bs=4M", "conv=fsync", "status=progress"]


def test_fresh_steps():
    steps = install_steps(BLANK, "e.raw", "r.raw", "v0.1.3")
    assert steps[0] == ["wipefs", "-a", "/dev/sda"]
    assert ["sfdisk", "/dev/sda", "<sfdisk-script>"] in steps
    assert DD_ESP in steps and DD_ROOT in steps
    assert ["mkfs.ext4", "-F", "-L", "ezcam-data", "/dev/sda4"] in steps       # data is now the fourth partition
    assert not any(s[0].startswith("<") and "settings" in s[0] for s in steps)
    assert steps[-1] == ["sync"]


def test_two_slot_update_keeps_data_and_relabels_slots():
    steps = install_steps(AB, "e.raw", "r.raw", "v0.1.4")
    assert not any(s[0] in ("wipefs", "mkfs.ext4") or s == ["sfdisk", "/dev/sda", "<sfdisk-script>"] for s in steps)
    assert DD_ESP in steps and DD_ROOT in steps
    assert ["sfdisk", "--part-label", "/dev/sda", "2", "ezcam-root-v0.1.4"] in steps
    assert ["sfdisk", "--part-label", "/dev/sda", "3", "ezcam-root-empty"] in steps


def test_old_layout_is_migrated_with_settings_saved_first_and_restored_last():
    steps = install_steps(OLD, "e.raw", "r.raw", "v0.1.3")
    names = [s[0] for s in steps]
    assert steps[0] == ["<backup-settings>", "/dev/sda3"]           # the old data partition
    assert names.index("<backup-settings>") < names.index("wipefs") < names.index("mkfs.ext4")
    assert steps[names.index("<restore-settings>")] == ["<restore-settings>", "/dev/sda4"]
    assert names.index("mkfs.ext4") < names.index("<restore-settings>") < names.index("sync")


def test_backup_and_restore_settings(tmp_path):
    old, new, keep = tmp_path / "old", tmp_path / "new", tmp_path / "keep"
    (old / "ssh").mkdir(parents=True)
    (old / "ezcam.conf").write_text("wifi_ssid = Home\n")
    (old / "ssh" / "ssh_host_ed25519_key").write_text("KEY")
    (old / "update").mkdir()
    (old / "update" / "big.raw.zst").write_text("x" * 1000)        # downloads are not worth keeping
    new.mkdir()
    mounts = {"/dev/sda3": old, "/dev/sda4": new}

    class M:
        def mount(self, device, target, readonly):
            Path(target).parent.mkdir(parents=True, exist_ok=True)
            Path(target).symlink_to(mounts[device], target_is_directory=True)
            return True

        def unmount(self, target):
            Path(target).unlink()

    assert backup_settings("/dev/sda3", keep, M(), tmp_path / "mnt") == ["ezcam.conf", "ssh"]
    restore_settings("/dev/sda4", keep, M(), tmp_path / "mnt")
    assert (new / "ezcam.conf").read_text() == "wifi_ssid = Home\n"
    assert (new / "ssh" / "ssh_host_ed25519_key").read_text() == "KEY"
    assert not (new / "update").exists()


def test_backup_survives_an_unreadable_data_partition(tmp_path):
    class M:
        def mount(self, device, target, readonly):
            return False

        def unmount(self, target):
            pass

    assert backup_settings("/dev/sda3", tmp_path / "keep", M(), tmp_path / "mnt") == []


def test_read_version(tmp_path):
    (tmp_path / "VERSION").write_text("v0.1.3\n")
    assert read_version(tmp_path) == "v0.1.3"
    (tmp_path / "VERSION").write_text("bad version!\n")
    with pytest.raises(InstallError):
        read_version(tmp_path)
    with pytest.raises(InstallError):
        read_version(tmp_path / "missing")


def test_sfdisk_script_has_two_system_slots():
    s = sfdisk_script("v0.1.3")
    assert "label: gpt" in s and "size=512MiB" in s and s.count("size=4GiB") == 2
    lines = [l for l in s.splitlines() if "name=" in l]
    assert [l.split('name="')[1].rstrip('"') for l in lines] == ["ezcam-esp", "ezcam-root-v0.1.3", "ezcam-root-empty", "ezcam-data"]
    assert s.count("4F68BCE3-E8CD-4DB1-96E7-FBCAF984B709") == 2 and "C12A7328-F81F-11D2-BA4B-00A0C93EC93B" in s


def test_compressed_images_are_streamed():
    steps = install_steps(BLANK, "/m/esp.raw.zst", "/m/root.raw.zst", "v0.1.3")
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


def test_installer_leaves_a_hotspot_password_on_every_layout():
    for disk in (BLANK, AB, OLD):
        steps = install_steps(disk, "e.raw", "r.raw", "v0.2.6")
        names = [s[0] for s in steps]
        assert ["<hotspot-password>", "/dev/sda4"] in steps
        assert names.index("<hotspot-password>") == len(steps) - 2      # after the data partition is ready, before sync


def test_installer_shows_the_hotspot_password(tmp_path):
    from ezcam.installer import ensure_box_hotspot_password
    class M:
        def mount(self, dev, d, ro): Path(d).mkdir(parents=True, exist_ok=True); return True
        def unmount(self, d): pass
    assert ensure_box_hotspot_password("/dev/sda4", M(), tmp_path / "mnt") == "ezcamsetup"   # fresh: no settings
    (tmp_path / "mnt" / "ezcam.conf").write_text("wifi_ssid = Home\n")
    assert ensure_box_hotspot_password("/dev/sda4", M(), tmp_path / "mnt") == "ezcamsetup"
    (tmp_path / "mnt" / "hotspot-password").write_text("Kd7xQm2Pvn\n")          # a box that was set up before
    assert ensure_box_hotspot_password("/dev/sda4", M(), tmp_path / "mnt") == "Kd7xQm2Pvn"
    (tmp_path / "mnt" / "ezcam.conf").write_text("setup_hotspot_password = ezcamsetup\n")
    assert ensure_box_hotspot_password("/dev/sda4", M(), tmp_path / "mnt") == "ezcamsetup"   # the box's real one


# ---------- v0.3.0 bug hunt ----------

def test_reinstalling_repairs_the_data_partition():
    # The page says "Reinstalling may fix this" when it can't be opened; with two slots it was left as it was.
    steps = install_steps(AB, "e.raw", "r.raw", "v0.3.0")
    names = [s[0] for s in steps]
    assert ["<check-data>", "/dev/sda4"] in steps
    assert names.index("<check-data>") < names.index("<hotspot-password>")
    for disk in (BLANK, OLD):
        assert "<check-data>" not in [s[0] for s in install_steps(disk, "e.raw", "r.raw", "v0.3.0")]


class DataMounter:
    def __init__(self, opens):
        self.opens = opens

    def mount(self, device, target, readonly):
        return self.opens.pop(0)

    def unmount(self, target):
        pass


def _data_check(opens):
    import subprocess
    from ezcam.installer import check_data
    ran = []

    def run(args, **kw):
        ran.append(args)
        return subprocess.CompletedProcess(args, 1 if args[0] == "e2fsck" else 0)      # 1: errors were corrected
    return check_data("/dev/sda4", DataMounter(opens), run), ran


def test_a_healthy_or_repairable_data_partition_is_kept():
    made_new, ran = _data_check([True])
    assert made_new is False and ran == [["e2fsck", "-f", "-y", "/dev/sda4"]]


def test_a_data_partition_beyond_repair_is_made_new():
    made_new, ran = _data_check([False])
    assert made_new is True and ran[-1] == ["mkfs.ext4", "-F", "-L", "ezcam-data", "/dev/sda4"]
