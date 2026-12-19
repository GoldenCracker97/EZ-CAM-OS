import json
import shutil
from pathlib import Path

from helpers import FIXTURES

from ezcam import configsvc
from ezcam.config import load_saved
from ezcam.configsource import (
    UsbVolume,
    apply_text,
    find_config_file,
    list_config_volumes,
    sd_card_disks,
    scan_sticks,
    write_back,
)
from ezcam.state import read_json


class FakeMounter:
    """Pretends each device is a folder; mount copies it in, unmount copies back (rw)."""

    def __init__(self, devices: dict, readonly_devices=(), broken=()):
        self.devices = devices
        self.readonly_devices = set(readonly_devices)
        self.broken = set(broken)
        self.mounted: dict[Path, tuple[str, bool]] = {}
        self.log = []

    def mount(self, device, target, readonly):
        self.log.append(("mount", device, readonly))
        if device in self.broken or (not readonly and device in self.readonly_devices):
            return False
        shutil.copytree(self.devices[device], target, dirs_exist_ok=True)
        self.mounted[Path(target)] = (device, readonly)
        return True

    def unmount(self, target):
        device, readonly = self.mounted.pop(Path(target))
        self.log.append(("unmount", device))
        if not readonly:
            shutil.rmtree(self.devices[device])
            shutil.copytree(target, self.devices[device])
        shutil.rmtree(target)


def stick(tmp_path, name, files):
    d = tmp_path / "devs" / name
    d.mkdir(parents=True)
    for fname, text in files.items():
        (d / fname).write_text(text)
    return d


def load(name):
    return json.loads((FIXTURES / name).read_text())


def test_list_config_volumes():
    vols = list_config_volumes(load("lsblk_usb.json"))
    assert vols == [UsbVolume("/dev/sdb1", "STICK", "vfat")]


def test_sd_card_included_but_not_emmc():
    data = {"blockdevices": [
        {"name": "/dev/mmcblk0", "tran": None, "fstype": None, "label": None, "type": "disk",
         "children": [{"name": "/dev/mmcblk0p1", "tran": None, "fstype": "ext4", "label": None, "type": "part"}]},
        {"name": "/dev/mmcblk1", "tran": None, "fstype": None, "label": None, "type": "disk",
         "children": [{"name": "/dev/mmcblk1p1", "tran": None, "fstype": "vfat", "label": "SDCARD", "type": "part"}]},
    ]}
    assert list_config_volumes(data, {"/dev/mmcblk1"}) == [UsbVolume("/dev/mmcblk1p1", "SDCARD", "vfat")]
    assert list_config_volumes(data) == []


def test_sd_card_disks_from_sysfs(tmp_path):
    for name, kind in (("mmcblk0", "MMC"), ("mmcblk1", "SD")):
        d = tmp_path / "block" / name / "device"
        d.mkdir(parents=True)
        (d / "type").write_text(kind + "\n")
    (tmp_path / "block" / "sda").mkdir()
    assert sd_card_disks(tmp_path) == {"/dev/mmcblk1"}
    assert sd_card_disks(tmp_path / "missing") == set()


def test_superfloppy_whole_disk():
    data = {"blockdevices": [{"name": "/dev/sdc", "tran": "usb", "fstype": "exfat", "label": "BIG", "type": "disk"}]}
    assert list_config_volumes(data) == [UsbVolume("/dev/sdc", "BIG", "exfat")]


def test_find_config_uppercase(tmp_path):
    (tmp_path / "EZCAM.CONF").write_text("x")
    assert find_config_file(tmp_path).name == "EZCAM.CONF"


def test_find_config_txt_extension(tmp_path):
    (tmp_path / "ezcam.conf.txt").write_text("x")
    assert find_config_file(tmp_path).name == "ezcam.conf.txt"


def test_find_config_prefers_plain_name(tmp_path):
    (tmp_path / "ezcam.conf.txt").write_text("x")
    (tmp_path / "ezcam.conf").write_text("x")
    assert find_config_file(tmp_path).name == "ezcam.conf"


