"""A power cut at every single step of an update, of going back, and of accepting a version.

The real update code works on a pretend drive: two slots and a boot partition. The boot partition is FAT, so
until `sync` returns, any part of the directory changes may be lost, in any order; a renamed file can be
gone altogether. The boot loader is systemd-boot with boot counting. Whatever happens, the box must
come up with a whole, accepted version, and the next update must work.
"""
import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from test_update import FakeEnv, FakeMounter, release_json

from ezcam import update
from ezcam.config import Config

BUILD = {"version": "x", "repo": "a/b"}
WHOLE = "whole"


class PowerCut(BaseException):
    pass


class Rebooted(BaseException):
    pass


class Box(FakeEnv):
    """The update tests' pretend box, with a drive that behaves like one."""

    def __init__(self, tmp, running="v0.3.0", spare=None, newest="v0.3.1"):
        super().__init__(tmp, version=newest, installed=running)
        self.steps, self.cut_at, self.sick, self.survives, self.unsaved = 0, None, set(), 0, 0
        self.uki_dir = self.esp_dir / "EFI" / "Linux"
        self.booted = running
        self.slots = {2: [running, WHOLE], 3: [spare or "empty", WHOLE if spare else None]}
        if spare:
            (self.uki_dir / f"ezcam_{spare}.efi").write_text("uki")
        self.release_list = [release_json(v) for v in (newest, running, spare or "v0.2.9")]
        for v in (newest, running, spare or "v0.2.9"):
            names, root, uki = update.asset_names(v), f"ROOT {v}".encode() * 50, f"UKI {v}".encode() * 50
            sums = f"{hashlib.sha256(root).hexdigest()}  {names['root']}\n{hashlib.sha256(uki).hexdigest()}  {names['uki']}\n"
            self.files |= {f"https://dl/{names['root']}": root, f"https://dl/{names['uki']}": uki, f"sums {v}": sums.encode()}
        self.mounter = FakeMounter({"/dev/sda1": self.esp_dir})
        self.saved, self.pending = self.look(), []

    # ---------- the drive ----------
    def look(self):
        return {p.name: p.read_bytes() for p in self.uki_dir.iterdir()}

    def step(self):
        self.steps += 1
        if self.steps == self.cut_at:
            raise PowerCut

    def replace(self, src, dst, real=os.replace):
        self.step()
        real(src, dst)
        if Path(dst).parent.resolve() == self.uki_dir.resolve():
            self.pending += [("add", Path(dst).name, Path(dst).read_bytes()), ("remove", Path(src).name, None)]
        self.step()

    def unlink(self, path, missing_ok=False, real=Path.unlink):
        self.step()
        real(path, missing_ok=missing_ok)
        if path.parent.resolve() == self.uki_dir.resolve():
            self.pending.append(("remove", path.name, None))
        self.step()

    def sync(self):
        self.step()
        self.saved, self.pending = self.look(), []
        self.step()

    def power_cut(self):
        """What the boot partition looks like afterwards: what was synced, and the part of the rest that `survives` names."""
        self.unsaved = len(self.pending)
        for n, (what, name, data) in enumerate(self.pending):
            if self.survives >> n & 1:
                self.saved.pop(name, None) if what == "remove" else self.saved.update({name: data})
        shutil.rmtree(self.uki_dir)
        self.uki_dir.mkdir()
        for name, data in self.saved.items():
            (self.uki_dir / name).write_bytes(data)
        self.pending = []

    # ---------- commands ----------
    def download(self, url, dest, progress=None):
        if url.endswith("SHA256SUMS"):
            url = f"sums {self.wanted}"
        self.step()
        super().download(url, dest, progress)

    def fetch_json(self, url):
        r = super().fetch_json(url)
        if isinstance(r, dict) and "tag_name" in r:
            self.wanted = r["tag_name"]
        return r

    def lsblk(self):
        parts = [{"name": "/dev/sda1", "partlabel": "ezcam-esp", "parttype": "c12a7328-f81f-11d2-ba4b-00a0c93ec93b", "partn": 1}]
        parts += [{"name": f"/dev/sda{n}", "partlabel": f"ezcam-root-{label}", "parttype": "4f68bce3-e8cd-4db1-96e7-fbcaf984b709", "partn": n}
                  for n, (label, _) in self.slots.items()]
        return {"blockdevices": [{"name": "/dev/sda", "type": "disk", "children": parts}]}

    def cmdline(self):
        return f"root=PARTLABEL=ezcam-root-{self.booted} ro quiet"

    def run(self, args, **_k):
        self.step()
        text, rc = " ".join(map(str, args)), 0
        if args[0] == "bash":
            slot, version = int(re.search(r"of=/dev/sda(\d)", text)[1]), re.search(r"ezcam-root-(v[\d.]+)\.raw", text)[1]
            assert self.slots[slot][0] != self.booted, "it writes over the running system"
            self.slots[slot][1] = "half"
            self.step()
            self.slots[slot][1] = WHOLE
            self.written = version
        elif args[0] == "fsck.erofs":
            rc = 0 if self.slots[int(args[1][-1])][1] == WHOLE else 1
        elif args[0] == "sfdisk":
            self.slots[int(args[-2])][0] = args[-1].removeprefix("ezcam-root-")
        elif text == "systemctl reboot":
            raise Rebooted
        self.step()
        return subprocess.CompletedProcess(args, rc)

    def healthy(self):
        return self.booted not in self.sick

    # ---------- a start of the box ----------
    def boot(self):
        """systemd-boot: files that used up their tries come last, then the newest first. One on trial loses a try.
        Returns whether a system came up."""
        found = update.list_ukis(self.esp_dir)
        assert found, "BRICK: nothing left to start on the boot partition"
        found.sort(key=lambda u: tuple(int(x) for x in u.version[1:].split(".")), reverse=True)
        u = next((u for u in found if u.tries_left != 0), found[0])
        if u.tries_left:
            os.rename(u.path, u.path.with_name(f"ezcam_{u.version}+{u.tries_left - 1}-{(u.tries_done or 0) + 1}.efi"))
        self.booted = u.version
        self.saved, self.pending = self.look(), []
        return any(label == u.version and content == WHOLE for label, content in self.slots.values())

    def settle(self, tmp):
        """Start after start, as systemd and the boot loader do it, until the box stays up."""
        for _ in range(12):
            shutil.rmtree(tmp / "run", ignore_errors=True)
            if not self.boot():
                continue                                     # no such system: the kernel gives up and starts again
            try:
                if update.bless(self) == 0:
                    return
            except Rebooted:
                continue
        raise AssertionError("the box never comes up for good")

    @property
    def accepted(self):
        return any(u.version == self.booted and u.tries_left is None for u in update.list_ukis(self.esp_dir))


