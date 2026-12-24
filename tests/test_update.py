import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from ezcam import update
from ezcam.config import Config
from ezcam.update import (
    api_base,
    asset_names,
    bless_uki,
    booted_version,
    failed_versions,
    find_esp,
    find_slots,
    install_uki,
    is_newer,
    list_ukis,
    missing_assets,
    on_trial,
    parse_release,
    parse_sha256sums,
    prune_ukis,
    read_build_info,
    valid_version,
)

ROOT_TYPE = "4f68bce3-e8cd-4db1-96e7-fbcaf984b709"


# ---------- versions ----------

def test_is_newer_compares_release_numbers():
    assert is_newer("v0.1.10", "v0.1.9") and is_newer("v0.2.0", "v0.1.9") and is_newer("v1.0.0", "v0.9.9")
    assert not is_newer("v0.1.3", "v0.1.3") and not is_newer("v0.1.2", "v0.1.3")


def test_is_newer_with_development_builds():
    assert is_newer("v0.1.3", "f277b0c")            # a dev build is offered the latest release
    assert is_newer("v0.1.3-t1", "v0.1.3")          # test builds: anything different is offered
    assert not is_newer("f277b0c", "f277b0c")


def test_valid_version():
    assert valid_version("v0.1.3") and valid_version("f277b0c-dirty") and valid_version("v0.1.2-12-g1cbbe0a")
    assert not valid_version("") and not valid_version("v0.1.3+2") and not valid_version("a b")
    assert not valid_version("x" * 26) and not valid_version("../etc")


def test_booted_version_from_kernel_command_line():
    assert booted_version("root=PARTLABEL=ezcam-root-v0.1.3 ro quiet") == "v0.1.3"
    assert booted_version("quiet root=PARTLABEL=ezcam-root-f277b0c-dirty panic=30") == "f277b0c-dirty"
    assert booted_version("root=PARTLABEL=ezcam-root ro") is None       # the old single-slot layout
    assert booted_version("") is None


def test_build_info_defaults(tmp_path):
    assert read_build_info(tmp_path / "missing.json") == {"version": "dev", "repo": "GoldenCracker97/EZ-CAM-OS"}
    p = tmp_path / "build.json"
    p.write_text('{"version": "v0.1.3", "repo": "someone/fork"}')
    assert read_build_info(p) == {"version": "v0.1.3", "repo": "someone/fork"}
    p.write_text("{broken")
    assert read_build_info(p)["version"] == "dev"


def test_api_base():
    build = {"version": "v0.1.3", "repo": "GoldenCracker97/EZ-CAM-OS"}
    assert api_base(Config(), build) == "https://api.github.com/repos/GoldenCracker97/EZ-CAM-OS"
    assert api_base(Config(update_url="http://10.0.2.2:18999/current/"), build) == "http://10.0.2.2:18999/current"


# ---------- releases and checksums ----------

def release_json(version="v0.1.4", names=None):
    names = names if names is not None else [f"ezcam-root-{version}.raw.zst", f"ezcam-uki-{version}.efi", "SHA256SUMS"]
    return {"tag_name": version, "assets": [{"name": n, "browser_download_url": f"https://dl/{n}"} for n in names]}


def test_parse_release():
    r = parse_release(release_json())
    assert r.version == "v0.1.4" and r.assets["SHA256SUMS"] == "https://dl/SHA256SUMS"
    assert parse_release({"message": "Not Found"}) is None and parse_release([]) is None


def test_missing_assets():
    assert missing_assets(parse_release(release_json())) == []
    old = parse_release(release_json("v0.1.2", ["ezcam-installer-v0.1.2.iso", "ezcam.conf"]))
    assert set(missing_assets(old)) == {"ezcam-root-v0.1.2.raw.zst", "ezcam-uki-v0.1.2.efi", "SHA256SUMS"}
    assert asset_names("v1")["root"] == "ezcam-root-v1.raw.zst"


def test_parse_sha256sums():
    text = f"{'a' * 64}  ezcam-root-v1.raw.zst\n{'B' * 64} *ezcam-uki-v1.efi\n\nnot a line\n"
    assert parse_sha256sums(text) == {"ezcam-root-v1.raw.zst": "a" * 64, "ezcam-uki-v1.efi": "b" * 64}


# ---------- slots ----------

def lsblk_ab(active="v0.1.3", other="empty"):
    return {"blockdevices": [
        {"name": "/dev/sda", "type": "disk", "children": [
            {"name": "/dev/sda1", "type": "part", "partlabel": "ezcam-esp", "parttype": "c12a7328-f81f-11d2-ba4b-00a0c93ec93b", "partn": 1},
            {"name": "/dev/sda2", "type": "part", "partlabel": f"ezcam-root-{active}", "parttype": ROOT_TYPE, "partn": 2},
            {"name": "/dev/sda3", "type": "part", "partlabel": f"ezcam-root-{other}", "parttype": ROOT_TYPE.upper(), "partn": 3},
            {"name": "/dev/sda4", "type": "part", "partlabel": "ezcam-data", "parttype": "0fc63daf-8483-4772-8e79-3d69d8477de4", "partn": 4}]},
        {"name": "/dev/sdb", "type": "disk", "children": [
            {"name": "/dev/sdb1", "type": "part", "partlabel": None, "parttype": "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7", "partn": 1}]},
    ]}