def test_find_config_root_only(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "ezcam.conf").write_text("x")
    assert find_config_file(tmp_path) is None


def test_scan_reads_first_and_warns_on_multiple(tmp_path):
    a = stick(tmp_path, "a", {"ezcam.conf": "wifi_ssid=A\n"})
    b = stick(tmp_path, "b", {"ezcam.conf": "wifi_ssid=B\n"})
    m = FakeMounter({"/dev/sdb1": a, "/dev/sdc1": b})
    vols = [UsbVolume("/dev/sdb1", "A", "vfat"), UsbVolume("/dev/sdc1", "B", "vfat")]
    found, warnings = scan_sticks(vols, m, tmp_path / "mnt")
    assert found.device == "/dev/sdb1" and "wifi_ssid=A" in found.text and found.label == "A"
    assert warnings and not m.mounted
    assert all(ro for op, dev, *rest in m.log if op == "mount" for ro in rest)


def test_scan_skips_stick_without_config(tmp_path):
    a = stick(tmp_path, "a", {"photo.jpg": "x"})
    m = FakeMounter({"/dev/sdb1": a})
    assert scan_sticks([UsbVolume("/dev/sdb1", "", "vfat")], m, tmp_path / "mnt") == (None, [])


def test_scan_survives_mount_failure(tmp_path):
    m = FakeMounter({}, broken={"/dev/sdb1"})
    assert scan_sticks([UsbVolume("/dev/sdb1", "", "ntfs")], m, tmp_path / "mnt") == (None, [])


def test_scan_unmounts_even_on_read_error(tmp_path):
    a = stick(tmp_path, "a", {})
    (a / "ezcam.conf").mkdir()  # reading a directory raises
    m = FakeMounter({"/dev/sdb1": a})
    found, _ = scan_sticks([UsbVolume("/dev/sdb1", "", "vfat")], m, tmp_path / "mnt")
    assert found is None and not m.mounted


def test_apply_text_saves_and_reports_changes(tmp_path):
    r = apply_text("wifi_ssid=Home\nwifi_password=hunter22\n", tmp_path / "ezcam.conf")
    assert {"wifi_ssid", "wifi_password"} <= r.changed
    assert load_saved(tmp_path / "ezcam.conf").config.wifi_ssid == "Home"


def test_apply_same_values_changes_nothing(tmp_path):
    p = tmp_path / "ezcam.conf"
    apply_text("wifi_ssid=Home\n", p)
    mtime = p.stat().st_mtime_ns
    r = apply_text("# reformatted\nwifi_ssid =   Home\n", p)
    assert r.changed == set() and p.stat().st_mtime_ns == mtime


def test_apply_replaces_not_merges(tmp_path):
    p = tmp_path / "ezcam.conf"
    apply_text("wifi_ssid=Home\nhostname=cam2\n", p)
    r = apply_text("wifi_ssid=Home\n", p)
    assert r.config.hostname == "ezcam" and "hostname" in r.changed


def test_write_back_success(tmp_path):
    a = stick(tmp_path, "a", {"EZCAM.CONF": "wifi_ssid=Old\n"})
    m = FakeMounter({"/dev/sdb1": a})
    assert write_back("/dev/sdb1", "wifi_ssid=New\n", m, tmp_path / "mnt") is True
    assert (a / "EZCAM.CONF").read_text() == "wifi_ssid=New\n" and not m.mounted


def test_write_back_readonly_stick(tmp_path):
    a = stick(tmp_path, "a", {"ezcam.conf": "wifi_ssid=Old\n"})
    m = FakeMounter({"/dev/sdb1": a}, readonly_devices={"/dev/sdb1"})
    assert write_back("/dev/sdb1", "wifi_ssid=New\n", m, tmp_path / "mnt") is False
    assert (a / "ezcam.conf").read_text() == "wifi_ssid=Old\n"


