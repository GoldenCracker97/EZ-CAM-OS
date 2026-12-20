from ezcam.devices import AudioSource, Mic
from ezcam.encoder import EncoderChoice
from ezcam.modes import Mode
from ezcam.pipeline import build_ffmpeg_command

MIC = Mic("Mic", "Yeti", "plughw:CARD=Mic,DEV=0", "1-3", "17a0", "0310")
VAAPI = EncoderChoice("vaapi", "iHD", False)
VAAPI_MJPEG = EncoderChoice("vaapi", "iHD", True)
SW = EncoderChoice("software", None, False)
NV12 = Mode("NV12", 1920, 1080, 59.94)
MJPG = Mode("MJPG", 1920, 1080, 30.0)


def arg_after(cmd, flag):
    return cmd[cmd.index(flag) + 1]


def test_camlink_vaapi_usb_mic():
    cmd = build_ffmpeg_command("/dev/video0", NV12, False, AudioSource("usb-mic", MIC), VAAPI, 12)
    assert cmd[0] == "ffmpeg"
    assert arg_after(cmd, "-input_format") == "nv12" and arg_after(cmd, "-c:v") == "h264_vaapi"
    assert arg_after(cmd, "-video_size") == "1920x1080" and arg_after(cmd, "-framerate") == "59.94"
    assert arg_after(cmd, "-b:v") == "12M" and arg_after(cmd, "-g") == "60" and arg_after(cmd, "-bf") == "0"
    assert arg_after(cmd, "-vf") == "format=nv12,hwupload"
    assert MIC.alsa_device in cmd and cmd[-1] == "rtsp://127.0.0.1:8554/camera"
    assert cmd.index("-init_hw_device") < cmd.index("-i")
    assert arg_after(cmd, "-rtsp_transport") == "tcp"


def test_yuyv_input_format_name():
    cmd = build_ffmpeg_command("/dev/video0", Mode("YUYV", 1280, 720, 30), False, AudioSource("silent", None), SW, 8)
    assert arg_after(cmd, "-input_format") == "yuyv422"


def test_interlaced_adds_yadif():
    cmd = build_ffmpeg_command("/dev/video0", NV12, True, AudioSource("silent", None), VAAPI, 12)
    assert arg_after(cmd, "-vf") == "yadif=mode=0,format=nv12,hwupload"


def test_software_fallback():
    cmd = build_ffmpeg_command("/dev/video0", NV12, False, AudioSource("silent", None), SW, 12)
    assert arg_after(cmd, "-c:v") == "libx264" and arg_after(cmd, "-preset") == "veryfast"
    assert arg_after(cmd, "-vf") == "format=yuv420p" and "-init_hw_device" not in cmd
    assert arg_after(cmd, "-keyint_min") == "60"


def test_silent_audio_uses_anullsrc():
    cmd = build_ffmpeg_command("/dev/video0", NV12, False, AudioSource("silent", None), SW, 12)
    assert "anullsrc=channel_layout=stereo:sample_rate=48000" in cmd
    assert "alsa" not in cmd


def test_mjpeg_hw_decode():
    cmd = build_ffmpeg_command("/dev/video2", MJPG, False, AudioSource("silent", None), VAAPI_MJPEG, 12)
    assert cmd.index("-hwaccel") < cmd.index("v4l2")
    assert arg_after(cmd, "-input_format") == "mjpeg"
    assert arg_after(cmd, "-vf") == "scale_vaapi=format=nv12"


def test_mjpeg_no_hw_decode():
    cmd = build_ffmpeg_command("/dev/video2", MJPG, False, AudioSource("silent", None), VAAPI, 12)
    assert "-hwaccel" not in cmd and arg_after(cmd, "-vf") == "format=nv12,hwupload"


def test_audio_sync_filter():
    cmd = build_ffmpeg_command("/dev/video0", NV12, False, AudioSource("webcam-mic", MIC), SW, 12)
    assert arg_after(cmd, "-af") == "aresample=async=1000"
    assert arg_after(cmd, "-ar") == "48000" and arg_after(cmd, "-c:a") == "aac"
    assert arg_after(cmd, "-map") == "0:v:0" and "1:a:0" in cmd


UHD = Mode("NV12", 3840, 2160, 29.97)


def test_4k_input_is_scaled_down_software():
    cmd = build_ffmpeg_command("/dev/video0", UHD, False, AudioSource("silent", None), SW, 12)
    assert arg_after(cmd, "-video_size") == "3840x2160"
    assert arg_after(cmd, "-vf") == "scale=1920:1080,format=yuv420p"


def test_4k_input_is_scaled_down_vaapi():
    cmd = build_ffmpeg_command("/dev/video0", UHD, False, AudioSource("silent", None), VAAPI, 12)
    assert arg_after(cmd, "-vf") == "format=nv12,hwupload,scale_vaapi=w=1920:h=1080"