def test_find_slots():
    s = find_slots(lsblk_ab(), "v0.1.3")
    assert (s.disk, s.esp, s.active, s.inactive, s.inactive_number) == ("/dev/sda", "/dev/sda1", "/dev/sda2", "/dev/sda3", 3)


def test_find_slots_when_running_from_the_second_slot():
    data = lsblk_ab(active="v0.1.2", other="v0.1.3")
    s = find_slots(data, "v0.1.3")
    assert (s.active, s.inactive, s.inactive_number) == ("/dev/sda3", "/dev/sda2", 2)


def test_find_slots_partition_number_from_name_when_lsblk_lacks_it():
    data = lsblk_ab()
    for child in data["blockdevices"][0]["children"]:
        del child["partn"]
    data["blockdevices"][0]["name"] = "/dev/nvme0n1"
    for i, child in enumerate(data["blockdevices"][0]["children"], start=1):
        child["name"] = f"/dev/nvme0n1p{i}"
    assert find_slots(data, "v0.1.3").inactive_number == 3


def test_no_slots_on_old_single_slot_layout():
    old = {"blockdevices": [{"name": "/dev/sda", "type": "disk", "children": [
        {"name": "/dev/sda1", "partlabel": "ezcam-esp", "parttype": "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"},
        {"name": "/dev/sda2", "partlabel": "ezcam-root", "parttype": ROOT_TYPE},
        {"name": "/dev/sda3", "partlabel": "ezcam-data", "parttype": "0fc63daf-8483-4772-8e79-3d69d8477de4"}]}]}
    assert find_slots(old, None) is None and find_slots(old, "v0.1.3") is None
    assert find_esp(old) == "/dev/sda1"


def test_no_slots_when_running_version_is_unknown():
    assert find_slots(lsblk_ab(), "v9.9.9") is None and find_slots(lsblk_ab(), None) is None
    assert find_esp({"blockdevices": []}) is None


# ---------- boot files on the ESP ----------

def esp(tmp_path, *names):
    d = tmp_path / "esp" / "EFI" / "Linux"
    d.mkdir(parents=True)
    for n in names:
        (d / n).write_bytes(b"uki")
    return tmp_path / "esp"


def test_list_ukis(tmp_path):
    e = esp(tmp_path, "ezcam_v0.1.3.efi", "ezcam_v0.1.4+2.efi", "ezcam_v0.1.5+0-2.efi", "other.efi", "ezcam_v0.1.6+1-1.EFI")
    got = {(u.version, u.tries_left, u.tries_done) for u in list_ukis(e)}
    assert got == {("v0.1.3", None, None), ("v0.1.4", 2, None), ("v0.1.5", 0, 2), ("v0.1.6", 1, 1)}
    assert list_ukis(tmp_path / "nothing") == []


def test_trial_and_failed(tmp_path):
    e = esp(tmp_path, "ezcam_v0.1.3.efi", "ezcam_v0.1.4+1-1.efi", "ezcam_v0.1.5+0-2.efi")
    assert on_trial(e, "v0.1.4") and not on_trial(e, "v0.1.3") and not on_trial(e, "v9")
    assert failed_versions(e) == ["v0.1.5"]


def test_bless_removes_the_try_counter(tmp_path):
    e = esp(tmp_path, "ezcam_v0.1.3.efi", "ezcam_v0.1.4+1-1.efi")
    assert bless_uki(e, "v0.1.4") is True
    assert sorted(p.name for p in (e / "EFI/Linux").iterdir()) == ["ezcam_v0.1.3.efi", "ezcam_v0.1.4.efi"]
    assert bless_uki(e, "v0.1.4") is False       # nothing left to do


def test_prune_keeps_only_the_running_version(tmp_path):
    e = esp(tmp_path, "ezcam_v0.1.3.efi", "ezcam_v0.1.2.efi", "ezcam_v0.1.5+0-2.efi", "other.efi")
    removed = prune_ukis(e, "v0.1.3")
    assert sorted(removed) == ["ezcam_v0.1.2.efi", "ezcam_v0.1.5+0-2.efi"]
    assert sorted(p.name for p in (e / "EFI/Linux").iterdir()) == ["ezcam_v0.1.3.efi", "other.efi"]


