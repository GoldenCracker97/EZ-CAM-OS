"""Build the FFmpeg command that captures, encodes and publishes the stream."""
from __future__ import annotations

from .devices import AudioSource
from .encoder import EncoderChoice, vaapi_encoder_args
from .graph import Extras, build_video_graph, extra_inputs
from .modes import MAX_H, MAX_W, Mode
from .health import PROGRESS_HOST, PROGRESS_PERIOD_S, PROGRESS_PORT
from .paths import RENDER_NODE, RTSP_PUBLISH_URL

INPUT_FORMATS = {"NV12": "nv12", "YUYV": "yuyv422", "MJPG": "mjpeg"}


def _fit(width: int, height: int) -> tuple[int, int] | None:
    """Output size for an input larger than 1920x1080 (same shape, even numbers)."""
    if width <= MAX_W and height <= MAX_H:
        return None
    factor = min(MAX_W / width, MAX_H / height)
    return int(width * factor) // 2 * 2, int(height * factor) // 2 * 2


def build_ffmpeg_command(
    dev: str,
    mode: Mode,
    interlaced: bool,
    audio: AudioSource,
    enc: EncoderChoice,
    bitrate_mbps: int,
    url: str = RTSP_PUBLISH_URL,
    audio_delay_ms: int = 0,
    codec: str = "h264",
    audio_filter: str = "aresample=async=1000",
    extras: Extras | None = None,
) -> list[str]:
    vaapi = enc.kind == "vaapi"
    mjpeg = mode.pixfmt == "MJPG"
    hw_decode = vaapi and mjpeg and enc.mjpeg_hw_decode
    gop = str(max(1, round(mode.fps)))
    rate = f"{bitrate_mbps}M"

    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-nostdin",
           # frame counts for the watchdog's stutter log (see health.py); harmless when nobody listens
           "-progress", f"udp://{PROGRESS_HOST}:{PROGRESS_PORT}", "-stats_period", str(PROGRESS_PERIOD_S)]
    if vaapi:
        cmd += ["-init_hw_device", f"vaapi=va:{RENDER_NODE}", "-filter_hw_device", "va"]
    if hw_decode:
        cmd += ["-hwaccel", "vaapi", "-hwaccel_device", "va", "-hwaccel_output_format", "vaapi"]
    cmd += [
        # Keep the time the camera captured each frame (converted to clock time, like the
        # microphone's). Stamping frames when they are read instead turns every late read
        # into one dropped and one repeated frame.
        "-f", "v4l2", "-thread_queue_size", "512", "-ts", "mono2abs",
        "-input_format", INPUT_FORMATS[mode.pixfmt],
        "-video_size", f"{mode.width}x{mode.height}",
        "-framerate", format(mode.fps, "g"),
        "-i", dev,
    ]
    if audio.mic is not None:
        if audio_delay_ms:                             # applies to the next input: the microphone
            cmd += ["-itsoffset", f"{audio_delay_ms / 1000:.3f}"]
        cmd += ["-f", "alsa", "-thread_queue_size", "1024", "-sample_rate", "48000",
                "-channels", "2", "-i", audio.mic.alsa_device]
    else:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
    graph = extras is not None and extras.any()
    if graph:
        cmd += extra_inputs(extras, mode.fps, INPUT_FORMATS)
    cmd += ["-map", "[vout]" if graph else "0:v:0", "-map", "1:a:0"]

    deint = ["yadif=mode=0"] if interlaced else []
    size = _fit(mode.width, mode.height)  # None unless the input is larger than 1080p
    if not vaapi:
        filters = deint + ([f"scale={size[0]}:{size[1]}"] if size else []) + ["format=yuv420p"]
    elif hw_decode:
        filters = [f"scale_vaapi=w={size[0]}:h={size[1]}:format=nv12" if size else "scale_vaapi=format=nv12"]
    else:
        filters = deint + ["format=nv12", "hwupload"] + ([f"scale_vaapi=w={size[0]}:h={size[1]}"] if size else [])
    if graph:
        out_w, out_h = size or (mode.width, mode.height)
        main = filters[:-1] if not vaapi else filters          # the graph ends in yuv420p itself
        cmd += ["-filter_complex", build_video_graph(main, vaapi, out_w, out_h, extras)]
    else:
        cmd += ["-vf", ",".join(filters)]

    if vaapi:
        cmd += vaapi_encoder_args(rate, gop, codec)
    else:
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency",
                "-b:v", rate, "-maxrate", rate, "-bufsize", rate, "-g", gop,
                "-keyint_min", gop, "-bf", "0", "-pix_fmt", "yuv420p"]
    cmd += ["-af", audio_filter, "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2"]
    cmd += ["-f", "rtsp", "-rtsp_transport", "tcp", url]
    return cmd
