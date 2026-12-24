"""WiFi, hostname and setup-hotspot handling through NetworkManager."""
from __future__ import annotations

import os
import subprocess
import uuid
from pathlib import Path
from typing import Literal

from .config import OLD_HOTSPOT_DEFAULT, Config, make_password
from .paths import NM_RUNTIME_DIR, SAVED_CONFIG
from .state import write_bytes_atomic

WIFI_ID = "ezcam-wifi"
HOTSPOT_ID = "ezcam-hotspot"
HOTSPOT_SSID = "EZCam-Setup"
HOTSPOT_ADDRESS = "10.42.0.1"


def _kf_escape(value: str) -> str:
    """Escape a value for a GLib key file (NetworkManager keyfile)."""
    s = value.replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t").replace("\r", "\\r")
    lead = len(s) - len(s.lstrip(" "))
    s = "\\s" * lead + s[lead:]
    trail = len(s) - len(s.rstrip(" "))
    if trail:
        s = s[: len(s) - trail] + "\\s" * trail
    return s


def _kf_ssid(name: str) -> str:
    """A WiFi name as the numbers of its bytes, which NetworkManager also reads. As text it takes
    "12;34;" for such a list and drops backslashes before semicolons."""
    return "".join(f"{b};" for b in name.encode())


def _uuid(name: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{name}.ezcam"))


def render_wifi_keyfile(cfg: Config) -> str:
    text = (
        "[connection]\n"
        f"id={WIFI_ID}\n"
        f"uuid={_uuid(WIFI_ID)}\n"
        "type=wifi\n"
        "autoconnect=true\n"
        "autoconnect-retries=0\n"
        "\n"
        "[wifi]\n"
        "mode=infrastructure\n"
        f"ssid={_kf_ssid(cfg.wifi_ssid)}\n"
        + {"5": "band=a\n", "2.4": "band=bg\n"}.get(cfg.wifi_band, "")      # auto: either band
        + "\n"
    )
    if cfg.wifi_password:
        mgmt = "sae" if cfg.wifi_security == "wpa3" else "wpa-psk"     # WPA3 Personal is SAE
        text += f"[wifi-security]\nkey-mgmt={mgmt}\npsk={_kf_escape(cfg.wifi_password)}\n\n"
    text += "[ipv4]\nmethod=auto\n\n[ipv6]\nmethod=auto\n"
    return text


HOTSPOT_PASSWORD_FILE = SAVED_CONFIG.parent / "hotspot-password"


def own_password(path: Path = HOTSPOT_PASSWORD_FILE) -> str | None:
    """The kept password; None when there is none, or only what a power cut left of it."""
    try:
        kept = Path(path).read_text(errors="replace").strip()
    except OSError:
        return None
    return kept if 8 <= len(kept) <= 63 and kept.isascii() and kept.isalnum() else None


def hotspot_password(cfg: Config, path: Path = HOTSPOT_PASSWORD_FILE) -> str:
    """The setup hotspot's password: the setting if one is set, else this box's own once it has
    one (see make_hotspot_password), else the shared one every box starts with."""
    return cfg.setup_hotspot_password or own_password(path) or OLD_HOTSPOT_DEFAULT


def make_hotspot_password(cfg: Config, path: Path = HOTSPOT_PASSWORD_FILE) -> str:
    """Give the box its own setup-hotspot password (10 easy-to-read characters, kept on the data
    partition) unless it has one or one is set. The box has no screen, so call this only when the
    password can then be seen: when it is written on the settings stick, or the box is on a
    network and the status page shows it. Until then the shared one stays: someone who mistyped
    the WiFi password at the setup page must get back into the hotspot."""
    pw = cfg.setup_hotspot_password or own_password(path)
    if pw:
        return pw
    pw = make_password(10)
    try:
        write_bytes_atomic(Path(path), (pw + "\n").encode(), mode=0o640)
    except OSError:
        return OLD_HOTSPOT_DEFAULT             # nowhere to keep it
    return pw


def render_hotspot_keyfile(cfg: Config, password: str | None = None) -> str:
    return (
        "[connection]\n"
        f"id={HOTSPOT_ID}\n"
        f"uuid={_uuid(HOTSPOT_ID)}\n"
        "type=wifi\n"
        "autoconnect=false\n"
        "\n"
        "[wifi]\n"
        "mode=ap\n"
        f"ssid={HOTSPOT_SSID}\n"
        "band=bg\n"
        "\n"
        "[wifi-security]\n"
        "key-mgmt=wpa-psk\n"
        "proto=rsn\n"
        "pairwise=ccmp\n"
        "group=ccmp\n"
        f"psk={_kf_escape(password or hotspot_password(cfg))}\n"
        "\n"
        "[ipv4]\n"
        "method=shared\n"
        f"address1={HOTSPOT_ADDRESS}/24\n"
        "\n"
        "[ipv6]\n"
        "method=disabled\n"
    )


def write_keyfile(path: Path, text: str) -> bool:
    """Write a keyfile (mode 0600). Returns False when it already had this content."""
    try:
        if path.read_text() == text:
            return False
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return True


def apply_network(cfg: Config, run=subprocess.run, nm_dir: Path = NM_RUNTIME_DIR) -> None:
    nm_dir = Path(nm_dir)
    wifi_file = nm_dir / f"{WIFI_ID}.nmconnection"
    wifi_changed = False
    if cfg.wifi_ssid:
        wifi_changed = write_keyfile(wifi_file, render_wifi_keyfile(cfg))
    else:
        wifi_file.unlink(missing_ok=True)
    write_keyfile(nm_dir / f"{HOTSPOT_ID}.nmconnection", render_hotspot_keyfile(cfg))
    run(["iw", "reg", "set", cfg.wifi_country])
    run(["hostnamectl", "set-hostname", cfg.hostname])
    run(["systemctl", "--no-block", "try-restart", "avahi-daemon.service"])
    # At boot this runs before NetworkManager starts; it reads the keyfiles itself then.
    if run(["systemctl", "is-active", "--quiet", "NetworkManager.service"]).returncode != 0:
        return
    run(["nmcli", "connection", "reload"])
    if wifi_changed:  # leave a working link alone when only the name or hotspot password changed
        run(["nmcli", "--wait", "0", "connection", "up", WIFI_ID])


def sync_connections(nmcli_device_text: str, wifi_configured: bool, run=subprocess.run) -> None:
    """Make NetworkManager load keyfiles written while it was still starting up."""
    run(["nmcli", "connection", "reload"])
    idle = any(len(f) >= 3 and f[1] == "wifi" and f[2] == "disconnected" for f in _devices(nmcli_device_text))
    if wifi_configured and idle:
        run(["nmcli", "--wait", "0", "connection", "up", WIFI_ID])


def _split_terse(line: str) -> list[str]:
    """Split one line of `nmcli -t` output on its colons; a backslash marks the next character as text."""
    parts, escaped = [""], False
    for c in line:
        if escaped or c not in "\\:":
            parts[-1] += c
            escaped = False
        elif c == ":":
            parts.append("")
        else:
            escaped = True
    return parts


def _devices(text: str) -> list[list[str]]:
    return [_split_terse(l) for l in text.splitlines() if l.strip()]


def parse_connected(nmcli_device_text: str) -> bool:
    for f in _devices(nmcli_device_text):
        if len(f) >= 4 and f[1] in ("wifi", "ethernet") and f[2] == "connected" and f[3] != HOTSPOT_ID:
            return True
    return False


def parse_wired(nmcli_device_text: str) -> dict | None:
    """The connected Ethernet connection, if any (from nmcli -t -f DEVICE,TYPE,STATE,CONNECTION device)."""
    for f in _devices(nmcli_device_text):
        if len(f) >= 4 and f[1] == "ethernet" and f[2] == "connected":
            return {"name": f[3]}
    return None


def parse_hotspot_active(nmcli_device_text: str) -> bool:
    return any(len(f) >= 4 and f[2] == "connected" and f[3] == HOTSPOT_ID for f in _devices(nmcli_device_text))


def wifi_interface(nmcli_device_text: str) -> str | None:
    for f in _devices(nmcli_device_text):
        if len(f) >= 2 and f[1] == "wifi":
            return f[0]
    return None


def parse_wifi_status(text: str) -> dict | None:
    for f in _devices(text):
        if len(f) >= 3 and f[0] == "yes":
            try:
                signal = int(f[2])
            except ValueError:
                signal = 0
            return {"ssid": f[1], "signal": signal}
    return None


def count_stations(iw_text: str) -> int:
    return sum(1 for l in iw_text.splitlines() if l.startswith("Station "))


Action = Literal["start_hotspot", "stop_hotspot", "none"]


class HotspotController:
    """Decides when to run the EZCam-Setup hotspot.

    - Start it after `grace_s` without a network (at once if no WiFi is set up).
    - While it runs with nobody connected, every `hotspot_period_s` drop it for
      `wifi_try_s` to retry the configured WiFi.
    - A phone or laptop on it gets `client_hold_s` in peace, enough to set up the WiFi. Then the
      configured WiFi is tried all the same: phones rejoin networks they know by themselves, and one
      that sat on the hotspot kept the box offline long after the router was back.
    """

    def __init__(self, grace_s: float = 90, hotspot_period_s: float = 180, wifi_try_s: float = 45,
                 retry_start_s: float = 30, client_hold_s: float = 900):
        self.grace_s = grace_s
        self.hotspot_period_s = hotspot_period_s
        self.wifi_try_s = wifi_try_s
        self.retry_start_s = retry_start_s
        self.client_hold_s = client_hold_s
        self.joined: float | None = None       # since when somebody has been on the hotspot
        self.last_ok: float | None = None
        self.phase = "normal"  # normal | hotspot | trying
        self.phase_start = 0.0
        self.hotspot_seen = False  # the hotspot actually came up during this phase

    def _start(self, now: float) -> Action:
        self.phase, self.phase_start, self.hotspot_seen = "hotspot", now, False
        return "start_hotspot"

    def decide(self, now: float, connected: bool, hotspot_active: bool, wifi_configured: bool,
               clients: int) -> Action:
        if self.last_ok is None:
            self.last_ok = now
        if connected:
            self.last_ok = now
            self.phase = "normal"
            return "stop_hotspot" if hotspot_active else "none"

        if hotspot_active:
            if self.phase != "hotspot":
                self.phase, self.phase_start = "hotspot", now
            self.hotspot_seen = True
            if clients == 0:
                self.joined = None
            elif self.joined is None:
                self.joined = now
            if clients > 0 and now - self.joined < self.client_hold_s:
                self.phase_start = now
                return "none"
            if wifi_configured and (clients > 0 or now - self.phase_start >= self.hotspot_period_s):
                self.phase, self.phase_start = "trying", now
                return "stop_hotspot"
            return "none"

        self.joined = None
        if self.phase == "trying":
            return self._start(now) if now - self.phase_start >= self.wifi_try_s else "none"
        if self.phase == "hotspot" and self.hotspot_seen:
            # Something else (a new config) switched the radio back to WiFi: give it a full try.
            self.phase, self.phase_start = "trying", now
            return "none"
        if self.phase == "hotspot":  # asked to start, but it never came up
            return self._start(now) if now - self.phase_start >= self.retry_start_s else "none"
        if not wifi_configured or now - self.last_ok >= self.grace_s:
            return self._start(now)
        return "none"