def test_4k_mjpeg_hw_decode_is_scaled_down():
    cmd = build_ffmpeg_command("/dev/video0", Mode("MJPG", 3840, 2160, 30), False, AudioSource("silent", None), VAAPI_MJPEG, 12)
    assert arg_after(cmd, "-vf") == "scale_vaapi=w=1920:h=1080:format=nv12"


def test_wide_4k_keeps_aspect_ratio():
    cmd = build_ffmpeg_command("/dev/video0", Mode("NV12", 4096, 2160, 30), False, AudioSource("silent", None), SW, 12)
    assert arg_after(cmd, "-vf") == "scale=1920:1012,format=yuv420p"


def test_1080p_is_not_scaled():
    cmd = build_ffmpeg_command("/dev/video0", NV12, False, AudioSource("silent", None), SW, 12)
    assert "scale" not in arg_after(cmd, "-vf")


def test_ffmpeg_reports_progress_to_the_health_monitor():
    cmd = build_ffmpeg_command("/dev/video0", Mode("YUYV", 1920, 1080, 30.0), False,
                               AudioSource("silent", None), EncoderChoice("software", None, False), 12)
    i = cmd.index("-progress")
    assert cmd[i:i + 4] == ["-progress", "udp://127.0.0.1:9998", "-stats_period", "5"]
    assert i < cmd.index("-f")                       # a global option: it goes before the inputs


def test_frames_keep_the_time_the_camera_captured_them():
    # Stamping frames when FFmpeg reads them turns any late read into a dropped and a repeated frame.
    for audio in (AudioSource("usb-mic", MIC), AudioSource("silent", None)):
        cmd = build_ffmpeg_command("/dev/video0", MJPG, False, audio, VAAPI, 12)
        assert "-use_wallclock_as_timestamps" not in cmd
        camera_input = cmd[cmd.index("v4l2"):cmd.index("/dev/video0")]
        assert camera_input[camera_input.index("-ts") + 1] == "mono2abs"


# ---------- sound delay ----------

def test_sound_delay_shifts_the_microphone_later():
    cmd = build_ffmpeg_command("/dev/video0", MJPG, False, AudioSource("usb-mic", MIC), VAAPI, 12, audio_delay_ms=150)
    alsa = cmd.index("alsa")
    assert cmd[alsa - 3:alsa - 1] == ["-itsoffset", "0.150"]          # applies to the next input: the mic
    assert cmd.index("-itsoffset") > cmd.index("/dev/video0")


def test_no_delay_by_default_and_none_for_silence():
    assert "-itsoffset" not in build_ffmpeg_command("/dev/video0", MJPG, False, AudioSource("usb-mic", MIC), VAAPI, 12)
    assert "-itsoffset" not in build_ffmpeg_command("/dev/video0", MJPG, False, AudioSource("silent", None), VAAPI, 12,
                                                    audio_delay_ms=150)


# ---------- HEVC (v0.1.8) ----------

def test_hevc_stream_uses_the_hevc_encoder():
    cmd = build_ffmpeg_command("/dev/video0", MJPG, False, AudioSource("usb-mic", MIC), VAAPI, 12, codec="hevc")
    assert cmd[cmd.index("-c:v") + 1] == "hevc_vaapi"


# ---------- extras: second camera, logo, Be Right Back card (v0.1.9) ----------

from ezcam.graph import Extras  # noqa: E402


def test_extras_switch_to_a_filter_graph_with_inputs_after_the_mic():
    ex = Extras(logo_path="/data/overlays/logo.png", logo_size=(400, 200), brb_path="/a/brb.png")
    cmd = build_ffmpeg_command("/dev/video0", MJPG, False, AudioSource("usb-mic", MIC), VAAPI, 12, extras=ex)
    assert "-vf" not in cmd and "-filter_complex" in cmd
    assert cmd[cmd.index("-map") + 1] == "[vout]" and "1:a:0" in cmd
    i = cmd.index("plughw:CARD=Mic,DEV=0")
    got = cmd[i + 1:i + 13]
    assert got[0] == "-itsoffset" and got[6] == "-itsoffset"          # the camera's clock (see test_graph)
    assert got[2:6] == ["-framerate", "30", "-i", "/data/overlays/logo.png"]
    assert got[8:12] == ["-framerate", "30", "-i", "/a/brb.png"]
    g = cmd[cmd.index("-filter_complex") + 1]
    assert g.startswith("[0:v]format=nv12,hwupload[m0]") and "[2:v]scale=" in g and "[3:v]scale=1920:1080" in g


def test_no_extras_keeps_the_simple_command():
    cmd = build_ffmpeg_command("/dev/video0", MJPG, False, AudioSource("usb-mic", MIC), VAAPI, 12, extras=Extras())
    assert "-filter_complex" not in cmd and cmd[cmd.index("-vf") + 1] == "format=nv12,hwupload"
