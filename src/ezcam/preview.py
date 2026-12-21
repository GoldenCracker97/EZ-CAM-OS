"""The status page's preview, with sound: `python3 -m ezcam.preview`.

Browsers play WebRTC sound only in Opus, and the stream's sound is AAC (what Streamlabs, OBS
and Twitch want). So the stream server starts this on demand, only while someone has the
preview open (the `preview` path's runOnDemand), and stops it about 15 s after they leave.

It reads the box's own stream like any other viewer, copies the picture untouched, turns the
sound into Opus and publishes the result as the `preview` path. The `camera` stream that
Streamlabs, OBS, SRT and recordings use is never touched: if this fails, only the preview does.
"""
from __future__ import annotations

import os
import sys

from .config import Config, load_saved
from .mediamtx import PLAIN_PORT, TLS_PORT
from .paths import SAVED_CONFIG
from .twitch import source_url

PREVIEW_PATH = "preview"


def preview_publish_url(cfg: Config) -> str:
    if cfg.stream_encryption:
        return f"rtsps://127.0.0.1:{TLS_PORT}/{PREVIEW_PATH}"
    return f"rtsp://127.0.0.1:{PLAIN_PORT}/{PREVIEW_PATH}"


def build_preview_command(cfg: Config) -> list[str]:
    return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
            "-rtsp_transport", "tcp", "-i", source_url(cfg),
            "-map", "0:v:0", "-map", "0:a:0?",
            "-c:v", "copy",                                   # the picture as streamed: no extra work
            "-c:a", "libopus", "-b:a", "96k", "-ar", "48000", "-ac", "2", "-application", "lowdelay",
            "-f", "rtsp", "-rtsp_transport", "tcp", preview_publish_url(cfg)]


def main() -> int:
    cfg = load_saved(SAVED_CONFIG).config
    cmd = build_preview_command(cfg)
    sys.stdout.flush()
    os.execvp(cmd[0], cmd)                                    # FFmpeg gets the stop signal itself
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
