"""Self-update: `python3 -m ezcam.update check|install|bless`.

The drive has two system slots. An update is written to the slot that is not
running, and its boot file gets a try counter. A new version is accepted only
after the box is healthy; otherwise the boot loader goes back to the old one.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .events import event
from .config import Config, load_saved
from .configsource import SystemMounter
from .paths import RUN_DIR, SAVED_CONFIG
from .state import read_json, write_json_atomic
from .status import fetch_path_info

log = logging.getLogger("ezcam.update")

DEFAULT_REPO = "GoldenCracker97/EZ-RTSP-OS"
BUILD_INFO = Path("/usr/lib/ezcam/build.json")
UPDATE_STATE = RUN_DIR / "update.json"
BOOT_STATE = RUN_DIR / "update-boot.json"      # written once per start by `bless`
UPDATE_DIR = SAVED_CONFIG.parent / "update"
ESP_MOUNT = RUN_DIR / "esp"
ROOT_PARTTYPE = "4f68bce3-e8cd-4db1-96e7-fbcaf984b709"
ROOT_LABEL_PREFIX = "ezcam-root-"
ESP_LABEL = "ezcam-esp"
TRIES = 2
HEALTH_WAIT_S = 180

NEEDS_STICK = "This box needs one install from a USB stick before it can update itself."
NOT_READY = "The update files for this release are not ready yet. Check again in a few minutes."
ON_TRIAL = "The version that is running was just installed and is still being checked. Try again in a few minutes."
BUSY_PHASES = ("downloading", "verifying", "writing", "restarting")

_VERSION_RE = re.compile(r"^[A-Za-z0-9._-]{1,25}$")
_RELEASE_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
_ROOT_ARG_RE = re.compile(r"(?:^|\s)root=PARTLABEL=" + re.escape(ROOT_LABEL_PREFIX) + r"(\S+)")
_UKI_RE = re.compile(r"^ezcam_(?P<version>.+?)(?:\+(?P<left>\d+)(?:-(?P<done>\d+))?)?\.efi$", re.I)
_SUM_RE = re.compile(r"^([0-9a-fA-F]{64})\s+\*?(\S+)$")


# ---------- versions ----------

def valid_version(version: str) -> bool:
    return bool(_VERSION_RE.match(version)) and ".." not in version


def _release_key(version: str) -> tuple[int, int, int] | None:
    m = _RELEASE_RE.match(version)
    return tuple(int(x) for x in m.groups()) if m else None


def is_newer(latest: str, installed: str) -> bool:
    """Release numbers are compared; a development or test build is offered anything different."""
    a, b = _release_key(latest), _release_key(installed)
    if a is not None and b is not None:
        return a > b
    return latest != installed


def read_build_info(path: Path = BUILD_INFO) -> dict:
    info = {"version": "dev", "repo": DEFAULT_REPO}
    data = read_json(path, {})
    for key in info:
        if isinstance(data.get(key), str) and data[key]:
            info[key] = data[key]
    return info


def booted_version(cmdline: str) -> str | None:
    m = _ROOT_ARG_RE.search(cmdline)
    return m.group(1) if m else None


def api_base(cfg: Config, build: dict) -> str:
    if cfg.update_url:
        return cfg.update_url.rstrip("/")
    return f"https://api.github.com/repos/{build['repo']}"


# ---------- releases and checksums ----------

@dataclass(frozen=True)
class Release:
    version: str
    assets: dict


def parse_release(data) -> Release | None:
    if not isinstance(data, dict) or not isinstance(data.get("tag_name"), str):
        return None
    assets = {}
    for a in data.get("assets") or []:
        if isinstance(a, dict) and a.get("name") and a.get("browser_download_url"):
            assets[a["name"]] = a["browser_download_url"]
    return Release(data["tag_name"], assets)


def asset_names(version: str) -> dict:
    return {"root": f"ezcam-root-{version}.raw.zst", "uki": f"ezcam-uki-{version}.efi", "sums": "SHA256SUMS"}


def missing_assets(release: Release) -> list[str]:
    return [n for n in asset_names(release.version).values() if n not in release.assets]


def parse_sha256sums(text: str) -> dict:
    sums = {}
    for line in text.splitlines():
        m = _SUM_RE.match(line.strip())
        if m:
            sums[m.group(2)] = m.group(1).lower()
    return sums


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------- slots ----------

@dataclass(frozen=True)
class Slots:
    disk: str
    esp: str
    active: str
    inactive: str
    inactive_number: int


def _partition_number(part: dict) -> int | None:
    if part.get("partn") is not None:
        return int(part["partn"])
    m = re.search(r"(\d+)$", part.get("name", ""))
    return int(m.group(1)) if m else None


def find_esp(lsblk: dict) -> str | None:
    for disk in lsblk.get("blockdevices") or []:
        for part in disk.get("children") or []:
            if part.get("partlabel") == ESP_LABEL:
                return part["name"]
    return None


def find_slots(lsblk: dict, booted: str | None) -> Slots | None:
    """The running and the spare system slot, or None when the drive has no spare slot."""
    if not booted:
        return None
    for disk in lsblk.get("blockdevices") or []:
        parts = disk.get("children") or []
        roots = [p for p in parts if (p.get("parttype") or "").lower() == ROOT_PARTTYPE]
        esp = next((p for p in parts if p.get("partlabel") == ESP_LABEL), None)
        active = next((p for p in roots if p.get("partlabel") == ROOT_LABEL_PREFIX + booted), None)
        if esp is None or active is None or len(roots) != 2:
            continue
        inactive = next(p for p in roots if p is not active)
        number = _partition_number(inactive)
        if number is None:
            continue
        return Slots(disk["name"], esp["name"], active["name"], inactive["name"], number)
    return None


# ---------- boot files on the ESP ----------

@dataclass(frozen=True)
class UkiFile:
    path: Path
    version: str
    tries_left: int | None
    tries_done: int | None


def _uki_dir(esp_dir: Path) -> Path:
    return Path(esp_dir) / "EFI" / "Linux"


def list_ukis(esp_dir: Path) -> list[UkiFile]:
    try:
        entries = sorted(_uki_dir(esp_dir).iterdir())
    except OSError:
        return []
    found = []
    for p in entries:
        m = _UKI_RE.match(p.name)
        if m:
            left, done = m.group("left"), m.group("done")
            found.append(UkiFile(p, m.group("version"), int(left) if left is not None else None,
                                 int(done) if done is not None else None))
    return found


def on_trial(esp_dir: Path, version: str) -> bool:
    return any(u.version == version and u.tries_left is not None for u in list_ukis(esp_dir))


def failed_versions(esp_dir: Path) -> list[str]:
    return [u.version for u in list_ukis(esp_dir) if u.tries_left == 0]


def bless_uki(esp_dir: Path, version: str) -> bool:
    """Accept the version: remove the try counter from its boot file."""
    for u in list_ukis(esp_dir):
        if u.version == version and u.tries_left is not None:
            os.replace(u.path, u.path.with_name(f"ezcam_{version}.efi"))
            return True
    return False


def prune_ukis(esp_dir: Path, keep_version: str) -> list[str]:
    """Remove every version's boot file except the running one."""
    removed = []
    for u in list_ukis(esp_dir):
        if u.version != keep_version:
            u.path.unlink()
            removed.append(u.path.name)
    return removed


