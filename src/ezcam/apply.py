"""Turn changed settings into system actions."""
from __future__ import annotations

import subprocess

from .paths import FPS_LIMIT, HEVC_SLOW
from .config import Config

NETWORK_KEYS = {"wifi_ssid", "wifi_password", "wifi_country", "wifi_band", "hostname", "setup_hotspot_password"}
PIPELINE_KEYS = {"camera", "mic", "framerate", "video_bitrate_mbps", "audio_delay_ms", "video_codec",
                 "pip_camera", "pip_corner", "pip_size_pct", "logo_enabled", "logo_corner", "logo_size_pct",
                 "brb_enabled"}
STREAM_KEYS = {"stream_password", "stream_encryption", "srt_latency_ms", "protocol", "recording", "recording_mode",
               "recording_keep_hours", "recording_file_minutes"}
SSH_KEYS = {"ssh_enabled", "ssh_password"}
MIC_KEYS = {"mic_gain_db", "mic_muted"}       # sent to the running stream, no restart
TWITCH_KEYS = {"twitch_mode", "twitch_stream_key", "twitch_server", "twitch_bitrate_mbps", "twitch_backup_minutes"}
ALL_ACTIONS = ["network", "pipeline", "ssh"]


def actions_for(changed: set[str]) -> list[str]:
    actions = []
    if changed & NETWORK_KEYS:
        actions.append("network")
    if changed & STREAM_KEYS:
        actions.append("stream")  # the stream server re-reads its settings when it restarts
    if changed & (PIPELINE_KEYS | STREAM_KEYS):
        actions.append("pipeline")
    if changed & SSH_KEYS:
        actions.append("ssh")
    if changed & MIC_KEYS and "pipeline" not in actions:
        actions.append("mic")
    if changed & TWITCH_KEYS:
        actions.append("twitch")
    return actions


def run_actions(actions: list[str], cfg: Config, run=subprocess.run) -> None:
    if "network" in actions:
        from .network import apply_network

        apply_network(cfg, run)
    if "stream" in actions:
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
