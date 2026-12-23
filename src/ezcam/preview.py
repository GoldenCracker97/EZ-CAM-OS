"""The status page's preview, with sound: `python3 -m ezcam.preview`.

Browsers play WebRTC sound only in Opus, and the stream's sound is AAC (what Streamlabs, OBS
and Twitch want). So the stream server starts this on demand, only while someone has the
preview open (the `preview` path's runOnDemand), and stops it about 15 s after they leave.

It reads the box's own stream like any other viewer, copies the picture untouched, turns the
sound into Opus and publishes the result as the `preview` path. The `camera` stream that
Streamlabs, OBS, SRT and recordings use is never touched: if this fails, only the preview does.

The player is part of the status page. The page passes the browser's WebRTC offer to the stream
server and logs in there itself (webrtc_answer), so whoever is logged in to the page sees the
picture without knowing the stream password. The picture then goes straight from the stream
server to the browser (UDP 8189), encrypted, without passing through the page.
"""
from __future__ import annotations

import base64
import os
import re
import sys
import urllib.error
import urllib.request

from .config import Config
from .mediamtx import PLAIN_PORT, STREAM_USER, TLS_PORT
from .twitch import source_url

PREVIEW_PATH = "preview"
WHEP_URL = f"http://127.0.0.1:8889/{PREVIEW_PATH}/whep"     # answers on the box only


class PreviewError(Exception):
    """Why there is no picture, in words for the page. `final`: trying again won't help."""

    def __init__(self, message: str, final: bool = False):
        super().__init__(message)
        self.final = final


def webrtc_answer(cfg: Config, offer: str, opener=urllib.request.urlopen) -> str:
    """The stream server's answer to a browser's offer to play the preview."""
    req = urllib.request.Request(WHEP_URL, data=offer.encode(), headers={"Content-Type": "application/sdp"})
    if cfg.stream_password:
        login = base64.b64encode(f"{STREAM_USER}:{cfg.stream_password}".encode()).decode()
        req.add_header("Authorization", f"Basic {login}")
    try:
        # Making the preview's sound starts with its first viewer and may take the server 15 s.
        with opener(req, timeout=20) as r:
            answer = r.read(262144).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if b"timed out" in e.read(2000):
            raise PreviewError("The stream didn't start. Trying again.") from None
        raise PreviewError("The stream server isn't ready. Trying again.") from None
    except OSError:
        raise PreviewError("The stream server isn't ready. Trying again.") from None
    if not answer.startswith("v=0"):
        raise PreviewError("The stream server isn't ready. Trying again.")
    if re.search(r"^m=video 0 ", answer, re.M):         # the server leaves out what the browser can't play
        raise PreviewError("This browser can't show HEVC video. The stream itself is fine. For a preview, use "
                           "another browser, or choose H.264 under Settings, Stream." if cfg.video_codec == "hevc" else
                           "This browser can't show H.264 video. The stream itself is fine. For a preview, use "
                           "another browser.", final=True)
    return answer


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


def main(args: list[str]) -> int:
    """args: "encrypted" or "plain", how the running stream server is reached (see mediamtx.py)."""
    cmd = build_preview_command(Config(stream_encryption=args[:1] == ["encrypted"]))
    sys.stdout.flush()
    os.execvp(cmd[0], cmd)                                    # FFmpeg gets the stop signal itself
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
