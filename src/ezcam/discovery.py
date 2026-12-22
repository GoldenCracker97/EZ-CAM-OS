"""Announce the box on the local network (mDNS / Bonjour), so network browsers and apps can find
its status page and stream without typing an address. Nothing secret is announced.

The system partition is an overlay at run time, so the service file is written at each start and
after changes to the stream ports or the box's name; avahi notices the file by itself.
"""
from __future__ import annotations

from pathlib import Path

from .config import Config
from .mediamtx import stream_protocols

SERVICE_FILE = Path("/etc/avahi/services/ezcam.service")


def render_service(cfg: Config) -> str:
    protocols = stream_protocols(cfg)
    parts = ["    <type>_https._tcp</type>\n    <port>443</port>\n    <txt-record>path=/</txt-record>\n"]
    if "rtsp" in protocols:
        port = 8322 if cfg.stream_encryption else 8554
        parts.append(f"    <type>_rtsp._tcp</type>\n    <port>{port}</port>\n    <txt-record>path=/camera</txt-record>\n"
                     f"    <txt-record>encryption={'yes' if cfg.stream_encryption else 'no'}</txt-record>\n")
    if "srt" in protocols:
        parts.append("    <type>_srt._udp</type>\n    <port>8890</port>\n    <txt-record>streamid=read:camera</txt-record>\n")
    services = "".join(f"  <service>\n{p}  </service>\n" for p in parts)
    return ("<?xml version=\"1.0\" standalone='no'?>\n"
            "<!DOCTYPE service-group SYSTEM \"avahi-service.dtd\">\n"
            "<!-- Written by EZ-RTSP-OS from its settings. -->\n"
            "<service-group>\n"
            "  <name replace-wildcards=\"yes\">EZCam (%h)</name>\n"
            f"{services}"
            "</service-group>\n")


def publish(cfg: Config, path: Path | None = None) -> bool:
    """Write the service file if it changed. Returns whether it was written."""
    path = Path(path or SERVICE_FILE)
    text = render_service(cfg)
    try:
        if path.read_text() == text:
            return False
    except OSError:
        pass
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    except OSError:
        return False
    return True
