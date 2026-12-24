"""Self-update: `python3 -m ezcam.update check|install|bless`.

The drive has two system slots. An update is written to the slot that is not
running, and its boot file gets a try counter. A new version is accepted only
after the box is healthy; otherwise the boot loader goes back to the old one.
"""
from __future__ import annotations

import fcntl
import hashlib
import http.client
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import ssl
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

DEFAULT_REPO = "GoldenCracker97/EZ-CAM-OS"
BUILD_INFO = Path("/usr/lib/ezcam/build.json")
UPDATE_STATE = RUN_DIR / "update.json"
BOOT_STATE = RUN_DIR / "update-boot.json"      # written once per start by `bless`
UPDATE_DIR = SAVED_CONFIG.parent / "update"
# Kept outside UPDATE_DIR (emptied by every install): what `bless` must finish after going back.
GOING_BACK = SAVED_CONFIG.parent / "going-back.json"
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
NET_ERRORS = (OSError, ValueError, http.client.HTTPException)      # what a failed or odd download raises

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
    inactive_label: str | None = None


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
        return Slots(disk["name"], esp["name"], active["name"], inactive["name"], number, inactive.get("partlabel"))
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


def busy(state: dict, alive=lambda pid: Path(f"/proc/{pid}").exists()) -> bool:
    """An install is running. Not when its program is gone (killed): its last step would stay on the
    page, and no new try would be possible, until the box restarts."""
    phase, pid = state.get("phase"), state.get("pid")
    return phase == "restarting" or (phase in BUSY_PHASES and (pid is None or alive(pid)))


def write_state(**changes) -> dict:
    state = read_state()
    state.update(changes)
    write_json_atomic(UPDATE_STATE, state)
    return state


# ---------- the real world (tests pass a fake with the same methods) ----------

PAGE_URL = "https://127.0.0.1:443/api/status"      # this box's own status page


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
                           capture_output=True, text=True, errors="replace", timeout=15)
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
                               capture_output=True, text=True, errors="replace", timeout=15)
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
        """The status page answers (a password prompt or a lockout counts) and the stream server's
        API is up. The page is HTTPS with the box's own certificate, so this local check doesn't
        verify it (port 80 only redirects, and following that failed on the certificate)."""
        try:
            urllib.request.urlopen(PAGE_URL, timeout=5, context=ssl._create_unverified_context()).close()
        except urllib.error.HTTPError as e:
            if e.code not in (401, 429):
                return False
        except (OSError, http.client.HTTPException):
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
    except NET_ERRORS as e:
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
    if busy(read_state()):
        return 0                             # an install is running: leave its progress alone
    found = _look(env, cfg, build)
    booted = found["booted"]
    news = {**_public(found), "phase": "idle", "percent": None, "previous": previous_on_box(env, booted),
            "older": older_releases(env, cfg, build, booted)}
    if not busy(read_state()):               # one may have begun meanwhile
        write_state(**news)
    return 0 if found["latest"] else 1


def _fail(message: str) -> int:
    event(f"Update stopped: {message}", "error")
    shutil.rmtree(UPDATE_DIR, ignore_errors=True)
    UPDATE_DIR.mkdir(parents=True, exist_ok=True)
    write_state(phase="error", message=message, percent=None)
    return 1