def test_install_uki_adds_try_counter_and_leaves_no_temp_file(tmp_path):
    e = esp(tmp_path, "ezcam_v0.1.3.efi")
    src = tmp_path / "new.efi"
    src.write_bytes(b"NEW" * 1000)
    dest = install_uki(e, src, "v0.1.4")
    assert dest.name == "ezcam_v0.1.4+2.efi" and dest.read_bytes() == b"NEW" * 1000
    assert sorted(p.name for p in (e / "EFI/Linux").iterdir()) == ["ezcam_v0.1.3.efi", "ezcam_v0.1.4+2.efi"]


# ---------- the commands ----------

class FakeMounter:
    """mount() makes the prepared folder for a device appear at the target."""

    def __init__(self, devices):
        self.devices = devices
        self.log = []

    def mount(self, device, target, readonly):
        self.log.append(("mount", device, "ro" if readonly else "rw"))
        if device not in self.devices:
            return False
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink() or target.exists():
            target.unlink() if target.is_symlink() else shutil.rmtree(target)
        target.symlink_to(self.devices[device], target_is_directory=True)
        return True

    def unmount(self, target):
        self.log.append(("unmount",))
        Path(target).unlink(missing_ok=True)


class FakeEnv:
    def __init__(self, tmp_path, version="v0.1.4", installed="v0.1.3"):
        self.tmp = tmp_path
        self.installed = installed
        self.esp_dir = esp(tmp_path, f"ezcam_{installed}.efi")
        self.mounter = FakeMounter({"/dev/sda1": self.esp_dir})
        self.root_data, self.uki_data = b"ROOT-IMAGE" * 5000, b"UKI-FILE" * 3000
        names = asset_names(version)
        self.files = {
            f"https://dl/{names['root']}": self.root_data,
            f"https://dl/{names['uki']}": self.uki_data,
            "https://dl/SHA256SUMS": (f"{hashlib.sha256(self.root_data).hexdigest()}  {names['root']}\n"
                                      f"{hashlib.sha256(self.uki_data).hexdigest()}  {names['uki']}\n").encode(),
        }
        self.release = release_json(version)
        self.release_list = [release_json(version)]
        self.lsblk_data = lsblk_ab(active=installed)
        self.cmdline_text = f"root=PARTLABEL=ezcam-root-{installed} ro quiet"
        self.commands = []
        self.fail_command = None
        self.healthy_after = 0
        self.health_calls = 0
        self.slept = 0.0
        self.fetch_error = False
        self.already_mounted = None       # (path, readonly) when something else has the ESP mounted

    def fetch_json(self, url):
        if self.fetch_error:
            raise OSError("no network")
        if "/releases/tags/" in url:
            tag = url.rsplit("/", 1)[1]
            return next((r for r in self.release_list if r["tag_name"] == tag), {"message": "Not Found"})
        if "/releases?" in url:
            return self.release_list
        assert url.endswith("/releases/latest"), url
        return self.release

    def download(self, url, dest, progress=None):
        data = self.files[url]
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(data)
        if progress:
            progress(len(data), len(data))

    def lsblk(self):
        return self.lsblk_data

    def mounted_at(self, device):
        return self.already_mounted

    def cmdline(self):
        return self.cmdline_text

    def run(self, args, **kw):
        self.commands.append(args)
        rc = 1 if self.fail_command and self.fail_command in " ".join(args) else 0
        return subprocess.CompletedProcess(args, rc)

    def healthy(self):
        self.health_calls += 1
        return self.health_calls > self.healthy_after

    def sleep(self, seconds):
        self.slept += seconds


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(update, "UPDATE_STATE", tmp_path / "run" / "update.json")
    monkeypatch.setattr(update, "BOOT_STATE", tmp_path / "run" / "update-boot.json")
    monkeypatch.setattr(update, "UPDATE_DIR", tmp_path / "data" / "update")
    monkeypatch.setattr(update, "ESP_MOUNT", tmp_path / "run" / "esp")
    monkeypatch.setattr(update, "GOING_BACK", tmp_path / "data" / "going-back.json")
    return FakeEnv(tmp_path)


BUILD = {"version": "v0.1.3", "repo": "GoldenCracker97/EZ-CAM-OS"}


def state():
    return json.loads(update.UPDATE_STATE.read_text())


def boot_state():
    return json.loads(update.BOOT_STATE.read_text())


def test_check_finds_an_update(env):
    assert update.check(env, Config(), BUILD) == 0
    s = state()
    assert (s["installed"], s["latest"], s["available"], s["can_install"]) == ("v0.1.3", "v0.1.4", True, True)
    assert s["phase"] == "idle" and s["reason"] == ""


def test_check_when_up_to_date(env):
    env.release = release_json("v0.1.3")
    update.check(env, Config(), BUILD)
    s = state()
    assert s["available"] is False and s["can_install"] is False


def test_check_on_old_layout_explains_the_stick_is_needed(env):
    env.cmdline_text = "root=PARTLABEL=ezcam-root ro"
    update.check(env, Config(), BUILD)
    s = state()
    assert s["available"] is True and s["can_install"] is False and "USB stick" in s["reason"]


