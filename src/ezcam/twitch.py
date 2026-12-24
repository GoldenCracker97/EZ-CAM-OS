"""Straight to Twitch from the box (RTMP), as a backup or instead of Streamlabs.

A second FFmpeg (ezcam-twitch.service) reads the box's own stream and re-encodes it at
Twitch's bitrate on the graphics chip. The watchdog decides when it runs (TwitchControl).
The stream key is never shown on the page and is masked in everything this logs.
"""
from __future__ import annotations

import subprocess
import sys

from .config import Config, load_saved
from .encoder import EncoderChoice, from_dict, vaapi_encoder_args
from .mediamtx import PLAIN_PORT, TLS_PORT
from .paths import ENCODER_CACHE, PIPELINE_STATE, RENDER_NODE, SAVED_CONFIG
from .state import read_json


def source_url(cfg: Config) -> str:
    """The stream as the box reads it itself. No password: from the box none is needed (mediamtx.py)."""
    if cfg.stream_encryption:
        return f"rtsps://127.0.0.1:{TLS_PORT}/camera"
    return f"rtsp://127.0.0.1:{PLAIN_PORT}/camera"


def build_twitch_command(cfg: Config, enc: EncoderChoice, fps: float) -> list[str]:
    rate, gop = f"{cfg.twitch_bitrate_mbps}M", str(max(1, round(fps * 2)))    # Twitch wants a keyframe every 2 s
    url = f"{cfg.twitch_server.rstrip('/')}/{cfg.twitch_stream_key}"
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-nostdin"]
    if enc.kind == "vaapi":
        cmd += ["-init_hw_device", f"vaapi=va:{RENDER_NODE}", "-hwaccel", "vaapi", "-hwaccel_device", "va",
                "-hwaccel_output_format", "vaapi"]
    cmd += ["-rtsp_transport", "tcp", "-i", source_url(cfg), "-map", "0:v:0", "-map", "0:a:0?"]
    if enc.kind == "vaapi":
        cmd += ["-vf", "scale_vaapi=format=nv12", *vaapi_encoder_args(rate, gop)]
    else:
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency", "-b:v", rate, "-maxrate", rate,
                "-bufsize", rate, "-g", gop, "-bf", "0", "-pix_fmt", "yuv420p"]
    # When the internet stalls, give up after seconds and connect again (the service restarts this).
    # Without a limit it waited on the dead connection for up to a quarter of an hour.
    # copyinkf: FFmpeg 7.1 doesn't mark sound from an RTSP stream as keyframes, and copying waits for the first
    # one: no sound at all, and the picture held back for it.
    return cmd + ["-c:a", "copy", "-copyinkf:a", "-rw_timeout", "5000000", "-f", "flv", url]


def mask(text: str, key: str) -> str:
    return text.replace(key, "****") if key else text


class TwitchControl:
    """Decides whether the box streams to Twitch right now.

    Backup is careful: it only takes over when Streamlabs or OBS had been watching for a while
    (a real session) and then disappeared, because closing Streamlabs at the end of a stream
    looks the same as a crash. It hands back as soon as Streamlabs returns, and stops after
    twitch_backup_minutes either way.

    It waits first: after a restart of the box's own stream or a short WiFi dip, Streamlabs is back
    within seconds, and live all the while. Two senders with the same key would get in each other's
    way. (OBS tries again after 10 seconds; Twitch bridges a gap of up to 90.)
    """

    def __init__(self, armed_after_s: float = 300, wait_s: float = 20, same_session_s: float = 60):
        self.armed_after_s, self.wait_s, self.same_session_s = armed_after_s, wait_s, same_session_s
        self.session_start = None         # a short interruption doesn't end the session
        self.missed_since = None          # since when there is a picture that nobody fetches
        self.took_over = False
        self.gone_since = None            # since when there is no picture at all
        self.streaming = False            # the stream server's last answer
        self.manual = False
        self.connected_since = None
        self.last_viewer = None
        self.dropped_at = None            # when Streamlabs or OBS dropped out of a real session
        self.cancelled = False
        self.live_with_viewer = None      # whether you were live while Streamlabs or OBS last watched

    def stop_backup(self) -> None:
        self.cancelled = True

    def backing_up(self, now: float, cfg: Config) -> bool:
        return self.dropped_at is not None and now <= self.dropped_at + cfg.twitch_backup_minutes * 60 and not self.cancelled

    def decide(self, now: float, cfg: Config, viewer: bool, streaming: bool | None, live: bool | None = None) -> bool:
        """streaming: None when the stream server didn't answer. That is no news: a broadcast goes on, and
        nobody is missed yet."""
        news = streaming is not None
        self.streaming = streaming = bool(streaming) if news else self.streaming
        guard = cfg.live_backup_guard and cfg.live_detection != "off" and live is not None
        if viewer:
            if self.connected_since is None:
                if self.last_viewer is None or now - self.last_viewer > self.same_session_s:
                    self.session_start = now
                self.connected_since, self.dropped_at, self.cancelled = self.session_start, None, False
            self.last_viewer = now
            self.live_with_viewer = live
        elif self.connected_since is not None:
            # Closing Streamlabs after ending the stream is no crash: with live detection, the
            # backup only takes over if you were live when it disappeared.
            if self.last_viewer - self.connected_since >= self.armed_after_s and \
                    not (guard and not (live or self.live_with_viewer)):
                self.dropped_at = now
            self.connected_since = None
        if viewer or not streaming or not news:
            self.missed_since = None
        elif self.missed_since is None:
            self.missed_since = now
        self.gone_since = None if streaming else now if self.gone_since is None else self.gone_since
        # After a restart of the stream it goes on at once. After a longer break, Streamlabs may have been
        # opened again meanwhile and needs some seconds to connect.
        long_gone = self.gone_since is not None and now - self.gone_since > self.same_session_s
        if viewer or long_gone or not self.backing_up(now, cfg):
            self.took_over = False
        if cfg.twitch_mode == "off" or not cfg.twitch_stream_key or not streaming:
            return False
        if cfg.twitch_mode == "always":
            return True
        if cfg.twitch_mode == "manual":
            return self.manual
        if self.missed_since is not None and self.backing_up(now, cfg) and now - self.missed_since >= self.wait_s:
            self.took_over = True
        return self.took_over


def main() -> int:
    cfg = load_saved(SAVED_CONFIG).config
    if not cfg.twitch_stream_key:
        return 0
    enc = from_dict(read_json(ENCODER_CACHE, {"kind": "software"}))
    fps = float(((read_json(PIPELINE_STATE, {}).get("camera") or {}).get("fps")) or 30)
    proc = subprocess.Popen(build_twitch_command(cfg, enc, fps), stderr=subprocess.PIPE, text=True,
                            errors="replace")
    for line in proc.stderr:                     # FFmpeg names the URL, key included, in its errors
        sys.stderr.write(mask(line, cfg.twitch_stream_key))
        sys.stderr.flush()
    return 1 if proc.wait() else 0               # FFmpeg's own codes read like something else in the log ("224/PAM")


if __name__ == "__main__":
    raise SystemExit(main())