def _patch_svc(monkeypatch, tmp_path, found):
    monkeypatch.setattr(configsvc, "SAVED_CONFIG", tmp_path / "ezcam.conf")
    monkeypatch.setattr(configsvc, "CONFIG_STATE", tmp_path / "config.json")
    monkeypatch.setattr(configsvc, "read_lsblk", lambda: {"blockdevices": []})
    monkeypatch.setattr(configsvc, "sd_card_disks", lambda: set())
    monkeypatch.setattr(configsvc, "data_mounted", lambda: True)
    monkeypatch.setattr(configsvc, "scan_sticks", lambda vols, mounter, root: (found, []))
    actions = []
    monkeypatch.setattr(configsvc, "run_actions", lambda acts, cfg: actions.append(acts))
    return actions


def test_svc_boot_with_stick_runs_everything(monkeypatch, tmp_path):
    from ezcam.configsource import StickConfig

    actions = _patch_svc(monkeypatch, tmp_path, StickConfig("/dev/sdb1", "STICK", "wifi_ssid=Home\n"))
    assert configsvc.main(["boot"]) == 0
    assert actions == [["network", "pipeline", "ssh"]]
    st = read_json(tmp_path / "config.json", {})
    assert st["source"] == "usb" and st["stick_device"] == "/dev/sdb1" and st["stick_label"] == "STICK"


def test_svc_boot_without_anything_is_default(monkeypatch, tmp_path):
    _patch_svc(monkeypatch, tmp_path, None)
    configsvc.main(["boot"])
    st = read_json(tmp_path / "config.json", {})
    assert st["source"] == "default" and any("wifi_ssid" in w for w in st["warnings"])


def test_svc_scan_without_stick_changes_nothing(monkeypatch, tmp_path):
    (tmp_path / "config.json").write_text('{"source": "saved"}')
    actions = _patch_svc(monkeypatch, tmp_path, None)
    configsvc.main(["scan"])
    assert actions == [] and read_json(tmp_path / "config.json", {}) == {"source": "saved"}


def test_svc_scan_same_stick_restarts_nothing(monkeypatch, tmp_path):
    from ezcam.configsource import StickConfig

    apply_text("wifi_ssid=Home\n", tmp_path / "ezcam.conf")
    actions = _patch_svc(monkeypatch, tmp_path, StickConfig("/dev/sdb1", "S", "wifi_ssid=Home\n"))
    configsvc.main(["scan"])
    assert actions == [[]] or actions == []


def test_write_back_never_creates_a_config_on_a_stick_without_one(tmp_path):
    a = stick(tmp_path, "a", {"photo.jpg": "x"})
    m = FakeMounter({"/dev/sdb1": a})
    assert write_back("/dev/sdb1", "wifi_password=secret\n", m, tmp_path / "mnt") is False
    assert sorted(p.name for p in a.iterdir()) == ["photo.jpg"]


def test_apply_text_survives_unwritable_saved_settings(tmp_path):
    blocker = tmp_path / "data"
    blocker.write_text("not a directory")
    r = apply_text("wifi_ssid=Home\n", blocker / "ezcam.conf")
    assert r.config.wifi_ssid == "Home" and r.changed
    assert any("could not be saved" in w for w in r.warnings)


def test_svc_warns_when_data_partition_missing(monkeypatch, tmp_path):
    from ezcam.configsource import StickConfig

    _patch_svc(monkeypatch, tmp_path, StickConfig("/dev/sdb1", "S", "wifi_ssid=Home\n"))
    monkeypatch.setattr(configsvc, "data_mounted", lambda: False)
    configsvc.main(["boot"])
    st = read_json(tmp_path / "config.json", {})
    assert any("data partition" in w for w in st["warnings"])


def test_svc_no_warning_when_data_partition_mounted(monkeypatch, tmp_path):
    from ezcam.configsource import StickConfig

    _patch_svc(monkeypatch, tmp_path, StickConfig("/dev/sdb1", "S", "wifi_ssid=Home\n"))
    monkeypatch.setattr(configsvc, "data_mounted", lambda: True)
    configsvc.main(["boot"])
    assert not any("data partition" in w for w in read_json(tmp_path / "config.json", {})["warnings"])