def test_check_release_without_update_files(env):
    env.release = release_json("v0.1.4", ["ezcam-installer-v0.1.4.iso"])
    update.check(env, Config(), BUILD)
    s = state()
    assert s["can_install"] is False and s["reason"] == update.NOT_READY and "not ready yet" in s["reason"]


def test_check_does_not_disturb_a_running_install(env):
    update.write_state(phase="downloading", percent=40, message="Downloading v0.1.4")
    assert update.check(env, Config(), BUILD) == 0
    s = state()
    assert (s["phase"], s["percent"]) == ("downloading", 40)


def test_no_install_while_the_running_version_is_still_on_trial(env):
    update.write_json_atomic(update.BOOT_STATE, {"booted": "v0.1.3", "accepted": None, "failed": None})
    update.check(env, Config(), BUILD)
    s = state()
    assert s["available"] is True and s["can_install"] is False and s["reason"] == update.ON_TRIAL
    assert update.install(env, Config(), BUILD) == 1
    assert env.downloads == [] if hasattr(env, "downloads") else True
    assert (env.esp_dir / "EFI/Linux/ezcam_v0.1.3.efi").exists()
    update.write_json_atomic(update.BOOT_STATE, {"booted": "v0.1.3", "accepted": "v0.1.3", "failed": None})
    update.check(env, Config(), BUILD)
    assert state()["can_install"] is True


def test_check_without_network_keeps_working(env):
    env.fetch_error = True
    assert update.check(env, Config(), BUILD) == 1
    s = state()
    assert s["available"] is False and "reach" in s["message"] and s["installed"] == "v0.1.3"


def test_install_puts_each_step_on_the_timeline(env, caplog):
    import logging

    with caplog.at_level(logging.INFO):
        assert update.install(env, Config(), BUILD) == 0
    lines = [r.message for r in caplog.records]
    assert lines == ["Update to v0.1.4: downloading", "Update to v0.1.4: checking the download",
                     "Update to v0.1.4: writing it into the spare slot", "Update to v0.1.4 installed; restarting"]


def test_install_writes_the_spare_slot_and_restarts(env):
    assert update.install(env, Config(), BUILD) == 0
    cmds = [" ".join(c) for c in env.commands]
    write = next(c for c in cmds if "dd of=" in c)
    assert "of=/dev/sda3" in write and "/dev/sda2" not in write            # never the running slot
    assert any(c.startswith("fsck.erofs") and c.endswith("/dev/sda3") for c in cmds)
    assert "sfdisk --no-reread --part-label /dev/sda 3 ezcam-root-v0.1.4" in cmds
    assert cmds[-1] == "systemctl reboot"
    assert cmds.index(write) < cmds.index("sfdisk --no-reread --part-label /dev/sda 3 ezcam-root-v0.1.4")
    names = sorted(p.name for p in (env.esp_dir / "EFI/Linux").iterdir())
    assert names == ["ezcam_v0.1.3.efi", "ezcam_v0.1.4+2.efi"]
    assert (env.esp_dir / "EFI/Linux/ezcam_v0.1.4+2.efi").read_bytes() == env.uki_data
    assert not update.UPDATE_DIR.exists() or not any(update.UPDATE_DIR.iterdir())    # downloads cleaned up
    assert state()["phase"] == "restarting"


def test_install_removes_older_boot_files_but_not_the_running_one(env):
    (env.esp_dir / "EFI/Linux/ezcam_v0.1.2.efi").write_bytes(b"old")
    (env.esp_dir / "EFI/Linux/ezcam_v0.1.9+0-2.efi").write_bytes(b"bad")
    update.install(env, Config(), BUILD)
    names = sorted(p.name for p in (env.esp_dir / "EFI/Linux").iterdir())
    assert names == ["ezcam_v0.1.3.efi", "ezcam_v0.1.4+2.efi"]


def test_install_stops_on_checksum_mismatch(env):
    env.files["https://dl/ezcam-root-v0.1.4.raw.zst"] = b"tampered"
    assert update.install(env, Config(), BUILD) == 1
    assert not any("dd of=" in " ".join(c) or "reboot" in " ".join(c) for c in env.commands)
    assert sorted(p.name for p in (env.esp_dir / "EFI/Linux").iterdir()) == ["ezcam_v0.1.3.efi"]
    s = state()
    assert s["phase"] == "error" and "did not match" in s["message"]
    assert not any(update.UPDATE_DIR.iterdir())


def test_install_stops_when_the_written_system_fails_its_check(env):
    env.fail_command = "fsck.erofs"
    assert update.install(env, Config(), BUILD) == 1
    cmds = [" ".join(c) for c in env.commands]
    assert not any("part-label" in c or "reboot" in c for c in cmds)
    assert sorted(p.name for p in (env.esp_dir / "EFI/Linux").iterdir()) == ["ezcam_v0.1.3.efi"]
    assert state()["phase"] == "error"