def _esp_turn(env, limit_s: float = 300):
    """Wait until no other program of the box has the boot partition open (an install writes for
    minutes). Returns the held lock file, or None when it stays busy."""
    path = ESP_MOUNT.with_name("esp.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    lock, end = open(path, "w"), time.monotonic() + limit_s
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return lock
        except BlockingIOError:
            if time.monotonic() >= end:
                lock.close()
                return None
            env.sleep(1)


def _open_esp(env, device: str, write: bool):
    """Open the boot partition, one program at a time: the look for updates closed it while a new
    version was being accepted, which then failed. Returns (folder, close) or None."""
    lock = _esp_turn(env)
    if lock is None:
        log.warning("The boot partition %s is in use by another program", device)
        return None
    opened = None
    try:
        opened = _mount_esp(env, device, write)
    finally:
        if opened is None:
            lock.close()
    if opened is None:
        return None
    folder, close_it = opened

    def close():
        try:
            close_it()
        finally:
            lock.close()
    return folder, close


def _mount_esp(env, device: str, write: bool):
    """Returns (folder, close) or None.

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
    now = read_state()
    if now.get("phase") != "restarting" and busy(now):
        return 1                             # going back to another version is running
    found = _look(env, cfg, build)
    write_state(**_public(found))
    if not found["can_install"]:
        return _fail(found["reason"] or found["message"] or "There is no newer version to install.")
    release, slots, booted = found["release"], found["slots"], found["booted"]
    if not _download_and_write(env, release, slots, booted, f"Update to {release.version}"):
        return 1
    version = release.version
    write_state(phase="restarting", message=f"Restarting into {version}", percent=None)
    event(f"Update to {version} installed; restarting")
    env.run(["systemctl", "reboot"])
    return 0


def _download_and_write(env, release: Release, slots: Slots, booted: str, what: str) -> bool:
    """Download a release, check it, and write it into the spare slot with its boot file (on
    trial). The running version is never touched. False (after _fail) when anything goes wrong."""
    version, names = release.version, asset_names(release.version)
    root_file, uki_file = UPDATE_DIR / names["root"], UPDATE_DIR / names["uki"]

    try:
        shutil.rmtree(UPDATE_DIR, ignore_errors=True)
        write_state(phase="downloading", percent=0, message=f"Downloading {version}", pid=os.getpid())
        event(f"{what}: downloading")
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
    except (*NET_ERRORS, KeyError) as e:
        _fail(f"The download failed ({e}). Nothing was changed.")
        return False

    write_state(phase="verifying", percent=None, message="Checking the download")
    event(f"{what}: checking the download")
    for path in (uki_file, root_file):
        if sums.get(path.name) != sha256_file(path):
            _fail("The download did not match its checksum. Nothing was changed.")
            return False

    write_state(phase="writing", message=f"Installing {version} into the spare slot")
    event(f"{what}: writing it into the spare slot")
    opened = _open_esp(env, slots.esp, write=True)
    if opened is None:
        _fail("The boot partition could not be opened. Nothing was changed.")
        return False
    esp_dir, close_esp = opened
    try:
        prune_ukis(esp_dir, booted)             # only the running version can be started from here on
        os.sync()
        write = env.run(["bash", "-c", f"set -o pipefail; zstd -dc '{root_file}' | "
                                      f"dd of={slots.inactive} bs=4M conv=fsync status=none"])
        if write.returncode != 0:
            _fail("Writing the new system failed. The running system is untouched.")
            return False
        if env.run(["fsck.erofs", slots.inactive], capture_output=True).returncode != 0:
            _fail("The new system did not pass its check after writing. The running system is untouched.")
            return False
        label = env.run(["sfdisk", "--no-reread", "--part-label", slots.disk, str(slots.inactive_number),
                         ROOT_LABEL_PREFIX + version], capture_output=True)
        if label.returncode != 0:
            _fail("The spare slot could not be labelled. The running system is untouched.")
            return False
        install_uki(esp_dir, uki_file, version)
        os.sync()
    except OSError as e:
        _fail(f"Installing failed ({e}). The running system is untouched.")
        return False
    finally:
        close_esp()
    shutil.rmtree(UPDATE_DIR, ignore_errors=True)
    return True


# ---------- going back to an older version ----------

def previous_on_box(env, booted: str | None) -> str | None:
    """The version in the spare slot, when its boot file is still on the ESP and it has not
    failed: going back to it needs no download."""
    slots = find_slots(env.lsblk(), booted)
    if slots is None or not (slots.inactive_label or "").startswith(ROOT_LABEL_PREFIX):
        return None
    version = slots.inactive_label[len(ROOT_LABEL_PREFIX):]
    if not valid_version(version) or version == booted:
        return None
    opened = _open_esp(env, slots.esp, write=False)
    if opened is None:
        return None
    esp_dir, close_esp = opened
    try:
        ok = any(u.version == version and u.tries_left != 0 for u in list_ukis(esp_dir))
    finally:
        close_esp()
    return version if ok else None


def older_releases(env, cfg: Config, build: dict, booted: str | None, limit: int = 10) -> list[str]:
    """Releases older than the running one that have their update files, newest first."""
    now = _release_key(booted or "")
    if now is None:
        return []
    try:
        data = env.fetch_json(api_base(cfg, build) + "/releases?per_page=30")
    except NET_ERRORS as e:
        log.warning("Could not list older releases: %s", e)
        return []
    found = []
    for item in data if isinstance(data, list) else []:
        r = parse_release(item)
        key = _release_key(r.version) if r else None
        if key is not None and key < now and valid_version(r.version) and not missing_assets(r):
            found.append((key, r.version))
    return [v for _, v in sorted(found, reverse=True)[:limit]]


def _start_older_next(env, esp: str, version: str, booted: str) -> bool:
    """Boot-file names that every version since v0.1.3 understands (so no newer code is needed
    on the older side): the older version on trial (+2 tries) and the running one marked failed
    (+0-1), so the boot loader starts the older one first. If it uses up its tries, both are
    failed and the newest, this one, starts again; its bless accepts it once more."""
    opened = _open_esp(env, esp, write=True)
    if opened is None:
        return False
    esp_dir, close_esp = opened
    try:
        ukis = list_ukis(esp_dir)
        older = next((u for u in ukis if u.version == version), None)
        current = next((u for u in ukis if u.version == booted), None)
        if older is None or current is None:
            return False
        if older.tries_left is None:
            os.replace(older.path, older.path.with_name(f"ezcam_{version}+{TRIES}.efi"))
            os.sync()       # one at a time: a power cut may lose a file whose new name isn't written yet
        os.replace(current.path, current.path.with_name(f"ezcam_{booted}+0-1.efi"))
        os.sync()
        return True
    except OSError as e:
        log.warning("The boot files could not be renamed: %s", e)
        return False
    finally:
        close_esp()


def go_back(env, cfg: Config, build: dict, version: str) -> int:
    """Start an older version on trial; it takes over only when it proves healthy, else the box
    comes back to the running version by itself (see _start_older_next)."""
    booted = booted_version(env.cmdline())
    if busy(read_state()):
        return 1                             # an update is being installed: leave it alone
    if not valid_version(version) or not booted or version == booted:
        return _fail(f"{version} can't be gone back to from here.")
    if _on_trial_now(booted):
        return _fail(ON_TRIAL)
    slots = find_slots(env.lsblk(), booted)
    if slots is None:
        return _fail(NEEDS_STICK)
    what = f"Going back to {version}"
    if version != previous_on_box(env, booted):
        now, then = _release_key(booted), _release_key(version)
        if now is None or then is None or then >= now:
            return _fail(f"{version} is not older than the running version.")
        try:
            release = parse_release(env.fetch_json(api_base(cfg, build) + f"/releases/tags/{version}"))
        except NET_ERRORS:
            release = None
        if release is None or release.version != version:
            return _fail(f"Release {version} could not be found.")
        if missing_assets(release):
            return _fail(f"Release {version} has no update files, so it can only be installed from a USB stick.")
        if not _download_and_write(env, release, slots, booted, what):
            return 1
    if not _start_older_next(env, slots.esp, version, booted):
        return _fail(f"{version} could not be chosen for the next start. The running system is untouched.")
    write_json_atomic(GOING_BACK, {"target": version, "from": booted})
    write_state(phase="restarting", message=f"Restarting into {version}", percent=None)
    event(f"{what}; restarting")
    env.run(["systemctl", "reboot"])
    return 0


def bless(env) -> int:
    """At every start: accept a new version once the box is healthy, or restart to fall back."""
    if not busy(read_state()):
        shutil.rmtree(UPDATE_DIR, ignore_errors=True)     # a power cut left half a download (600 MB)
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
    note = read_json(GOING_BACK, {})
    target = note.get("target") if isinstance(note, dict) else None
    going_back = target == booted
    if target and not going_back:
        # The one-shot start of the older version did not come up healthy: the box is back here.
        event(f"Going back to {target} did not work; still on {booted}", "error")
        GOING_BACK.unlink(missing_ok=True)
    boot = {"booted": booted, "accepted": None if (trial or going_back) else booted,
            "failed": failed[-1] if failed else None}
    write_json_atomic(BOOT_STATE, boot)
    if not (trial or going_back):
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
    for _ in range(4):
        opened = _open_esp(env, esp, write=True)
        if opened is not None:
            break
        env.sleep(5)
    if opened is None:
        event(f"Version {booted} is healthy but could not be marked as accepted", "error")
        return 1
    esp_dir, close_esp = opened
    try:
        bless_uki(esp_dir, booted)
        if going_back:
            os.sync()                            # its new name is written before the other one goes
            prune_ukis(esp_dir, booted)          # normal starts boot the older version from now on
        os.sync()
    finally:
        close_esp()
    write_json_atomic(BOOT_STATE, {**boot, "accepted": booted})
    if going_back:
        GOING_BACK.unlink(missing_ok=True)
        event(f"Went back to {booted}; it is now the version that starts")
    else:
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
    if command not in ("install", "go-back"):
        return check(env, cfg, build)
    try:
        return install(env, cfg, build) if command == "install" else go_back(env, cfg, build, *argv[1:2])
    except Exception as e:                       # noqa: BLE001 - never leave the page on a step that isn't running
        log.exception("The update stopped")
        return _fail(f"Something went wrong ({e}). The running system is untouched.")


if __name__ == "__main__":
    raise SystemExit(main())