def install_uki(esp_dir: Path, src: Path, version: str, tries: int = TRIES) -> Path:
    directory = _uki_dir(esp_dir)
    directory.mkdir(parents=True, exist_ok=True)
    tmp = directory / "ezcam_new.tmp"           # not *.efi, so the boot loader ignores it
    with open(src, "rb") as fin, open(tmp, "wb") as fout:
        shutil.copyfileobj(fin, fout, 1 << 20)
        fout.flush()
        os.fsync(fout.fileno())
    dest = directory / f"ezcam_{version}+{tries}.efi"
    os.replace(tmp, dest)
    return dest


# ---------- state shown on the status page ----------

def read_state() -> dict:
    return read_json(UPDATE_STATE, {})


def write_state(**changes) -> dict:
    state = read_state()
    state.update(changes)
    write_json_atomic(UPDATE_STATE, state)
    return state


# ---------- the real world (tests pass a fake with the same methods) ----------

class Env:
    mounter = SystemMounter()

    def fetch_json(self, url: str):
        req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                                   "User-Agent": "ezcam-updater"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)

    def download(self, url: str, dest: Path, progress=None) -> None:
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(url, headers={"User-Agent": "ezcam-updater"})
        with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while chunk := r.read(1 << 20):
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
            f.flush()
            os.fsync(f.fileno())

    def lsblk(self) -> dict:
        r = subprocess.run(["lsblk", "-J", "-p", "-o", "NAME,TYPE,PARTLABEL,PARTTYPE,PARTN"],
                           capture_output=True, text=True, timeout=15)
        try:
            return json.loads(r.stdout or "{}")
        except ValueError:
            return {}

    def cmdline(self) -> str:
        try:
            return Path("/proc/cmdline").read_text()
        except OSError:
            return ""

    def mounted_at(self, device: str):
        """(folder, read_only) when the device is already mounted somewhere, else None."""
        try:
            r = subprocess.run(["findmnt", "-n", "-o", "TARGET,OPTIONS", "--source", device],
                               capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            return None
        for line in r.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 2:
                return Path(parts[0]), "ro" in parts[1].split(",")
        return None

    def run(self, args, **kw):
        return subprocess.run(args, **kw)

    def healthy(self) -> bool:
        """The status page answers (a password prompt counts) and the stream server's API is up."""
        try:
            urllib.request.urlopen("http://127.0.0.1:80/api/status", timeout=5).close()
        except urllib.error.HTTPError as e:
            if e.code != 401:
                return False
        except OSError:
            return False
        return fetch_path_info() is not None

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


# ---------- commands ----------

def _look(env, cfg: Config, build: dict) -> dict:
    """Ask for the latest release and work out whether this box can install it."""
    installed = build["version"]
    booted = booted_version(env.cmdline())
    base = {"installed": installed, "booted": booted, "checked_at": time.time()}
    try:
        release = parse_release(env.fetch_json(api_base(cfg, build) + "/releases/latest"))
    except (OSError, ValueError) as e:
        log.warning("Update check failed: %s", e)
        release = None
    if release is None:
        return {**base, "latest": None, "available": False, "can_install": False, "reason": "",
                "message": "Could not reach the update server.", "release": None, "slots": None}
    available = is_newer(release.version, installed)
    slots = find_slots(env.lsblk(), booted)
    reason = ""
    if available:
        if not valid_version(release.version):
            reason = "The latest release has a version name this box can't use."
        elif slots is None:
            reason = NEEDS_STICK
        elif missing_assets(release):
            reason = NOT_READY               # a release is published before CI has attached its files
        elif _on_trial_now(booted):
            reason = ON_TRIAL                # the previous version must stay until this one is accepted
    return {**base, "latest": release.version, "available": available,
            "can_install": available and not reason, "reason": reason, "message": "",
            "release": release, "slots": slots}


def _on_trial_now(booted: str | None) -> bool:
    boot = read_json(BOOT_STATE, {})
    return boot.get("booted") == booted and boot.get("accepted") is None


def _public(found: dict) -> dict:
    return {k: v for k, v in found.items() if k not in ("release", "slots")}


def check(env, cfg: Config, build: dict) -> int:
    if read_state().get("phase") in BUSY_PHASES:
        return 0                             # an install is running: leave its progress alone
    found = _look(env, cfg, build)
    write_state(**_public(found), phase="idle", percent=None)
    return 0 if found["latest"] else 1


def _fail(message: str) -> int:
    event(f"Update stopped: {message}", "error")
    shutil.rmtree(UPDATE_DIR, ignore_errors=True)
    UPDATE_DIR.mkdir(parents=True, exist_ok=True)
    write_state(phase="error", message=message, percent=None)
    return 1


def _open_esp(env, device: str, write: bool):
    """Open the boot partition. Returns (folder, close) or None.

    The system may already have it mounted; a second mount of the same partition
    fails when one is read-only and the other is not, so an existing mount is used.
    """
    existing = env.mounted_at(device)
    if existing:
        folder, readonly = Path(existing[0]), existing[1]
        if not (write and readonly):
            return folder, lambda: None
        if env.run(["mount", "-o", "remount,rw", str(folder)], capture_output=True).returncode == 0:
            return folder, lambda: env.run(["mount", "-o", "remount,ro", str(folder)], capture_output=True)
        log.warning("The boot partition %s (mounted at %s) could not be made writable", device, folder)
        return None
    if env.mounter.mount(device, ESP_MOUNT, not write):
        return ESP_MOUNT, lambda: env.mounter.unmount(ESP_MOUNT)
    log.warning("The boot partition %s could not be opened: %s", device,
                getattr(env.mounter, "error", "") or "mount failed")
    return None


def install(env, cfg: Config, build: dict) -> int:
    found = _look(env, cfg, build)
    write_state(**_public(found))
    if not found["can_install"]:
        return _fail(found["reason"] or found["message"] or "There is no newer version to install.")
    release, slots, booted = found["release"], found["slots"], found["booted"]
    version, names = release.version, asset_names(release.version)
    root_file, uki_file = UPDATE_DIR / names["root"], UPDATE_DIR / names["uki"]

    try:
        shutil.rmtree(UPDATE_DIR, ignore_errors=True)
        write_state(phase="downloading", percent=0, message=f"Downloading {version}")
        event(f"Update to {version}: downloading")
        sums_file = UPDATE_DIR / names["sums"]
        env.download(release.assets[names["sums"]], sums_file)
        sums = parse_sha256sums(sums_file.read_text(errors="replace"))
        env.download(release.assets[names["uki"]], uki_file)
        last = [-1]

        def progress(done: int, total: int) -> None:
            pct = int(done * 100 / total) if total else 0
            if pct != last[0]:
                last[0] = pct
                write_state(percent=pct)

        env.download(release.assets[names["root"]], root_file, progress)
    except (OSError, ValueError, KeyError) as e:
        return _fail(f"The download failed ({e}). Nothing was changed.")

    write_state(phase="verifying", percent=None, message="Checking the download")
    event(f"Update to {version}: checking the download")
    for path in (uki_file, root_file):
        if sums.get(path.name) != sha256_file(path):
            return _fail("The download did not match its checksum. Nothing was changed.")

    write_state(phase="writing", message=f"Installing {version} into the spare slot")
    event(f"Update to {version}: writing it into the spare slot")
    opened = _open_esp(env, slots.esp, write=True)
    if opened is None:
        return _fail("The boot partition could not be opened. Nothing was changed.")
    esp_dir, close_esp = opened
    try:
        prune_ukis(esp_dir, booted)             # only the running version can be started from here on
        os.sync()
        write = env.run(["bash", "-c", f"set -o pipefail; zstd -dc '{root_file}' | "
                                      f"dd of={slots.inactive} bs=4M conv=fsync status=none"])
        if write.returncode != 0:
            return _fail("Writing the new system failed. The running system is untouched.")
        if env.run(["fsck.erofs", slots.inactive], capture_output=True).returncode != 0:
            return _fail("The new system did not pass its check after writing. The running system is untouched.")
        label = env.run(["sfdisk", "--no-reread", "--part-label", slots.disk, str(slots.inactive_number),
                         ROOT_LABEL_PREFIX + version], capture_output=True)
        if label.returncode != 0:
            return _fail("The spare slot could not be labelled. The running system is untouched.")
        install_uki(esp_dir, uki_file, version)
        os.sync()
    except OSError as e:
        return _fail(f"Installing failed ({e}). The running system is untouched.")
    finally:
        close_esp()

    shutil.rmtree(UPDATE_DIR, ignore_errors=True)
    write_state(phase="restarting", message=f"Restarting into {version}", percent=None)
    event(f"Update to {version} installed; restarting")
    env.run(["systemctl", "reboot"])
    return 0


def bless(env) -> int:
    """At every start: accept a new version once the box is healthy, or restart to fall back."""
    booted = booted_version(env.cmdline())
    esp = find_esp(env.lsblk())
    if not booted or not esp:
        return 0
    opened = _open_esp(env, esp, write=False)
    if opened is None:
        write_json_atomic(BOOT_STATE, {"booted": booted, "accepted": None, "failed": None})
        return 0
    esp_dir, close_esp = opened
    try:
        trial = on_trial(esp_dir, booted)
        failed = failed_versions(esp_dir)
    finally:
        close_esp()
    boot = {"booted": booted, "accepted": None if trial else booted, "failed": failed[-1] if failed else None}
    write_json_atomic(BOOT_STATE, boot)
    if not trial:
        return 0

    event(f"Version {booted} is on trial; waiting for the box to be healthy")
    waited = 0
    while not env.healthy():
        if waited >= HEALTH_WAIT_S:
            event(f"Version {booted} is not healthy after {HEALTH_WAIT_S}s; restarting to fall back", "error")
            env.run(["systemctl", "reboot"])
            return 1
        env.sleep(5)
        waited += 5
    opened = _open_esp(env, esp, write=True)
    if opened is None:
        event(f"Version {booted} is healthy but could not be marked as accepted", "error")
        return 1
    esp_dir, close_esp = opened
    try:
        bless_uki(esp_dir, booted)
        os.sync()
    finally:
        close_esp()
    write_json_atomic(BOOT_STATE, {**boot, "accepted": booted})
    event(f"Version {booted} accepted")
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    argv = sys.argv[1:] if argv is None else argv
    command = argv[0] if argv else "check"
    env, build = Env(), read_build_info()
    if command == "bless":
        return bless(env)
    cfg = load_saved(SAVED_CONFIG).config
    if command == "install":
        return install(env, cfg, build)
    return check(env, cfg, build)


if __name__ == "__main__":
    raise SystemExit(main())
