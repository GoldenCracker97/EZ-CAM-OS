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
