"""Hotspot service: `python3 -m ezcam.netwatch`."""
from __future__ import annotations

import logging
import os
import subprocess
import time
from pathlib import Path

from .alive import ping
from .events import event
from .config import load_saved
from .network import (
    HOTSPOT_ID,
    HOTSPOT_PASSWORD_FILE,
    HotspotController,
    WIFI_ID,
    count_stations,
    make_hotspot_password,
    own_password,
    parse_connected,
    parse_hotspot_active,
    render_hotspot_keyfile,
    sync_connections,
    wifi_interface,
    write_keyfile,
)
from .paths import NM_RUNTIME_DIR, SAVED_CONFIG

log = logging.getLogger("ezcam.netwatch")
INTERVAL_S = 5


def _out(args: list[str]) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def link_event(was: bool | None, now: bool) -> tuple[str, str] | None:
    """The timeline line for a change in the network link, if there is one to report."""
    if was == now or (was is None and not now):
        return None
    return ("Network connected", "info") if now else ("Network connection lost", "warning")


def own_hotspot_password(cfg, path: Path = HOTSPOT_PASSWORD_FILE, nm_dir: Path = NM_RUNTIME_DIR,
                         run=subprocess.run, is_mount=os.path.ismount) -> None:
    """Once the box is on a network its status page can show a password, so from then on the setup
    hotspot uses the box's own instead of the shared one."""
    if cfg.setup_hotspot_password or own_password(path) or not is_mount(Path(path).parent):
        return
    pw = make_hotspot_password(cfg, path)
    if own_password(path) and write_keyfile(Path(nm_dir) / f"{HOTSPOT_ID}.nmconnection",
                                             render_hotspot_keyfile(cfg, pw)):
        run(["nmcli", "connection", "reload"])
        event("The setup hotspot now has this box's own password: see Settings, Passwords on the status page")


DEVICES = ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"]
FIREWALL = ["systemctl", "--no-block", "restart", "ezcam-firewall.service"]


class NetWatch:
    """Looks at the network every few seconds: starts and stops the setup hotspot, keeps the
    firewall in step with it, and puts changes on the timeline."""

    def __init__(self, out=_out, run=subprocess.run, clock=time.monotonic):
        self.out, self.run, self.clock = out, run, clock
        self.ctl = HotspotController()
        self.linked: bool | None = None
        self.firewall_hotspot: bool | None = None
        self.said_no_wifi = False

    def step(self) -> None:
        devices = self.out(DEVICES)
        if not devices.strip():
            return                       # NetworkManager isn't answering, which says nothing about the network
        hotspot = parse_hotspot_active(devices)
        if hotspot != self.firewall_hotspot:         # the hotspot needs DHCP and DNS let in; normal WiFi doesn't
            self.run(FIREWALL)
            self.firewall_hotspot = hotspot
        iface = wifi_interface(devices)
        clients = count_stations(self.out(["iw", "dev", iface, "station", "dump"])) if (hotspot and iface) else 0
        cfg = load_saved(SAVED_CONFIG).config
        configured = bool(cfg.wifi_ssid)
        connected = parse_connected(devices)
        if connected:
            own_hotspot_password(cfg)
            self.said_no_wifi = False
        change = link_event(self.linked, connected)
        self.linked = connected
        if change:
            event(*change)
        action = self.ctl.decide(self.clock(), connected, hotspot, configured, clients)
        if action == "start_hotspot" and iface is None:
            if not self.said_no_wifi:
                event("No network, and this box has no WiFi for the setup hotspot: plug in a network cable", "warning")
                self.said_no_wifi = True
        elif action == "start_hotspot":
            event("No network: starting the EZCam-Setup hotspot", "warning")
            self.run(["nmcli", "--wait", "15", "connection", "up", HOTSPOT_ID])
            self.run(FIREWALL)
            self.firewall_hotspot = True
        elif action == "stop_hotspot":
            event("Stopping the setup hotspot")
            self.run(["nmcli", "connection", "down", HOTSPOT_ID])
            if configured:
                self.run(["nmcli", "--wait", "0", "connection", "up", WIFI_ID])


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    sync_connections(_out(DEVICES), bool(load_saved(SAVED_CONFIG).config.wifi_ssid))
    watch = NetWatch()
    while True:
        ping()                                       # WatchdogSec in the unit: restarted when it hangs
        watch.step()
        time.sleep(INTERVAL_S)


if __name__ == "__main__":
    raise SystemExit(main())
