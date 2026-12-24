"""Write MediaMTX's config from the saved settings: `python3 -m ezcam.mediamtx`.

Runs as the pre-start step of mediamtx.service, so every (re)start of the
stream server picks up the current stream password and encryption setting.
If the config can't be produced, nothing is written and the server does not
start: a protected stream must never fall back to an open one.
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

from .events import event
from .config import Config, load_saved
from .paths import MEDIAMTX_API, MEDIAMTX_CONFIG, SAVED_CONFIG
from .tls import box_addresses, ensure_certificate, tls_dir  # noqa: F401  (also used by tests)

log = logging.getLogger("ezcam.mediamtx")

STREAM_USER = "ezcam"
PLAIN_PORT, TLS_PORT, SRT_PORT = 8554, 8322, 8890


def _srt_possible(cfg: Config) -> bool:
    """With encryption on, SRT is encrypted too, and its passphrase is the stream password,
    which SRT needs to be 10 to 79 characters long."""
    return not cfg.stream_encryption or 10 <= len(cfg.stream_password) <= 79


def stream_protocols(cfg: Config) -> set[str]:
    """What viewers can use: the `protocol` setting, except that SRT only falls back to RTSP when
    SRT can't be encrypted (the stream must stay reachable)."""
    wanted = {"both": {"rtsp", "srt"}, "rtsp": {"rtsp"}, "srt": {"srt"}}.get(cfg.protocol, {"rtsp", "srt"})
    if not _srt_possible(cfg):
        return {"rtsp"}
    return wanted


def srt_off_reason(cfg: Config) -> str | None:
    """Why SRT is off when it was wanted, or None (also when RTSP only was chosen: nothing to explain)."""
    if cfg.protocol != "rtsp" and not _srt_possible(cfg):
        return ("SRT is off: with encryption on, SRT needs a stream password of 10 or more characters "
                "(it is also the SRT passphrase)." + (" RTSP stays on until then." if cfg.protocol == "srt" else ""))
    return None


def srt_address(cfg: Config) -> str | None:
    """The SRT address to show the user (PASSWORD stands for the stream password), or None when off."""
    if "srt" not in stream_protocols(cfg):
        return None
    stream_id = "read:camera" + (f":{STREAM_USER}:PASSWORD" if cfg.stream_password else "")
    passphrase = "&passphrase=PASSWORD" if cfg.stream_encryption else ""
    return f"srt://{cfg.hostname}.local:{SRT_PORT}?streamid={stream_id}{passphrase}"


def publish_url(cfg: Config) -> str:
    """Where the box's own FFmpeg publishes."""
    if cfg.stream_encryption:
        return f"rtsps://127.0.0.1:{TLS_PORT}/camera"
    return f"rtsp://127.0.0.1:{PLAIN_PORT}/camera"


def _record_config(cfg: Config, data_ok: bool) -> str:
    """Backup recording. With recording_mode "streaming" the watchdog switches it on and off
    through the API as Streamlabs or OBS comes and goes."""
    if not data_ok:
        return "    record: false\n"
    # The rest is there even with recording off: it can then be switched on without a restart.
    return (f"    record: {'true' if cfg.recording and cfg.recording_mode == 'always' else 'false'}\n"
            "    recordPath: /data/recordings/%path/%Y-%m-%d_%H-%M-%S-%f\n"
            "    recordFormat: fmp4\n"
            "    recordPartDuration: 1s\n"
            f"    recordSegmentDuration: {cfg.recording_file_minutes}m\n"
            # 0s: the box deletes old recordings itself (recordings.cleanup), keeping the ones made
            # while you were live longer and those waiting in the Workspace queue.
            "    recordDeleteAfter: 0s\n")


def apply_recording(cfg: Config, api: str = MEDIAMTX_API, opener=urllib.request.urlopen) -> bool:
    """Give the running stream server changed recording settings. Nobody is disconnected; a recording
    in progress goes on in a new file. Switching on and off with viewers is the watchdog's job."""
    change = {"recordSegmentDuration": f"{cfg.recording_file_minutes}m"}
    if cfg.recording and cfg.recording_mode == "always" and os.path.ismount(SAVED_CONFIG.parent):
        change["record"] = True
    req = urllib.request.Request(f"{api}/v3/config/paths/patch/camera", method="PATCH",
                                 data=json.dumps(change).encode(), headers={"Content-Type": "application/json"})
    try:
        opener(req, timeout=3).close()
        return True
    except OSError:
        return False


def answers(api: str = MEDIAMTX_API, opener=urllib.request.urlopen, timeout: float = 1) -> bool:
    """Is the stream server up? The control port is the last one it opens."""
    try:
        opener(f"{api}/v3/config/paths/get/camera", timeout=timeout).close()
        return True
    except urllib.error.HTTPError:
        return True
    except (OSError, http.client.HTTPException):
        return False


def stream_address(cfg: Config) -> str | None:
    """The RTSP address to show the user, or None when only SRT is offered. Uses the word
    PASSWORD, never the real one."""
    if "rtsp" not in stream_protocols(cfg):
        return None
    scheme, port = ("rtsps", TLS_PORT) if cfg.stream_encryption else ("rtsp", PLAIN_PORT)
    login = f"{STREAM_USER}:PASSWORD@" if cfg.stream_password else ""
    return f"{scheme}://{login}{cfg.hostname}.local:{port}/camera"


