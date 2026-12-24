"""Turn changed settings into system actions."""
from __future__ import annotations

import subprocess
import time

from .paths import FPS_LIMIT, HEVC_SLOW, RESTART_ASKED
from .state import write_json_atomic
from .config import Config

NETWORK_KEYS = {"wifi_ssid", "wifi_password", "wifi_country", "wifi_band", "wifi_security", "hostname", "setup_hotspot_password"}
PIPELINE_KEYS = {"camera", "mic", "framerate", "video_bitrate_mbps", "audio_delay_ms", "video_codec",
                 "pip_camera", "pip_corner", "pip_size_pct", "logo_enabled", "logo_corner", "logo_size_pct",
                 "brb_enabled"}
STREAM_KEYS = {"stream_password", "stream_encryption", "srt_latency_ms", "protocol"}
RECORDING_KEYS = {"recording", "recording_mode", "recording_file_minutes"}      # changed while streaming, no restart
SSH_KEYS = {"ssh_enabled", "ssh_password"}
MIC_KEYS = {"mic_gain_db", "mic_muted"}       # sent to the running stream, no restart
TWITCH_KEYS = {"twitch_mode", "twitch_stream_key", "twitch_server", "twitch_bitrate_mbps", "twitch_backup_minutes"}
ALL_ACTIONS = ["network", "pipeline", "ssh"]

# ---------- what a change disrupts: the page's ⚠ icons and the "You're live" confirmation ----------
# One list for both, derived from the keys above, so a new setting gets its icon by itself.

PIPELINE_NOTE = ("Saving this restarts the stream. Streamlabs or OBS sees a few seconds without picture, then the "
                 "stream comes back by itself. Best changed when you aren't live.")
STREAM_NOTE = ("Saving this restarts the stream server. Streamlabs or OBS disconnects for a few seconds and "
               "reconnects by itself.")
ADDRESS_NOTE = " The stream address or password changes too, so update it in Streamlabs or OBS."
NETWORK_NOTE = ("Saving this reconnects the box's WiFi. The box is off the network for about 20 seconds, so the "
                "stream drops and comes back.")
HOSTNAME_NOTE = ("Saving this renames the box on your network. The box's name is part of the stream address, so "
                 "update the address in Streamlabs or OBS.")
RESTART_NOTE = "The box restarts. The stream is off for about 30 seconds, then comes back by itself."
WORKSPACE_NOTE = ("The stream stops until the queue finishes. Streamlabs or OBS loses the picture and the backup "
                  "recording pauses.")
KILL_NOTE = ("Stops the picture and sound at once for everyone: Streamlabs, OBS, Twitch from the box, the preview "
             "and the recording. The stream stays off until you press the button again or the box restarts.")
EFFECTS = {"pipeline": "restart the stream (a few seconds without picture)",
           "stream": "restart the stream server (Streamlabs or OBS reconnects)",
           "network": "reconnect the box's WiFi (about 20 seconds off the network)",
           "hostname": "change the stream address",
           "restart": "restart the box (about 30 seconds without a stream)",
           "workspace": "stop the stream until the queue finishes",
           "kill": "stop the stream until you start it again"}
# Changing only the box's name or the hotspot password leaves a working WiFi link alone (apply_network).
QUIET_NETWORK_KEYS = {"setup_hotspot_password"}
DISRUPTIVE_BUTTONS = {
    "reboot": (RESTART_NOTE, EFFECTS["restart"]),
    "update": (RESTART_NOTE, EFFECTS["restart"]),
    "go_back": (RESTART_NOTE, EFFECTS["restart"]),
    "kill": (KILL_NOTE, EFFECTS["kill"]),
    "workspace_start": (WORKSPACE_NOTE, EFFECTS["workspace"]),
    "sync_apply": (PIPELINE_NOTE, EFFECTS["pipeline"]),
    "camera_framerate": (PIPELINE_NOTE, EFFECTS["pipeline"]),
    "restore": (PIPELINE_NOTE, EFFECTS["pipeline"]),
}


