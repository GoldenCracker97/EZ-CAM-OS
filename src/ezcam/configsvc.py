"""Config service: `python3 -m ezcam.configsvc boot|scan`.

boot: at startup, read a config stick (or the saved settings) and apply everything.
scan: when a USB drive or SD card is plugged in, apply only what changed.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time

from .events import event
from .network import make_hotspot_password
from .apply import ALL_ACTIONS, actions_for, run_actions
from .config import load_saved, parse
from .configsource import (SystemMounter, apply_stick_text, blank_stick, is_blank, list_config_volumes, scan_sticks,
                           sd_card_disks)
from .paths import CONFIG_STATE, SAVED_CONFIG, USB_MOUNT_DIR
from .state import write_json_atomic

log = logging.getLogger("ezcam.configsvc")


DATA_WARNING = ("The data partition isn't mounted, so settings can't be saved on the box "
                "and will be lost at the next restart. Reinstalling may fix this.")


def data_mounted() -> bool:
    return os.path.ismount(SAVED_CONFIG.parent)


def read_lsblk() -> dict:
    try:
        r = subprocess.run(["lsblk", "-J", "-p", "-o", "NAME,TRAN,FSTYPE,LABEL,TYPE"],
                           capture_output=True, text=True, errors="replace", timeout=10)
        return json.loads(r.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {}


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    argv = sys.argv[1:] if argv is None else argv
    mode = argv[0] if argv else "boot"
    new_hotspot_password = False
    volumes = list_config_volumes(read_lsblk(), sd_card_disks())
    found, scan_warnings = scan_sticks(volumes, SystemMounter(), USB_MOUNT_DIR)

    if found is not None and is_blank(found.text):
        log.info("The settings file on %s is blank: the box keeps its settings", found.label or found.device)
        found = None

    if found is not None:
        result = apply_stick_text(found.text, SAVED_CONFIG)
        cfg, warnings, changed = result.config, scan_warnings + result.warnings, result.changed
        state = {"source": "usb", "stick_device": found.device, "stick_label": found.label}
        name = found.label or found.device
        event(f"Settings read from {name} ({found.device}); changed: " + (", ".join(sorted(changed)) or "nothing"))
        # Once the box keeps the settings itself, the stick's copy (with the WiFi password) goes:
        # it is replaced by the blank template. Not when the box couldn't keep them, and not when
        # the file is already blank.
        kept = data_mounted() and SAVED_CONFIG.exists() and not any("could not be saved" in w for w in result.warnings)
        if kept and parse(found.text).present:
            own = SAVED_CONFIG.parent / "hotspot-password"
            had_own = own.exists()
            if blank_stick(found.device, SystemMounter(), USB_MOUNT_DIR,
                           hotspot_password=make_hotspot_password(cfg, own)):
                new_hotspot_password = not had_own and own.exists()
                event(f"The settings file on {name} was replaced by a blank one, so no passwords stay on it")
            else:
                if not had_own:
                    own.unlink(missing_ok=True)      # nobody could read it: keep the shared one for now
                warnings.append(f"The settings file on {name} couldn't be blanked (is the stick write-protected?); "
                                "it still holds your WiFi password")
    elif mode == "scan":
        log.info("No filled-in settings file on the plugged-in drive; nothing changed")
        return 0
    else:
        loaded = load_saved(SAVED_CONFIG) if SAVED_CONFIG.exists() else parse("")
        cfg, warnings, changed = loaded.config, list(loaded.warnings), set()
        if not SAVED_CONFIG.exists():
            warnings.insert(0, "No settings yet: plug in a USB stick or SD card with ezcam.conf on it")
        state = {"source": "saved" if SAVED_CONFIG.exists() else "default",
                 "stick_device": None, "stick_label": None}

    if not data_mounted():
        warnings.insert(0, DATA_WARNING)
    state.update(warnings=warnings, applied_at=time.time())
    write_json_atomic(CONFIG_STATE, state)
    for w in warnings:
        log.warning("%s", w)
    if mode == "boot" and cfg.test_camera:
        # Only for the VM test: the kernel's virtual camera, video capture only.
        subprocess.run(["modprobe", "vivid", "n_devs=1", "node_types=0x1"], capture_output=True)
    actions = ALL_ACTIONS if mode == "boot" else actions_for(changed)
    if new_hotspot_password and "network" not in actions:
        actions = ["network", *actions]              # the hotspot gets it now, not at the next start
    if actions:
        run_actions(actions, cfg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