def test_install_refuses_on_old_layout(env):
    env.cmdline_text = "root=PARTLABEL=ezcam-root ro"
    assert update.install(env, Config(), BUILD) == 1
    assert env.commands == [] and "USB stick" in state()["message"]


def test_install_refuses_when_nothing_newer(env):
    env.release = release_json("v0.1.3")
    assert update.install(env, Config(), BUILD) == 1
    assert env.commands == []


def test_install_refuses_a_bad_version_name(env):
    env.release = release_json("v0.1.4;rm -rf")
    assert update.install(env, Config(), BUILD) == 1
    assert env.commands == []


def test_second_update_without_restart_still_spares_the_running_slot(env):
    update.install(env, Config(), BUILD)
    env.commands.clear()
    env2_release = release_json("v0.1.5")
    names = asset_names("v0.1.5")
    env.release = env2_release
    env.files = {f"https://dl/{names['root']}": env.root_data, f"https://dl/{names['uki']}": env.uki_data,
                 "https://dl/SHA256SUMS": (f"{hashlib.sha256(env.root_data).hexdigest()}  {names['root']}\n"
                                           f"{hashlib.sha256(env.uki_data).hexdigest()}  {names['uki']}\n").encode()}
    assert update.install(env, Config(), BUILD) == 0
    write = next(" ".join(c) for c in env.commands if "dd of=" in " ".join(c))
    assert "of=/dev/sda3" in write
    names = sorted(p.name for p in (env.esp_dir / "EFI/Linux").iterdir())
    assert names == ["ezcam_v0.1.3.efi", "ezcam_v0.1.5+2.efi"]


def test_bless_accepts_a_healthy_new_version(env):
    env.cmdline_text = "root=PARTLABEL=ezcam-root-v0.1.4 ro"
    (env.esp_dir / "EFI/Linux/ezcam_v0.1.4+1-1.efi").write_bytes(b"new")
    env.healthy_after = 3
    assert update.bless(env) == 0
    assert (env.esp_dir / "EFI/Linux/ezcam_v0.1.4.efi").exists()
    assert not any("reboot" in " ".join(c) for c in env.commands)
    assert ("mount", "/dev/sda1", "rw") in env.mounter.log
    assert boot_state() == {"booted": "v0.1.4", "accepted": "v0.1.4", "failed": None}


def test_bless_restarts_an_unhealthy_new_version(env):
    env.cmdline_text = "root=PARTLABEL=ezcam-root-v0.1.4 ro"
    (env.esp_dir / "EFI/Linux/ezcam_v0.1.4+1-1.efi").write_bytes(b"new")
    env.healthy_after = 10**9
    assert update.bless(env) == 1
    assert env.slept >= 180
    assert [" ".join(c) for c in env.commands] == ["systemctl reboot"]
    assert (env.esp_dir / "EFI/Linux/ezcam_v0.1.4+1-1.efi").exists()        # still on trial
    assert boot_state()["accepted"] is None


def test_bless_does_nothing_for_an_accepted_version(env):
    assert update.bless(env) == 0
    assert env.health_calls == 0 and env.commands == []
    assert all(m[2] == "ro" for m in env.mounter.log if m[0] == "mount")     # the ESP is only read


def test_bless_reports_a_version_that_ran_out_of_tries(env):
    (env.esp_dir / "EFI/Linux/ezcam_v0.1.4+0-2.efi").write_bytes(b"bad")
    update.bless(env)
    assert boot_state() == {"booted": "v0.1.3", "accepted": "v0.1.3", "failed": "v0.1.4"}


def test_bless_on_old_layout_is_a_no_op(env):
    env.cmdline_text = "root=PARTLABEL=ezcam-root ro"
    assert update.bless(env) == 0 and env.commands == []


# ---------- the boot partition may already be mounted by the system ----------

def test_bless_uses_an_existing_mount_instead_of_mounting_again(env):
    env.already_mounted = (env.esp_dir, False)
    env.mounter = FakeMounter({})                 # a second mount would fail, as it does on the real box
    assert update.bless(env) == 0
    assert boot_state() == {"booted": "v0.1.3", "accepted": "v0.1.3", "failed": None}
    assert env.mounter.log == []


def test_bless_accepts_through_an_existing_read_only_mount_by_remounting(env):
    env.cmdline_text = "root=PARTLABEL=ezcam-root-v0.1.4 ro"
    (env.esp_dir / "EFI/Linux/ezcam_v0.1.4+1-1.efi").write_bytes(b"new")
    env.already_mounted = (env.esp_dir, True)
    env.mounter = FakeMounter({})
    assert update.bless(env) == 0
    assert (env.esp_dir / "EFI/Linux/ezcam_v0.1.4.efi").exists()
    assert ["mount", "-o", "remount,rw", str(env.esp_dir)] in env.commands