def _kind(key: str) -> str | None:
    if key == "hostname":
        return "hostname"
    if key in NETWORK_KEYS and key not in QUIET_NETWORK_KEYS:
        return "network"
    if key in STREAM_KEYS:
        return "stream"
    if key in PIPELINE_KEYS:
        return "pipeline"
    return None


def disruption_kinds() -> dict[str, str]:
    """Every setting that disrupts something, and how: the page's save bar says it before saving."""
    keys = NETWORK_KEYS | STREAM_KEYS | PIPELINE_KEYS
    return {k: _kind(k) for k in sorted(keys) if _kind(k)}


def disruption(key: str) -> str | None:
    """The ⚠ bubble's text for a setting, or None when saving it doesn't disrupt the stream."""
    kind = _kind(key)
    if kind == "hostname":
        return HOSTNAME_NOTE
    if kind == "network":
        return NETWORK_NOTE
    if kind == "stream":
        return STREAM_NOTE + (ADDRESS_NOTE if key in ("stream_password", "stream_encryption", "protocol") else "")
    if kind == "pipeline":
        return PIPELINE_NOTE
    return None


def disruption_effect(key: str) -> str | None:
    """What saving this setting does, for "You're live. This will … Continue?"."""
    kind = _kind(key)
    return EFFECTS.get(kind) if kind else None


def actions_for(changed: set[str]) -> list[str]:
    actions = []
    if changed & NETWORK_KEYS:
        actions.append("network")
    if changed & STREAM_KEYS:
        actions.append("stream")  # the stream server re-reads its settings when it restarts
    elif changed & RECORDING_KEYS:
        actions.append("recording")
    if changed & (PIPELINE_KEYS | STREAM_KEYS):
        actions.append("pipeline")
    if changed & SSH_KEYS:
        actions.append("ssh")
    if changed & MIC_KEYS and "pipeline" not in actions:
        actions.append("mic")
    if changed & TWITCH_KEYS:
        actions.append("twitch")
    return actions


def mark_restart_asked() -> None:
    """Say the coming stream restart is on purpose (not a failure: see runner.restart_was_asked)."""
    try:
        write_json_atomic(RESTART_ASKED, {"at": time.time()})
    except OSError:
        pass


def run_actions(actions: list[str], cfg: Config, run=subprocess.run) -> None:
    if "pipeline" in actions or "stream" in actions:   # the stream server's restart restarts the stream too
        mark_restart_asked()
    if "stream" in actions or "ssh" in actions:      # stream ports or SSH change what the firewall lets in
        run(["systemctl", "--no-block", "restart", "ezcam-firewall.service"])
    if "stream" in actions or "network" in actions:  # stream ports or the box's name: announce them again
        from .discovery import publish

        publish(cfg)
    if "network" in actions:
        from .network import apply_network

        apply_network(cfg, run)
    if "stream" in actions:
        run(["systemctl", "--no-block", "try-restart", "mediamtx.service"])
    if "recording" in actions:
        from .mediamtx import apply_recording

        if not apply_recording(cfg):                 # it reads them when it starts
            run(["systemctl", "--no-block", "try-restart", "mediamtx.service"])
    if "pipeline" in actions:
        FPS_LIMIT.unlink(missing_ok=True)            # a settings change undoes a lowered frame rate
        HEVC_SLOW.unlink(missing_ok=True)            # and tries HEVC again
        run(["systemctl", "--no-block", "restart", "ezcam-pipeline.service"])
    if "twitch" in actions:
        # A running Twitch output picks up the new key or bitrate; the watchdog starts or stops it.
        run(["systemctl", "--no-block", "try-restart", "ezcam-twitch.service"])
    if "mic" in actions:
        from .control import set_mic

        set_mic(cfg)
    if "ssh" in actions:
        if cfg.ssh_enabled:
            run(["chpasswd"], input=f"ezcam:{cfg.ssh_password}\n", text=True)
            run(["systemctl", "--no-block", "start", "ssh.service"])
        else:
            run(["systemctl", "--no-block", "stop", "ssh.service"])
