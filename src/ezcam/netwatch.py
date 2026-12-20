"""Hotspot service: `python3 -m ezcam.netwatch`."""
from __future__ import annotations

import logging
import subprocess
import time

from .config import load_saved
from .network import (
    HOTSPOT_ID,
    WIFI_ID,
    HotspotController,
    count_stations,
    parse_connected,
    parse_hotspot_active,
    sync_connections,
    wifi_interface,
)
from .paths import SAVED_CONFIG

log = logging.getLogger("ezcam.netwatch")
INTERVAL_S = 5


def _out(args: list[str]) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    ctl = HotspotController()
    sync_connections(_out(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"]),
                     bool(load_saved(SAVED_CONFIG).config.wifi_ssid))
    while True:
        devices = _out(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"])
        hotspot = parse_hotspot_active(devices)
        iface = wifi_interface(devices)
        clients = count_stations(_out(["iw", "dev", iface, "station", "dump"])) if (hotspot and iface) else 0
        configured = bool(load_saved(SAVED_CONFIG).config.wifi_ssid)
        action = ctl.decide(time.monotonic(), parse_connected(devices), hotspot, configured, clients)
        if action == "start_hotspot":
            log.info("No network: starting the EZCam-Setup hotspot")
            subprocess.run(["nmcli", "--wait", "15", "connection", "up", HOTSPOT_ID])
        elif action == "stop_hotspot":
            log.info("Stopping the setup hotspot")
            subprocess.run(["nmcli", "connection", "down", HOTSPOT_ID])
            if configured:
                subprocess.run(["nmcli", "--wait", "0", "connection", "up", WIFI_ID])
        time.sleep(INTERVAL_S)


if __name__ == "__main__":
    raise SystemExit(main())