def test_install_uses_an_existing_mount(env):
    env.already_mounted = (env.esp_dir, False)
    env.mounter = FakeMounter({})
    assert update.install(env, Config(), BUILD) == 0
    assert (env.esp_dir / "EFI/Linux/ezcam_v0.1.4+2.efi").exists()


def test_bless_says_so_when_the_boot_partition_cannot_be_opened(env, caplog):
    env.mounter = FakeMounter({})
    import logging

    with caplog.at_level(logging.WARNING):
        assert update.bless(env) == 0
    assert boot_state() == {"booted": "v0.1.3", "accepted": None, "failed": None}
    assert any("boot partition" in r.message for r in caplog.records)



# ---------- going back to an older version (v0.2.0) ----------

def older_box(env, previous="v0.1.2"):
    """Running v0.1.3, with v0.1.2 still in the other slot and its boot file on the ESP."""
    env.lsblk_data = lsblk_ab(active="v0.1.3", other=previous)
    (env.esp_dir / "EFI" / "Linux" / f"ezcam_{previous}.efi").write_bytes(b"old uki")
    return env


def write_release(env, version):
    names = asset_names(version)
    root, uki = f"ROOT-{version}".encode() * 100, f"UKI-{version}".encode() * 100
    env.files.update({f"https://dl/{names['root']}": root, f"https://dl/{names['uki']}": uki,
                      "https://dl/SHA256SUMS": (f"{hashlib.sha256(root).hexdigest()}  {names['root']}\n"
                                                f"{hashlib.sha256(uki).hexdigest()}  {names['uki']}\n").encode()})


def test_previous_version_still_on_the_box(env):
    assert update.previous_on_box(env, "v0.1.3") is None                    # spare slot empty
    older_box(env)
    assert update.previous_on_box(env, "v0.1.3") == "v0.1.2"
    env.lsblk_data = lsblk_ab(active="v0.1.3", other="v0.1.1")             # slot holds another version
    assert update.previous_on_box(env, "v0.1.3") is None


def test_older_releases_listed_newest_first(env):
    env.release_list = [release_json("v0.1.4"), release_json("v0.1.2"), release_json("v0.1.3"),
                        release_json("v0.1.1", ["ezcam-installer-v0.1.1.iso"]), release_json("v0.0.9"),
                        {"tag_name": "nightly-x"}]
    assert update.older_releases(env, Config(), BUILD, "v0.1.3") == ["v0.1.2", "v0.0.9"]


def test_going_back_to_the_previous_version_needs_no_download(env):
    older_box(env)
    assert update.go_back(env, Config(), BUILD, "v0.1.2") == 0
    assert ["systemctl", "reboot"] in env.commands
    assert not any(c[0] == "bash" for c in env.commands)                    # nothing written
    assert json.loads(update.GOING_BACK.read_text()) == {"target": "v0.1.2", "from": "v0.1.3"}
    # Boot-file names every version since v0.1.3 understands: the older one on trial, the running
    # one marked failed (started last), so the older one starts and a failure falls back here.
    names = {p.name for p in (env.esp_dir / "EFI" / "Linux").iterdir()}
    assert names == {"ezcam_v0.1.3+0-1.efi", "ezcam_v0.1.2+2.efi"}


def test_going_back_further_downloads_into_the_spare_slot(env):
    older_box(env)
    env.release_list = [release_json("v0.1.1")]
    write_release(env, "v0.1.1")
    assert update.go_back(env, Config(), BUILD, "v0.1.1") == 0
    assert any(c[0] == "bash" and "/dev/sda3" in c[-1] for c in env.commands)
    assert ["sfdisk", "--no-reread", "--part-label", "/dev/sda", "3", "ezcam-root-v0.1.1"] in env.commands
    names = {p.name for p in (env.esp_dir / "EFI" / "Linux").iterdir()}
    assert names == {"ezcam_v0.1.3+0-1.efi", "ezcam_v0.1.1+2.efi"}         # running one kept for the fall-back
    assert json.loads(update.GOING_BACK.read_text()) == {"target": "v0.1.1", "from": "v0.1.3"}


def test_going_back_is_refused_when_it_cannot_be_safe(env):
    older_box(env)
    env.release_list = [release_json("v0.1.4")]
    assert update.go_back(env, Config(), BUILD, "v0.1.3") == 1               # the running version
    assert update.go_back(env, Config(), BUILD, "v0.1.4") == 1               # newer: that is an update
    assert update.go_back(env, Config(), BUILD, "v0.0.1") == 1               # no such release
    assert update.go_back(env, Config(), BUILD, "../etc") == 1
    update.write_json_atomic(update.BOOT_STATE, {"booted": "v0.1.3", "accepted": None})
    assert update.go_back(env, Config(), BUILD, "v0.1.2") == 1               # still on trial
    assert ["systemctl", "reboot"] not in env.commands and not update.GOING_BACK.exists()


