from helpers import read

from ezcam.modes import Mode, choose_mode, parse_formats, parse_interlaced


def test_parse_c920():
    modes = parse_formats(read("v4l2_c920.txt"))
    assert Mode("MJPG", 1920, 1080, 30.0) in modes
    assert Mode("YUYV", 640, 480, 24.0) in modes
    assert Mode("H264", 1920, 1080, 30.0) in modes


def test_camlink_prefers_nv12_1080p():
    assert choose_mode(parse_formats(read("v4l2_camlink.txt")), None) == Mode("NV12", 1920, 1080, 59.94)


def test_webcam_prefers_mjpeg_1080p_over_slow_raw():
    assert choose_mode(parse_formats(read("v4l2_c920.txt")), None) == Mode("MJPG", 1920, 1080, 30.0)


def test_framerate_setting_picks_highest_not_above():
    modes = [Mode("YUYV", 1920, 1080, 60), Mode("YUYV", 1920, 1080, 30), Mode("YUYV", 1920, 1080, 24)]
    assert choose_mode(modes, 25).fps == 24


def test_framerate_setting_below_all_uses_lowest():
    assert choose_mode(parse_formats(read("v4l2_camlink.txt")), 30).fps == 59.94


def test_auto_caps_at_60():
    assert choose_mode([Mode("MJPG", 1280, 720, 120), Mode("MJPG", 1280, 720, 60)], None).fps == 60


def test_raw_wins_when_same_fps():
    assert choose_mode([Mode("MJPG", 1280, 720, 30), Mode("YUYV", 1280, 720, 30)], None).pixfmt == "YUYV"


def test_unknown_formats_ignored():
    assert choose_mode([Mode("H264", 1920, 1080, 30), Mode("YUYV", 640, 480, 30)], None) == Mode("YUYV", 640, 480, 30)


def test_empty():
    assert choose_mode([], None) is None


def test_interlaced():
    assert parse_interlaced(read("v4l2_fmt_interlaced.txt")) is True
    assert parse_interlaced(read("v4l2_fmt_progressive.txt")) is False
    assert parse_interlaced("") is False


def test_oversized_only_input_uses_smallest_larger_mode():
    modes = [Mode("NV12", 3840, 2160, 29.97), Mode("YUYV", 3840, 2160, 29.97), Mode("NV12", 4096, 2160, 29.97)]
    assert choose_mode(modes, None) == Mode("NV12", 3840, 2160, 29.97)


def test_fitting_mode_still_wins_over_larger():
    assert choose_mode(parse_formats(read("v4l2_camlink.txt")), None).width == 1920


# ---------- v0.3.0 bug hunt ----------

def test_cameras_that_name_a_range_of_frame_rates():
    # Some USB cameras give a range instead of a list; they were "connected but send no picture the box can use".
    text = """ioctl: VIDIOC_ENUM_FMT
\tType: Video Capture

\t[0]: 'MJPG' (Motion-JPEG, compressed)
\t\tSize: Discrete 1920x1080
\t\t\tInterval: Stepwise 0.033s - 0.200s with step 0.000s (5.000-30.000 fps)
\t\tSize: Discrete 1280x720
\t\t\tInterval: Continuous 0.017s - 1.000s (1.000-60.000 fps)
\t[1]: 'YUYV' (YUYV 4:2:2)
\t\tSize: Discrete 1920x1080
\t\t\tInterval: Stepwise 0.133s - 1.000s with step 0.000s (1.000-7.500 fps)
"""
    modes = parse_formats(text)
    assert choose_mode(modes, None) == Mode("MJPG", 1920, 1080, 30.0)
    assert choose_mode(modes, 25) == Mode("MJPG", 1920, 1080, 25.0)
    assert Mode("MJPG", 1280, 720, 60.0) in modes and Mode("YUYV", 1920, 1080, 7.5) in modes