def render_config(cfg: Config, key_path: str | Path, cert_path: str | Path, data_ok: bool = False) -> str:
    """data_ok: the data partition is mounted, so recordings can go there (never into memory)."""
    if cfg.stream_password:
        viewers = f"  - user: {STREAM_USER}\n    pass: {json.dumps(cfg.stream_password)}\n"
    else:
        viewers = "  - user: any\n    pass:\n"
    protocols = stream_protocols(cfg)
    rtsp_host = "" if "rtsp" in protocols else "127.0.0.1"
    encrypted = cfg.stream_encryption
    return (
        "# Written by EZ-CAM-OS at each start of the stream server. Do not edit.\n"
        "logLevel: info\n"
        "# Packets held for each viewer. The default (512) is half a second at 12 Mbps: a viewer\n"
        "# whose WiFi dips for longer loses video (\"reader is too slow\").\n"
        "writeQueueSize: 8192\n"
        "\n"
        "authMethod: internal\n"
        "authInternalUsers:\n"
        "  # Only the box itself may publish the stream or use the API. It may also read without the\n"
        "  # password (preview, Twitch, lip-sync test), so that never stands in a command or a log.\n"
        "  - user: any\n"
        "    pass:\n"
        '    ips: ["127.0.0.1", "::1"]\n'
        "    permissions:\n"
        "      - action: publish\n"
        "      - action: read\n"
        "      - action: api\n"
        "      - action: playback\n"    # clips from the recordings, asked for by the status page
        "  # Who may watch.\n"
        f"{viewers}"
        "    ips: []\n"
        "    permissions:\n"
        "      - action: read\n"
        "\n"
        "api: true\n"
        "apiAddress: 127.0.0.1:9997\n"
        "\n"
        "# Clips from the recordings, for the status page only (it forwards them).\n"
        "playback: true\n"
        "playbackAddress: 127.0.0.1:9996\n"
        "\n"
        "rtsp: true\n"
        # UDP ports only serve outside RTSP viewers; the box's own FFmpeg publishes over TCP.
        f"rtspTransports: {'[tcp, udp]' if 'rtsp' in protocols else '[tcp]'}\n"
        f'rtspEncryption: "{"strict" if encrypted else "no"}"\n'
        # SRT only: RTSP stays for the box's own FFmpeg, which publishes over it, on the box only.
        f"rtspAddress: {rtsp_host}:{PLAIN_PORT}\n"
        f"rtspsAddress: {rtsp_host}:{TLS_PORT}\n"
        f"rtspServerKey: {key_path}\n"
        f"rtspServerCert: {cert_path}\n"
        "\n"
        "rtmp: false\n"
        "hls: false\n"
        "\n"
        f"srt: {'true' if 'srt' in protocols else 'false'}\n"
        f"srtAddress: :{SRT_PORT}\n"
        f"srtMinLatency: {cfg.srt_latency_ms}ms\n"
        "\n"
        "moq: false\n"
        "\n"
        "webrtc: true\n"
        # Only the status page asks here, for the browsers logged in to it (ezcam.preview). The
        # picture itself goes to the browser over UDP 8189, always encrypted.
        "webrtcAddress: 127.0.0.1:8889\n"
        "webrtcEncryption: false\n"
        "\n"
        "paths:\n"
        "  camera:\n"
        "    source: publisher\n"
        # Keep the box's own timing (from its RTCP reports) instead of stamping packets on arrival:
        # arrival stamping put the sound about 220 ms behind the picture for readers.
        "    useAbsoluteTimestamp: true\n"
        + (f"    srtReadPassphrase: {json.dumps(cfg.stream_password)}\n"
           if cfg.stream_encryption and "srt" in protocols else "")
        + _record_config(cfg, data_ok)
        # The status page's preview: the same picture with the sound in Opus, which browsers can
        # play over WebRTC. Made by ezcam.preview only while someone watches the preview.
        + "  preview:\n"
        # It is told how this server is reached. The saved settings may already be the next ones: it
        # then asked at the wrong port, and the server waits for it before it stops.
        + f"    runOnDemand: /usr/bin/python3 -m ezcam.preview {'encrypted' if cfg.stream_encryption else 'plain'}\n"
        "    runOnDemandRestart: true\n"
        "    runOnDemandStartTimeout: 15s\n"
        "    runOnDemandCloseAfter: 15s\n"
        "    useAbsoluteTimestamp: true\n"
        # Never a way around the stream's encryption: SRT readers need the passphrase here too.
        + (f"    srtReadPassphrase: {json.dumps(cfg.stream_password)}\n"
           if cfg.stream_encryption and "srt" in protocols else "")
    )


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    cfg = load_saved(SAVED_CONFIG).config
    directory = tls_dir()
    key, cert = directory / "server.key", directory / "server.crt"
    try:
        # Always, whatever the stream's own encryption: the status page is HTTPS.
        key, cert = ensure_certificate(directory, cfg.hostname, box_addresses())
        text = render_config(cfg, key, cert, data_ok=os.path.ismount(SAVED_CONFIG.parent))
        MEDIAMTX_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        tmp = MEDIAMTX_CONFIG.with_name(MEDIAMTX_CONFIG.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, MEDIAMTX_CONFIG)
    except (OSError, RuntimeError, subprocess.SubprocessError) as e:
        event(f"Stream server settings could not be written ({e}); the stream stays off", "error")
        MEDIAMTX_CONFIG.unlink(missing_ok=True)
        return 1
    event(f"Stream server: password {'on' if cfg.stream_password else 'off'}, "
          f"encryption {'on' if cfg.stream_encryption else 'off'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