@pytest.fixture
def place(tmp_path, monkeypatch):
    def make(n, **kw):
        tmp = tmp_path / str(n)
        for name, where in (("UPDATE_STATE", "run/update.json"), ("BOOT_STATE", "run/update-boot.json"), ("UPDATE_DIR", "data/update"),
                            ("ESP_MOUNT", "run/esp"), ("GOING_BACK", "data/going-back.json")):
            monkeypatch.setattr(update, name, tmp / where)
        monkeypatch.setattr(update, "event", lambda *a, **k: None)
        tmp.mkdir()
        return tmp, Box(tmp, **kw)
    return make


def powered(box, monkeypatch, cut_at, what):
    """Run `what` with the power going out at step cut_at. True when it got that far."""
    box.steps, box.cut_at = 0, cut_at
    with monkeypatch.context() as m:
        m.setattr(update.os, "replace", box.replace)
        m.setattr(update.Path, "unlink", lambda self, missing_ok=False: box.unlink(self, missing_ok))
        m.setattr(update.os, "sync", box.sync)
        try:
            what()
        except PowerCut:
            m.undo()
            box.power_cut()
            return True
        except Rebooted:
            pass
    box.cut_at = None
    box.saved, box.pending = box.look(), []
    return False


def check_box(box, tmp, allowed):
    box.settle(tmp)
    assert box.booted in allowed, f"it runs {box.booted}"
    assert box.accepted, f"{box.booted} is not accepted: {sorted(box.look())}"
    # And the next update works.
    try:
        assert box.booted == "v0.3.1" or update.install(box, Config(), BUILD) == 0
    except Rebooted:
        pass
    box.saved, box.pending = box.look(), []
    box.settle(tmp)
    assert box.booted == "v0.3.1" and box.accepted


FLOWS = {
    "update": (dict(), lambda b: update.install(b, Config(), BUILD), {"v0.3.0", "v0.3.1"}),
    "update over an older one": (dict(spare="v0.2.9"), lambda b: update.install(b, Config(), BUILD), {"v0.3.0", "v0.3.1"}),
    "back to the one on the box": (dict(spare="v0.2.9"), lambda b: update.go_back(b, Config(), BUILD, "v0.2.9"), {"v0.2.9", "v0.3.0"}),
    "back with a download": (dict(), lambda b: update.go_back(b, Config(), BUILD, "v0.2.9"), {"v0.2.9", "v0.3.0"})}


@pytest.mark.parametrize("flow", FLOWS)
def test_a_power_cut_at_any_step_leaves_a_box_that_starts(flow, place, monkeypatch):
    setup, what, allowed = FLOWS[flow]
    n = cut = 0
    while True:
        cut, survives, unsaved = cut + 1, 0, 0
        while survives < 2 ** unsaved:                      # every way in which part of the unsaved changes is lost
            n += 1
            tmp, box = place(n, **setup)
            box.survives = survives
            reached = powered(box, monkeypatch, cut, lambda: what(box))
            check_box(box, tmp, allowed)
            survives, unsaved = survives + 1, box.unsaved
        if not reached:
            break
    assert cut > 20


@pytest.mark.parametrize("flow", FLOWS)
def test_a_power_cut_while_a_version_is_accepted(flow, place, monkeypatch):
    setup, what, allowed = FLOWS[flow]
    n = cut = 0
    while True:
        cut, survives, unsaved = cut + 1, 0, 0
        while survives < 2 ** unsaved:
            n += 1
            tmp, box = place(n, **setup)
            powered(box, monkeypatch, None, lambda: what(box))
            shutil.rmtree(tmp / "run")
            assert box.boot()
            box.survives = survives
            reached = powered(box, monkeypatch, cut, lambda: update.bless(box))
            check_box(box, tmp, allowed)
            survives, unsaved = survives + 1, box.unsaved
        if not reached:
            break
    assert cut > 5


@pytest.mark.parametrize("flow", FLOWS)
def test_a_version_that_does_not_come_up_healthy_is_left_again(flow, place, monkeypatch):
    setup, what, allowed = FLOWS[flow]
    tmp, box = place(1, **setup)
    powered(box, monkeypatch, None, lambda: what(box))
    box.sick = allowed - {"v0.3.0"}
    box.settle(tmp)
    assert box.booted == "v0.3.0" and box.accepted
