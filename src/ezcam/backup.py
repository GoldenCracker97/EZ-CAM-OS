"""Settings backup and restore. A backup never holds a password, key or token: restoring one keeps
the box's own, and a fresh box asks for them as usual."""
from __future__ import annotations

import dataclasses
import io
import json
import time
import zipfile
from pathlib import Path

from .config import KEYS, OWNER_ONLY_KEYS, Config, load_saved, parse, split_lines, to_text

SECRET_KEYS = ("wifi_password", "web_password", "stream_password", "ssh_password", "setup_hotspot_password",
               "twitch_stream_key", "twitch_client_secret", "streamlabs_token")
# Never taken from a backup: passwords (it has none), what only the owner's file may set, and the
# WiFi, whose name is no use without its password: a wrong one would take the box off the network.
KEPT_KEYS = {*SECRET_KEYS, *OWNER_ONLY_KEYS, "wifi_ssid", "wifi_country", "wifi_band", "wifi_security"}
OVERLAY_NAMES = ("logo.png", "brb.png", "brb.jpg")
MAX_BYTES = 20 * 1024 * 1024
FORMAT = 1


class BackupError(ValueError):
    pass


@dataclasses.dataclass
class Backup:
    settings_text: str
    camera_controls: dict | None
    overlays: dict
    info: dict


def without_secrets(cfg: Config) -> Config:
    return dataclasses.replace(cfg, **{k: "" for k in SECRET_KEYS})


def make_backup(saved_config: Path, camera_controls: Path, overlays_dir: Path, version: str,
                now: float | None = None) -> bytes:
    cfg = without_secrets(load_saved(saved_config).config)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("backup.json", json.dumps({"kind": "ezcam-backup", "format": FORMAT, "version": version,
                                              "made": time.strftime("%Y-%m-%dT%H:%M:%S%z",
                                                                    time.localtime(now or time.time())),
                                              "note": "Holds no passwords, keys or tokens."}, indent=2))
        z.writestr("ezcam.conf", to_text(cfg))
        try:
            z.writestr("camera-controls.json", Path(camera_controls).read_bytes())
        except OSError:
            pass
        for name in OVERLAY_NAMES:
            p = Path(overlays_dir) / name
            if p.is_file():
                z.write(p, f"overlays/{name}")
    return buf.getvalue()


def merge_backup(text: str, current: Config) -> Config:
    """This box's settings with the backup's put in. Settings the backup doesn't mention (it is from
    an older version) stay; ones this box doesn't know are ignored; bad values refuse the lot."""
    given = {}
    for line in split_lines(text):
        key = line.split("=", 1)[0].strip().lower()
        if "=" in line and key in KEYS and key not in KEPT_KEYS:
            given[key] = line
    lines = split_lines(to_text(current))
    out = [given.pop(line.split("=", 1)[0].strip(), line) if "=" in line and not line.startswith("#") else line
           for line in lines]
    merged = parse("\n".join([*out, *given.values()]) + "\n")
    before = parse(to_text(current)).warnings
    bad = [w for w in merged.warnings if w not in before]
    if bad:
        raise BackupError("This backup has settings this box can't use: " + "; ".join(w.split(";")[0] for w in bad))
    return dataclasses.replace(merged.config, **{k: getattr(current, k) for k in KEPT_KEYS})


def read_backup(data: bytes) -> Backup:
    """Check a backup file; refuses anything that isn't one, or has settings the box can't use."""
    not_ours = BackupError("This file isn't an EZCam backup.")
    if len(data) > MAX_BYTES:
        raise BackupError("This file is too big to be an EZCam backup.")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        names = set(z.namelist())
        allowed = {"backup.json", "ezcam.conf", "camera-controls.json"} | {f"overlays/{n}" for n in OVERLAY_NAMES}
        if names - allowed or sum(i.file_size for i in z.infolist()) > MAX_BYTES:
            raise not_ours
        info = json.loads(z.read("backup.json"))
        if not isinstance(info, dict) or info.get("kind") != "ezcam-backup":
            raise not_ours
        if "ezcam.conf" not in names:
            raise BackupError("This backup has no settings in it.")
        text = z.read("ezcam.conf").decode("utf-8")
        controls = None
        if "camera-controls.json" in names:
            controls = json.loads(z.read("camera-controls.json"))
            if not isinstance(controls, dict):
                raise not_ours
        overlays = {n: z.read(f"overlays/{n}") for n in OVERLAY_NAMES if f"overlays/{n}" in names}
    except BackupError:
        raise
    except Exception as e:                             # damaged or locked zip files fail in many ways
        raise not_ours from e
    merge_backup(text, Config())                       # bad values: refused before anything else
    return Backup(text, controls, overlays, info)
