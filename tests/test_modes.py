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
