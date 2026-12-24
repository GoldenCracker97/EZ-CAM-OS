"""The box's firewall: everything coming in is dropped except what the box serves right now.

The rules are made from the saved settings (which stream ports, SSH or not) and whether the
setup hotspot runs. They are checked with `nft -c` before loading; if that fails the previous
rules stay, so the box never ends up with no firewall or with everything blocked.
Outgoing traffic is not restricted (updates, Twitch, Streamlabs, time).
"""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from .config import Config, load_saved
from .events import event
from .mediamtx import stream_protocols
from .paths import RUN_DIR, SAVED_CONFIG

RULES_FILE = RUN_DIR / "firewall.nft"


def _set(ports) -> str:
    ports = sorted(set(ports))
    return str(ports[0]) if len(ports) == 1 else "{ " + ", ".join(map(str, ports)) + " }"


def open_ports(cfg: Config, hotspot: bool) -> tuple[set[int], set[int]]:
    """(tcp, udp) ports the box serves with these settings."""
    tcp = {80, 443}                             # status page (HTTP redirect + HTTPS)
    udp = {68, 546, 5353, 8189}                 # DHCP/DHCPv6 client, mDNS, the preview's picture
    protocols = stream_protocols(cfg)
    if "rtsp" in protocols:
        if cfg.stream_encryption:
            tcp.add(8322); udp |= {8004, 8005}
        else:
            tcp.add(8554); udp |= {8000, 8001}
    if "srt" in protocols:
        udp.add(8890)
    if cfg.ssh_enabled:
        tcp.add(22)
    if hotspot:                                 # phones joining the setup hotspot need DHCP and DNS
        udp |= {53, 67}; tcp.add(53)
    return tcp, udp


def render_rules(cfg: Config, hotspot: bool) -> str:
    tcp, udp = open_ports(cfg, hotspot)
    return (
        "table inet ezcam\n"
        "delete table inet ezcam\n"             # replace the whole table in one go
        "table inet ezcam {\n"
        "  chain input {\n"
        "    type filter hook input priority filter; policy drop;\n"
        '    iif "lo" accept\n'
        "    ct state established,related accept\n"
        "    ct state invalid drop\n"
        "    meta l4proto icmp accept\n"
        "    meta l4proto ipv6-icmp accept\n"
        "    ip protocol igmp accept\n"             # keeps multicast (ezcam.local) coming on snooping switches
        f"    tcp dport {_set(tcp)} accept\n"
        f"    udp dport {_set(udp)} accept\n"
        "  }\n"
        "  chain forward {\n"
        "    type filter hook forward priority filter; policy drop;\n"
        "  }\n"
        "}\n"
    )


def apply_rules(text: str, run=subprocess.run, path: Path = RULES_FILE) -> bool:
    """Check, then load. On any failure the rules already loaded stay as they are."""
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        check = run(["nft", "-c", "-f", str(path)], capture_output=True, text=True, errors="replace", timeout=30)
        if check.returncode != 0:
            event(f"Firewall rules were not loaded ({(check.stderr or '').strip()[:200]}); the previous rules stay",
                  "error")
            return False
        load = run(["nft", "-f", str(path)], capture_output=True, text=True, errors="replace", timeout=30)
        if load.returncode != 0:
            event(f"Firewall rules did not load ({(load.stderr or '').strip()[:200]}); the previous rules stay", "error")
            return False
    except (OSError, subprocess.SubprocessError) as e:
        event(f"Firewall rules were not loaded ({e}); the previous rules stay", "error")
        return False
    return True


def hotspot_running(run=subprocess.run) -> bool:
    from .network import parse_hotspot_active
    try:
        out = run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"],
                  capture_output=True, text=True, errors="replace", timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return parse_hotspot_active(out)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    cfg = load_saved(SAVED_CONFIG).config
    hotspot = hotspot_running()
    if not apply_rules(render_rules(cfg, hotspot)):
        return 1
    tcp, udp = open_ports(cfg, hotspot)
    event(f"Firewall: open TCP {sorted(tcp)}, UDP {sorted(udp)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