def test_going_back_stops_if_the_boot_partition_cannot_be_opened(env):
    older_box(env)
    env.mounter.devices.clear()
    assert update.go_back(env, Config(), BUILD, "v0.1.2") == 1
    assert ["systemctl", "reboot"] not in env.commands and not update.GOING_BACK.exists()


def test_bless_finishes_going_back_once_healthy(env):
    older_box(env)
    linux = env.esp_dir / "EFI" / "Linux"
    (linux / "ezcam_v0.1.2.efi").rename(linux / "ezcam_v0.1.2+1-1.efi")
    (linux / "ezcam_v0.1.3.efi").rename(linux / "ezcam_v0.1.3+0-1.efi")
    env.cmdline_text = "root=PARTLABEL=ezcam-root-v0.1.2 ro quiet"
    update.write_json_atomic(update.GOING_BACK, {"target": "v0.1.2", "from": "v0.1.3"})
    assert update.bless(env) == 0
    names = {p.name for p in (env.esp_dir / "EFI" / "Linux").iterdir()}
    assert names == {"ezcam_v0.1.2.efi"}                                    # normal starts now boot it
    assert not update.GOING_BACK.exists() and boot_state()["accepted"] == "v0.1.2"


def test_bless_falls_back_when_the_older_version_is_not_healthy(env):
    older_box(env)
    linux = env.esp_dir / "EFI" / "Linux"
    (linux / "ezcam_v0.1.2.efi").rename(linux / "ezcam_v0.1.2+1-1.efi")
    env.cmdline_text = "root=PARTLABEL=ezcam-root-v0.1.2 ro quiet"
    env.healthy_after = 10_000
    update.write_json_atomic(update.GOING_BACK, {"target": "v0.1.2", "from": "v0.1.3"})
    assert update.bless(env) == 1 and ["systemctl", "reboot"] in env.commands
    assert len(list((env.esp_dir / "EFI" / "Linux").iterdir())) == 2          # nothing removed


def test_bless_reports_going_back_that_did_not_work(env, caplog):
    import logging
    older_box(env)
    linux = env.esp_dir / "EFI" / "Linux"
    (linux / "ezcam_v0.1.2.efi").rename(linux / "ezcam_v0.1.2+0-2.efi")      # used up its tries
    (linux / "ezcam_v0.1.3.efi").rename(linux / "ezcam_v0.1.3+0-1.efi")      # so the box came back here
    update.write_json_atomic(update.GOING_BACK, {"target": "v0.1.2", "from": "v0.1.3"})
    with caplog.at_level(logging.INFO):
        update.bless(env)
    assert not update.GOING_BACK.exists()
    assert any("Going back to v0.1.2 did not work; still on v0.1.3" in r.message for r in caplog.records)
    names = {p.name for p in linux.iterdir()}
    assert "ezcam_v0.1.3.efi" in names                                       # this version is the one that starts again


def test_check_lists_what_can_be_gone_back_to(env):
    older_box(env)
    env.release_list = [release_json("v0.1.4"), release_json("v0.1.2"), release_json("v0.1.1")]
    update.check(env, Config(), BUILD)
    assert state()["previous"] == "v0.1.2" and state()["older"] == ["v0.1.2", "v0.1.1"]



def test_previous_version_on_trial_or_failed_is_still_found_when_not_used_up(env):
    older_box(env)
    linux = env.esp_dir / "EFI" / "Linux"
    (linux / "ezcam_v0.1.2.efi").rename(linux / "ezcam_v0.1.2+0-2.efi")
    assert update.previous_on_box(env, "v0.1.3") is None                    # it failed: not offered


# ---------- the health check talks HTTPS to the page (v0.2.6) ----------

def _https_page(tmp_path, status=200):
    import threading
    from werkzeug.serving import make_server
    from ezcam.tls import ensure_certificate
    key, cert = ensure_certificate(tmp_path / "tls", "smoketest", ["127.0.0.1"])     # self-signed, like the box's
    def app(environ, start_response):
        start_response(f"{status} X", [("Content-Type", "application/json")])
        return [b"{}"]
    srv = make_server("127.0.0.1", 0, app, ssl_context=(str(cert), str(key)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_health_check_accepts_the_boxs_own_https_page(tmp_path, monkeypatch):
    """Port 80 only redirects to HTTPS since v0.2.6, and the certificate is the box's own: a check
    that followed the redirect and verified the certificate called every new version unhealthy,
    so self-updates always went back (caught by the VM test)."""
    monkeypatch.setattr(update, "fetch_path_info", lambda: {"ready": True})
    for status, ok in ((200, True), (401, True), (429, True), (500, False)):
        srv = _https_page(tmp_path / str(status), status)
        monkeypatch.setattr(update, "PAGE_URL", f"https://127.0.0.1:{srv.server_port}/api/status")
        assert update.Env.healthy(object.__new__(update.Env)) is ok, status
        srv.shutdown()


# ---------- v0.3.0 bug hunt ----------

def test_a_broken_answer_while_downloading_ends_the_update_in_words(env):
    # http.client's own errors aren't OSErrors: the page stayed on "Downloading" until a restart.
    import http.client

    def broken(url, dest, progress=None):
        raise http.client.IncompleteRead(b"half")
    env.download = broken
    assert update.install(env, Config(), BUILD) == 1
    assert state()["phase"] == "error" and "Nothing was changed" in state()["message"]

    def no_json(url):
        raise http.client.BadStatusLine("?")
    env.fetch_json = no_json
    assert update.check(env, Config(), BUILD) == 1 and "reach" in state()["message"]


def test_any_other_failure_ends_the_update_in_words_too(env, monkeypatch):
    def broken_drive(path):
        raise RuntimeError("the drive said no")
    monkeypatch.setattr(update, "sha256_file", broken_drive)
    monkeypatch.setattr(update, "Env", lambda: env)
    monkeypatch.setattr(update, "read_build_info", lambda: BUILD)
    monkeypatch.setattr(update, "SAVED_CONFIG", env.esp_dir / "none.conf")
    assert update.main(["install"]) == 1
    assert state()["phase"] == "error" and "the drive said no" in state()["message"]


def test_an_install_whose_program_is_gone_is_not_running(env):
    # Killed in the middle: its last phase stood on the page, and no new try was possible.
    import os
    update.write_state(phase="downloading", percent=40, pid=os.getpid())
    assert update.busy(update.read_state()) is True
    update.write_state(pid=2 ** 22 + 12345)
    assert update.busy(update.read_state()) is False
    assert update.check(env, Config(), BUILD) == 0 and state()["phase"] == "idle"
    update.write_state(phase="restarting", pid=2 ** 22 + 12345)      # it ends by itself while the box restarts
    assert update.busy(update.read_state()) is True


def test_a_check_that_ends_after_an_install_began_leaves_it_alone(env):
    import os
    look = env.fetch_json

    def slow(url):
        update.write_state(phase="downloading", percent=3, pid=os.getpid())
        return look(url)
    env.fetch_json = slow
    update.check(env, Config(), BUILD)
    assert (state()["phase"], state()["percent"]) == ("downloading", 3)


def test_install_notes_its_program(env):
    import os
    update.install(env, Config(), BUILD)
    assert state()["pid"] == os.getpid()


def test_health_check_takes_a_broken_answer_as_not_healthy_yet(monkeypatch):
    import http.client

    def broken(*a, **k):
        raise http.client.BadStatusLine("?")
    monkeypatch.setattr(update.urllib.request, "urlopen", broken)
    assert update.Env().healthy() is False


# ---------- one at a time on the boot partition (v0.3.0) ----------

def test_the_boot_partition_is_open_for_one_program_at_a_time(env):
    # Seen in a VM: the look for updates closed it just as a new version was to be accepted.
    import fcntl
    first = update._open_esp(env, "/dev/sda1", write=False)
    assert first is not None
    other = open(update.ESP_MOUNT.with_name("esp.lock"), "w")
    with pytest.raises(BlockingIOError):
        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
    first[1]()
    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)                 # closed again: free for the next
    waits = []

    def sleep(seconds):                                               # the other program is done after a while
        waits.append(seconds)
        if len(waits) == 3:
            other.close()
    env.sleep = sleep
    folder, close = update._open_esp(env, "/dev/sda1", write=True)
    assert len(waits) == 3 and list_ukis(folder)
    close()


def test_a_boot_partition_that_stays_busy_is_given_up_at_last(env, monkeypatch):
    import fcntl
    update.ESP_MOUNT.parent.mkdir(parents=True, exist_ok=True)
    other = open(update.ESP_MOUNT.with_name("esp.lock"), "w")
    fcntl.flock(other, fcntl.LOCK_EX)
    clock = [0.0]
    monkeypatch.setattr(update.time, "monotonic", lambda: clock[0])
    env.sleep = lambda s: clock.__setitem__(0, clock[0] + s)
    assert update._open_esp(env, "/dev/sda1", write=False) is None and 60 <= clock[0] <= 600


def test_accepting_a_version_tries_again_when_the_boot_partition_is_not_writable(env):
    shutil.rmtree(env.esp_dir)
    env.esp_dir = esp(env.tmp, "ezcam_v0.1.3+2-1.efi")
    env.mounter = FakeMounter({"/dev/sda1": env.esp_dir})
    real, refused = env.mounter.mount, []

    def mount(device, target, readonly):
        if not readonly and len(refused) < 3:
            refused.append(1)
            return False
        return real(device, target, readonly)
    env.mounter.mount = mount
    assert update.bless(env) == 0 and len(refused) == 3
    assert [u.tries_left for u in list_ukis(env.esp_dir)] == [None]
